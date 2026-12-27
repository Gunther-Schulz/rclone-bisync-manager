"""The remote's versions are saved before a resync replaces them."""

from types import SimpleNamespace

import pytest

from rclone_bisync_manager.exceptions import SyncError
from rclone_bisync_manager.resync_backup import (
    copy_down, drop_unneeded, hides_one_side, list_files, missing_from, on_both_sides, save_hidden_local, settle,
)


def recorder(calls, returncode=0, stdout="[]"):
    return lambda args: calls.append(args) or SimpleNamespace(returncode=returncode, stdout=stdout)


def test_only_files_on_both_sides_whatever_the_spelling():
    assert on_both_sides(["a", "Caf\u00e9.txt", "only-remote"], ["a", "cafe\u0301.TXT", "only-local"]) == [
        "a", "Caf\u00e9.txt"]


def test_listing_uses_the_filters_and_leaves_bisync_options_out(tmp_path):
    rules = tmp_path / "rules"
    rules.write_text("- *.bak\n")
    calls = []
    list_files("r:x", {"exclude": ["*.tmp"], "resilient": None, "max_lock": "2m", "bwlimit": "1M"}, str(rules),
               recorder(calls))
    args = calls[0]
    assert "--exclude" in args and "--bwlimit" in args and args[args.index("--filter-from") + 1] == str(rules)
    assert "--resilient" not in args and "--max-lock" not in args


def test_a_listing_that_fails_is_no_empty_folder():
    with pytest.raises(SyncError):
        list_files("r:x", {}, None, recorder([], returncode=1, stdout=""))
    assert list_files("r:x", {}, None, recorder([], returncode=3, stdout="")) == []


def test_copy_has_no_filters_beside_the_list_of_files():
    """rclone refuses --files-from together with other filters."""
    calls = []
    copy_down("r:x", "/l", ["a"], {"exclude": ["*.tmp"], "min_size": "1k", "retries": 3}, "/b", "/e", recorder(calls))
    assert len(calls) == 1
    assert "--exclude" not in calls[0] and "--min-size" not in calls[0] and "--retries" in calls[0]


def test_a_job_that_compares_checksums_is_copied_by_checksum_too():
    calls = []
    copy_down("r:x", "/l", ["a"], {"compare": "size,modtime,checksum"}, "/b", "/e", recorder(calls))
    assert ["--checksum" in c for c in calls] == [False, True]


def test_a_name_in_an_old_encoding_is_asked_for_by_pattern():
    seen = {}

    def run(args):
        for flag in ("--files-from-raw", "--include-from"):
            if flag in args:
                seen[flag] = open(args[args.index(flag) + 1], encoding="utf-8").read()
        return SimpleNamespace(returncode=0, stdout="")

    copy_down("r:x", "/l", ["a", "d/caf\ufffd [1].txt"], {}, "/b", "/e", run)
    assert seen == {"--files-from-raw": "a\n", "--include-from": "/d/caf??\\[1\\].txt\n"}


def test_filters_file_among_the_options_is_used_for_the_listing():
    calls = []
    list_files("r:x", {"filters_file": "/f"}, None, recorder(calls))
    assert "--filters-file" not in calls[0] and calls[0][calls[0].index("--filter-from") + 1] == "/f"


def test_of_two_filter_files_only_the_global_one_counts(tmp_path):
    calls = []
    list_files("r:x", {"filters_file": "/job"}, "/all", recorder(calls))
    assert calls[0].count("--filter-from") == 1 and calls[0][calls[0].index("--filter-from") + 1] == "/all"


def test_of_two_spellings_of_filters_file_the_last_counts():
    calls = []
    list_files("r:x", {"filters-file": "/a", "filters_file": "/b"}, None, recorder(calls))
    assert calls[0].count("--filter-from") == 1 and calls[0][calls[0].index("--filter-from") + 1] == "/b"


def test_a_listing_that_is_no_json_is_an_error():
    with pytest.raises(SyncError):
        list_files("r:x", {}, None, recorder([], stdout="[]\nProcess 7 detected"))


def test_a_failed_copy_stops_the_resync():
    with pytest.raises(SyncError):
        copy_down("r:x", "/l", ["a"], {}, "/b", "/e", recorder([], returncode=1))


def test_settle_keeps_only_versions_that_lost(tmp_path):
    local, pending, final = tmp_path / "job", tmp_path / "pending", tmp_path / "final"
    for folder in (local / "d", pending / "d"):
        folder.mkdir(parents=True)
    (local / "won").write_text("remote")
    (pending / "won").write_text("remote")
    (local / "d" / "lost").write_text("local")
    (pending / "d" / "lost").write_text("remote")
    assert settle(str(pending), str(final), str(local)) == ["d/lost"]
    assert (final / "d" / "lost").read_text() == "remote" and not (final / "won").exists()
    assert not pending.exists()


def test_a_local_file_hidden_by_a_filter_is_saved_and_dropped_when_untouched(tmp_path):
    local, folder = tmp_path / "job", tmp_path / "b"
    (local / "d").mkdir(parents=True)
    (local / "d" / "big").write_text("big")
    (local / "same").write_text("same")
    names = missing_from(["d/big", "same", "only-remote", "seen"], ["seen"])
    saved = save_hidden_local(names, str(local), str(folder))
    assert saved == ["d/big", "same"]
    (local / "d" / "big").write_text("old")
    drop_unneeded(saved, str(local), str(folder))
    assert (folder / "d" / "big").read_text() == "big" and not (folder / "same").exists()


def test_only_filters_on_size_age_and_the_like_can_hide_one_side():
    assert hides_one_side({"max_size": "1M"}) and hides_one_side({"min-age": "1d"})
    assert not hides_one_side({"exclude": ["*.tmp"], "max_delete": 5})
