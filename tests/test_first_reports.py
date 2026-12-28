"""What people reported from other distros: the first sync before the daemon ever ran, and a failure without its reason."""

import os
from types import SimpleNamespace

import pytest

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
    ctx.state_store.sync_state.resync_status["j1"] = "NONE"
    os.makedirs(os.path.join(ctx.local_base_path, ctx.job.local), exist_ok=True)
    open(os.path.join(ctx.local_base_path, ctx.job.local, "a"), "w").close()        # a job with nothing in it needs no bisync
    ctx.dry_run = True
    sync.perform_sync_operations("j1", context=ctx)
    assert ran == []
    ctx.dry_run = False
    sync.perform_sync_operations("j1", context=ctx)
    assert ran == [1]


@pytest.mark.parametrize("flag,expected", [(False, None), (True, True)])
def test_a_one_off_sync_leaves_dry_run_to_the_config_unless_asked(monkeypatch, flag, expected):
    from rclone_bisync_manager import commands
    seen = []
    monkeypatch.setattr(commands, "daemon_is_running", lambda: False)
    monkeypatch.setattr(commands, "acquire_sync_lock", lambda: (1, None))
    monkeypatch.setattr(commands, "release_sync_lock", lambda fd: None)
    monkeypatch.setattr(commands, "handle_filter_changes", lambda: None)
    monkeypatch.setattr(commands, "perform_sync_operations", lambda *a, **k: True)
    monkeypatch.setattr(commands, "build_sync_context", lambda *a, **k: seen.append(k["dry_run_override"])
                        or SimpleNamespace(log_state=SimpleNamespace(last_log_position=0)))
    config = SimpleNamespace(_config=SimpleNamespace(sync_jobs={"j": SimpleNamespace(active=True)}))
    assert commands.run_sync(SimpleNamespace(dry_run=flag), config) == 0
    assert seen == [expected]


def test_a_test_run_does_not_reach_the_desktop():
    import shutil
    assert "home" in shutil.which("notify-send") and shutil.which("notify-send") != "/usr/bin/notify-send"


@pytest.mark.parametrize("version,fits", [("v1.60.1-DEV", False), ("v1.66.0", True), ("v2.0.0", True), ("nonsense", True)])
def test_a_too_old_rclone_is_named(tmp_path, monkeypatch, version, fits):
    from rclone_bisync_manager import subprocess_executor as se
    fake = tmp_path / "rclone"
    fake.write_text(f"#!/bin/sh\necho rclone {version}\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    assert (se.rclone_problem() is None) == fits
