from rclone_bisync_manager import resync_backup
"""The remote's versions are saved before a resync replaces them."""

from types import SimpleNamespace

import pytest

from rclone_bisync_manager.exceptions import SyncError
from rclone_bisync_manager.config import options_for
from rclone_bisync_manager.resync_backup import (
    copy_down, drop_unneeded, list_files, missing_from, on_both_sides, save_hidden_local, settle,
    without_filters,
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
    list_files("r:x", {"exclude": ["*.tmp"], "resilient": None, "max_lock": "2m", "bwlimit": "1M",
                       "filters_file": str(rules)}, recorder(calls))
    args = calls[0]
    assert "--exclude" in args and "--bwlimit" in args and args[args.index("--filter-from") + 1] == str(rules)
    assert "--resilient" not in args and "--max-lock" not in args


def test_a_listing_that_fails_is_no_empty_folder():
    with pytest.raises(SyncError):
        list_files("r:x", {}, recorder([], returncode=1, stdout=""))
    assert list_files("r:x", {}, recorder([], returncode=3, stdout="")) == []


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
    list_files("r:x", {"filters_file": "/f"}, recorder(calls))
    assert "--filters-file" not in calls[0] and calls[0][calls[0].index("--filter-from") + 1] == "/f"


def test_of_two_filter_files_only_the_global_one_counts():
    one = SimpleNamespace(rclone_options={}, bisync_options={}, resync_options={"filters_file": "/job"},
                          exclusion_rules_file="/all")
    for operation in ("bisync", "resync"):
        assert options_for(operation, one, one) == {"filters_file": "/all"}
    one.exclusion_rules_file = None
    assert options_for("resync", one, one) == {"filters_file": "/job"} and options_for("bisync", one, one) == {}


def test_a_listing_that_is_no_json_is_an_error():
    with pytest.raises(SyncError):
        list_files("r:x", {}, recorder([], stdout="[]\nProcess 7 detected"))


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


def test_a_copy_without_filters_keeps_the_other_options():
    options = {"filters_file": "/f", "exclude_from": "/x", "ignore_case": None, "ignore_case_sync": None,
               "metadata_filter": "- a", "metadata_set": "a=b", "min_age": "1d", "bwlimit": "1M"}
    assert set(without_filters(options)) == {"ignore_case_sync", "metadata_set", "bwlimit"}


@pytest.mark.parametrize("variable, value, wanted", [("RCLONE_COMPARE", "size,modtime,checksum", "--checksum"), ("RCLONE_CHECKSUM", "true", "--checksum"),
                                                     ("RCLONE_SIZE_ONLY", "true", "--size-only=false")])
def test_the_copy_compares_as_the_resync_does_where_a_variable_says_how(tmp_path, monkeypatch, variable, value, wanted):
    monkeypatch.setenv(variable, value)
    asked = []
    run = lambda args: asked.append(args) or SimpleNamespace(returncode=0, stdout="", stderr="")
    resync_backup.copy_down("r:x", str(tmp_path), ["a"], {}, str(tmp_path / "keep"), str(tmp_path / "earlier"), run)
    assert any(wanted in a for a in asked), asked


@pytest.mark.parametrize("variable", ["RCLONE_MAX_AGE", "RCLONE_MIN_SIZE", "RCLONE_METADATA_INCLUDE", "RCLONE_EXCLUDE"])
def test_no_resync_where_a_variable_hides_files(monkeypatch, variable):
    from rclone_bisync_manager import sync
    monkeypatch.setenv(variable, "1")
    with pytest.raises(SyncError, match=f"{variable}.*rclone_options"):
        sync.keep_versions("job", "r:x", "/nowhere", SimpleNamespace(), "stamp")


def test_a_checksum_variable_does_not_make_the_first_copy_go_by_size_alone(tmp_path, monkeypatch):
    monkeypatch.setenv("RCLONE_CHECKSUM", "true")
    asked = []
    copy_down("r:x", str(tmp_path), ["a"], {}, str(tmp_path / "keep"), str(tmp_path / "earlier"), recorder(asked))
    assert "--checksum=false" in asked[0] and "--checksum" not in asked[0] and asked[1][-1] == "--checksum", asked
