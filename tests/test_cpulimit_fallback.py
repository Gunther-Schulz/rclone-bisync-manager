"""Regression: a missing cpulimit must NOT abort the sync.

execute_rclone_command previously called run_with_cpulimit unconditionally when
a CPU limit was configured, and run_with_cpulimit raises if cpulimit is absent --
aborting the whole sync before rclone ran. It must instead degrade gracefully and
run rclone without CPU limiting.
"""

import pytest

from rclone_bisync_manager import subprocess_executor as se


def test_missing_cpulimit_falls_back_to_run_command(monkeypatch):
    """cpulimit absent -> run rclone directly, no exception."""
    calls = {}
    # rclone present, cpulimit absent
    monkeypatch.setattr(se, "check_command_exists", lambda cmd: cmd != "cpulimit")

    def _no_cpulimit(*a, **k):
        raise AssertionError("run_with_cpulimit must not be called when cpulimit is absent")

    def _run(args, timeout=None):
        calls["ran"] = args
        return "OK"

    monkeypatch.setattr(se, "run_with_cpulimit", _no_cpulimit)
    # rclone runs through _run_tracked so shutdown can terminate it.
    monkeypatch.setattr(se, "_run_tracked", _run)

    result = se.execute_rclone_command(["rclone", "bisync"], cpulimit_percent=50)

    assert result == "OK"
    assert calls["ran"] == ["rclone", "bisync"]


def test_present_cpulimit_uses_run_with_cpulimit(monkeypatch):
    """cpulimit present -> use it (no behavior change)."""
    calls = {}
    monkeypatch.setattr(se, "check_command_exists", lambda cmd: True)

    def _limited(args, pct, timeout=None):
        calls["limited"] = (args, pct)
        return "LIMITED"

    def _no_direct(*a, **k):
        raise AssertionError("run_command must not be called when cpulimit is available")

    monkeypatch.setattr(se, "run_with_cpulimit", _limited)
    monkeypatch.setattr(se, "run_command", _no_direct)

    result = se.execute_rclone_command(["rclone", "bisync"], cpulimit_percent=50)

    assert result == "LIMITED"
    assert calls["limited"] == (["rclone", "bisync"], 50)


def test_invalid_cpulimit_percent_still_raises(monkeypatch):
    """A nonsensical percentage is still a hard error (unchanged)."""
    monkeypatch.setattr(se, "check_command_exists", lambda cmd: True)
    with pytest.raises(se.SubprocessError):
        se.execute_rclone_command(["rclone", "bisync"], cpulimit_percent=150)


def test_cpulimit_watches_and_the_exit_code_stays_the_commands_own(tmp_path, monkeypatch):
    """Debian's cpulimit prints into the output of what it starts and exits 0 whatever happened."""
    fake = tmp_path / "cpulimit"
    fake.write_text('#!/bin/sh\necho "Process 1 detected"\nexec sleep 60\n')
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    result = se.run_with_cpulimit(["sh", "-c", "echo out; exit 7"], 50)
    assert (result.returncode, result.stdout) == (7, "out\n")


def test_an_interrupted_run_does_not_stay_paused(tmp_path, monkeypatch):
    import subprocess
    fake = tmp_path / "cpulimit"        # pauses the process, as the real one does most of the time
    fake.write_text('#!/bin/sh\nfor last; do :; done\nkill -STOP $last\nexec sleep 60\n')
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    with pytest.raises(subprocess.TimeoutExpired):
        se._run_tracked(["sh", "-c", f"sleep 1; echo done > {tmp_path}/out"], timeout=0.5, cpulimit_percent=50)
    for _ in range(40):
        if (tmp_path / "out").exists():
            return
        import time
        time.sleep(0.1)
    pytest.fail("still paused")
