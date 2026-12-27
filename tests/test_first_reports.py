"""What people reported from other distros: the first sync before the daemon ever ran, and a failure without its reason."""

import os
from types import SimpleNamespace

from rclone_bisync_manager import sync


def context(tmp_path):
    return SimpleNamespace(
        rclone_options={}, bisync_options={}, resync_options={}, exclusion_rules_file=None, dry_run=False, force_bisync=False,
        redirect_rclone_log_output=True, rclone_log_file_path=str(tmp_path / "state" / "logs" / "rclone.log"),
        max_cpu_usage_percent=100, job=SimpleNamespace(rclone_options={}, bisync_options={}, resync_options={}))


def test_the_folder_of_the_rclone_log_is_there_before_rclone_runs(tmp_path):
    args = sync.get_rclone_args("bisync", context(tmp_path))
    log = args[args.index("--log-file") + 1]
    assert os.path.isdir(os.path.dirname(log))


def test_a_failed_run_tells_what_rclone_said(tmp_path, monkeypatch):
    told = []
    monkeypatch.setattr(sync, "log_error", told.append)
    monkeypatch.setattr(sync, "execute_rclone_command",
                        lambda **k: SimpleNamespace(returncode=1, stdout="", stderr="one\nFailed to open log file\n"))
    sync.run_rclone_command(["rclone"], context(tmp_path))
    assert "Failed to open log file" in told[0]


def test_a_good_run_tells_nothing(tmp_path, monkeypatch):
    told = []
    monkeypatch.setattr(sync, "log_error", told.append)
    for code in (0, 9):
        monkeypatch.setattr(sync, "execute_rclone_command", lambda **k: SimpleNamespace(returncode=code, stdout="", stderr="INFO"))
        sync.run_rclone_command(["rclone"], context(tmp_path))
    assert told == []


def test_a_dry_first_sync_is_no_failure(tmp_path, monkeypatch):
    from test_resync_safety import FakeStore, make_context
    ctx, ran = make_context(tmp_path, FakeStore()), []
    monkeypatch.setattr(sync, "resync", lambda *a, **k: ("COMPLETED", 0))
    monkeypatch.setattr(sync, "bisync", lambda *a, **k: ran.append(1) or ("COMPLETED", 0, ""))
    ctx.dry_run = True
    sync.perform_sync_operations("j1", context=ctx)
    assert ran == []
    ctx.dry_run = False
    sync.perform_sync_operations("j1", context=ctx)
    assert ran == [1]
