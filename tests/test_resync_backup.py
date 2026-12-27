"""The remote's versions are saved before a resync replaces them."""

from types import SimpleNamespace

import pytest

from rclone_bisync_manager.exceptions import SyncError
from rclone_bisync_manager.resync_backup import copy_down, list_files, on_both_sides, settle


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
