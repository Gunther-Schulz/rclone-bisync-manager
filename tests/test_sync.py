"""Tests for sync: handle_rclone_exit_code return and error recording."""

from pathlib import Path

import pytest

from rclone_bisync_manager.sync import handle_rclone_exit_code
from rclone_bisync_manager.sync_state_store import SyncStateStore


def test_handle_rclone_exit_code_0_returns_completed(tmp_path: Path, monkeypatch):
    """Exit code 0 returns COMPLETED and clears sync error."""
    store = SyncStateStore(str(tmp_path))
    store.load()
    store.update_sync_error("/path", "Bisync", 1, "old")
    monkeypatch.setattr("rclone_bisync_manager.sync.get_sync_state_store", lambda: store)

    result = handle_rclone_exit_code(0, "/path", "Bisync")
    assert result == "COMPLETED"
    assert "/path" not in store.sync_errors


def test_handle_rclone_exit_code_9_returns_completed(tmp_path: Path, monkeypatch):
    """Exit code 9 (no transfer) returns COMPLETED."""
    store = SyncStateStore(str(tmp_path))
    store.load()
    monkeypatch.setattr("rclone_bisync_manager.sync.get_sync_state_store", lambda: store)

    result = handle_rclone_exit_code(9, "/path", "Resync")
    assert result == "COMPLETED"


def test_handle_rclone_exit_code_nonzero_returns_failed_and_records_error(tmp_path: Path, monkeypatch):
    """Non-zero exit (except 9) returns FAILED and records sync error."""
    store = SyncStateStore(str(tmp_path))
    store.load()
    monkeypatch.setattr("rclone_bisync_manager.sync.get_sync_state_store", lambda: store)

    result = handle_rclone_exit_code(1, "/local/path", "Bisync")
    assert result == "FAILED"
    assert "/local/path" in store.sync_errors
    assert store.sync_errors["/local/path"]["sync_type"] == "Bisync"
    assert store.sync_errors["/local/path"]["error_code"] == 1


def test_handle_rclone_exit_code_unknown_code_returns_failed(tmp_path: Path, monkeypatch):
    """Unknown exit code returns FAILED with message."""
    store = SyncStateStore(str(tmp_path))
    store.load()
    monkeypatch.setattr("rclone_bisync_manager.sync.get_sync_state_store", lambda: store)

    result = handle_rclone_exit_code(99, "/path", "Bisync")
    assert result == "FAILED"
    assert "unknown" in store.sync_errors["/path"]["message"].lower()


def test_sync_command_fails_when_one_job_fails_and_still_runs_the_others(monkeypatch, capsys):
    from types import SimpleNamespace
    from rclone_bisync_manager import commands

    ran = []

    def perform(key, context):
        ran.append(key)
        if key == "b":
            raise RuntimeError("resync failed")
        return key != "a"

    for name, value in {"daemon_is_running": lambda: False, "acquire_sync_lock": lambda: (None, None),
                        "handle_filter_changes": lambda: None, "perform_sync_operations": perform,
                        "build_sync_context": lambda key, *a, **k: SimpleNamespace(
                            log_state=SimpleNamespace(last_log_position=0))}.items():
        monkeypatch.setattr(commands, name, value)
    jobs = {k: SimpleNamespace(active=True) for k in "abc"}
    config = SimpleNamespace(_config=SimpleNamespace(sync_jobs=jobs), specific_sync_jobs=None)
    assert commands.run_sync(SimpleNamespace(), config) == 1
    assert ran == ["a", "b", "c"] and "not synced: a, b" in capsys.readouterr().out
    config._config.sync_jobs = {"c": jobs["c"]}
    assert commands.run_sync(SimpleNamespace(), config) == 0


def test_a_cloud_without_file_times_is_told_once(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from rclone_bisync_manager import runs, sync
    said = []
    monkeypatch.setattr(sync, "notify_user", lambda *a: said.append(a))
    empty = SimpleNamespace(rclone_options={}, bisync_options={}, resync_options={}, rclone_remote="mega", remote="m", local="l")
    context = SimpleNamespace(job=empty, rclone_options={}, bisync_options={}, resync_options={}, exclusion_rules_file=None)
    blind = "NOTICE: WARNING: Modtime compare was requested but at least one remote does not support it. It is recommended\n"
    plain = "INFO  : Setting --ignore-listing-checksum as neither --checksum nor --compare checksum are set.\n"
    sync.report_no_times("j", blind, context)                                   # the checksum sees the change
    assert not said and not runs.no_times("j")
    sync.report_no_times("j", blind + "Path1 and Path2 have no hashes in common; falling back\n", context)
    sync.report_no_times("j", plain + blind, context)
    assert len(said) == 1 and "mega" in said[0][1] and runs.no_times("j") and not runs.files(runs.folder("j"))
    sync.report_no_times("j", "", context)                                       # the config was changed
    assert not runs.no_times("j")
