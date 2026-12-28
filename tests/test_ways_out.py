"""States in which somebody would be stuck: what the window says, and what goes on by itself."""
import json
import os
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from rclone_bisync_manager import autostart, daemon_functions as df, starter, status_protocol as sp, tray_text as t, tray_watch
from rclone_bisync_manager.config import Config
from rclone_bisync_manager.scheduler import SyncScheduler
from rclone_bisync_manager.sync_state_store import SyncStateStore

ARGS = SimpleNamespace()


def config(path):
    c = Config()
    c.set_config_file(str(path))
    c.load_and_validate_config(ARGS)
    return c


def test_the_example_is_valid_syncs_nothing_and_replaces_nothing(tmp_path):
    path = tmp_path / "x" / "config.yaml"
    starter.create(str(path))
    assert not any(j.active for j in config(path)._config.sync_jobs.values())
    with pytest.raises(FileExistsError):
        starter.create(str(path))
    text, buttons = t.notice({sp.RUNNING: True, sp.SYNC_JOBS: {}})
    assert "switch it on" in text and buttons == ("config", "reload")
    assert t.notice(None, "Configuration file not found: x")[1] == ("create",)


def test_a_config_is_changed_when_its_content_is(tmp_path):
    path = tmp_path / "config.yaml"
    starter.create(str(path))
    c = config(path)
    text = path.read_text()
    c.check_config_changed()
    os.utime(path, (time.time() + 9,) * 2)
    c.check_config_changed()
    assert not c.config_changed_on_disk                             # touched only
    path.write_text(text.replace("hour", "Hour"))
    os.utime(path, (1_000_000,) * 2)
    c.check_config_changed()
    assert c.config_changed_on_disk and c.settled_change()          # an older file put back
    path.write_text(text)
    c.check_config_changed()
    assert not c.config_changed_on_disk                             # as it was
    path.write_text("")
    with pytest.raises(ValueError, match="empty"):
        c.load_and_validate_config(ARGS)
    c.check_config_changed()
    assert not c.settled_change()                                   # a broken one is tried once


def test_the_clock_was_wrong(monkeypatch):
    s = SyncScheduler()
    job = SimpleNamespace(active=True, schedule="0 * * * *")
    s.schedule_task("a", datetime.now() + timedelta(days=1500))
    monkeypatch.setattr(df, "_daemon_scheduler", s)
    monkeypatch.setattr(df, "_daemon_config", SimpleNamespace(_config=SimpleNamespace(sync_jobs={"a": job})))
    monkeypatch.setattr(df, "_keep_what_the_pause_holds", lambda state: None)
    now = time.time() - time.monotonic()
    df.plan_after_clock_change(now - 5000)                          # set forward, or awake after a sleep
    assert s.get_next_task().scheduled_time > datetime.now() + timedelta(days=1000)
    df.plan_after_clock_change(now + 5000)
    assert s.get_next_task().scheduled_time < datetime.now() + timedelta(hours=1, seconds=5)


def test_a_state_file_that_holds_no_table(tmp_path):
    for name in ("sync_state.json", "sync_errors.json"):
        (tmp_path / name).write_text("[]")
    s = SyncStateStore(str(tmp_path))
    s.load()
    assert s.sync_state.sync_status == {} and s.sync_errors == {}


def test_start_at_login(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert not autostart.is_on()
    autostart.switch(True, '/a b/$tray', "/c%d.yaml")
    with open(autostart.path()) as f:
        text = f.read()
    assert autostart.is_on() and 'Exec="/a b/\\\\$tray" "--background" "--config" "/c%%d.yaml"' in text
    with open(autostart.path(), "a") as f:
        f.write("Hidden=true\n")
    assert not autostart.is_on()
    autostart.switch(False, "x")
    autostart.switch(False, "x")
    assert not os.path.exists(autostart.path())


def test_the_last_error_of_a_start():
    said = ("Using config file: x\nError loading configuration: Error parsing YAML\n  line 3\n")
    assert tray_watch.start_problem(said) == "Error parsing YAML\n  line 3"
    said = "Initializing daemon...\nError starting daemon: Error: Daemon is already running (PID: 5)\nFull traceback:\nTraceback (most"
    assert tray_watch.start_problem(said) == "Daemon is already running (PID: 5)"


def test_a_daemon_that_is_silent_or_older(monkeypatch):
    text, buttons = t.notice(None, None, silent=77)
    assert "77" in text and not buttons and t.headline(None, [], silent=77) == "The daemon does not answer"
    w = tray_watch.DaemonWatch()
    monkeypatch.setattr(tray_watch, "living_daemon", lambda: None)
    mine = tray_watch.RUNNING_CODE
    for code, installed, old in ((mine, mine, False), (5, mine, True), (mine, 6, True), (None, mine, True)):
        monkeypatch.setattr(tray_watch, "installed_code", lambda: installed)
        w.take({sp.RUNNING: True, sp.CODE: code})
        w.take({sp.RUNNING: True, sp.CODE: code})
        assert w.outdated is old
    assert t.notice({sp.RUNNING: True}, outdated=True)[1] == ("restart",)


def job(**error):
    return t.job_view("j", {sp.SYNC_STATUS: "FAILED", sp.RESYNC_STATUS: "COMPLETED", sp.LOCAL: "/b/j", sp.REMOTE: "r:j",
                            sp.JOB_ERROR: {"message": "x", **error}}, {})


def test_the_folder_is_back_and_the_menu_starts():
    for kind in ("empty", "base"):
        assert job(kind=kind, side="local", back=True).actions == [("run", "Sync now")]
        assert "back" not in job(kind=kind, side="local", back=False).title
    entries = [e[0] for e in t.menu("x", [], False, False, True) if e]
    assert "Start the daemon" in entries and "Quit window and icon" in entries
    v = t.job_view("j", {sp.REMOTE: "r:j"}, {sp.CURRENTLY_SYNCING: "j", sp.PROGRESS: {"still": 500, "listed": 0, "copied": 0, "queued": 0}})
    assert "8 min" in v.text and "r:j" in v.text
