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
    assert "77" in text and buttons == ("end",) and t.headline(None, [], silent=77) == "The daemon does not answer"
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


@pytest.fixture
def daemon(tmp_path, monkeypatch):
    from rclone_bisync_manager import daemon_state
    from rclone_bisync_manager.config import set_config
    from rclone_bisync_manager.sync_state_store import _store_ref
    path = tmp_path / "config.yaml"
    path.write_text(f"local_base_path: {tmp_path}\nsync_jobs:\n  a:\n    local: a\n    rclone_remote: r\n    remote: a\n    schedule: \"0 6 * * *\"\n")
    c = config(path)
    store = SyncStateStore(str(tmp_path / "cache"))
    store.load()
    monkeypatch.setitem(_store_ref, 0, store) if isinstance(_store_ref, dict) else monkeypatch.setattr(df, "get_sync_state_store", lambda: store)
    set_config(c)
    state = daemon_state.DaemonRuntimeState()
    state.in_limbo, state.args = False, ARGS
    told = []
    monkeypatch.setattr(daemon_state, "daemon_state", state)
    monkeypatch.setattr(df, "_daemon_config", c)
    monkeypatch.setattr(df, "_daemon_scheduler", SyncScheduler())
    monkeypatch.setattr(df, "notify_user", lambda *a: told.append(a))
    monkeypatch.setattr(df, "handle_filter_changes", lambda: None)
    yield SimpleNamespace(path=path, config=c, state=state, store=store, told=told)
    set_config(None)


def test_a_broken_reload_keeps_the_old_settings(daemon):
    good = daemon.path.read_text()
    daemon.path.write_text(good.replace("0 6 * * *", "0 99 * * *"))
    assert not df.reload_config()
    assert not daemon.state.in_limbo and "a" in daemon.config._config.sync_jobs and "0 6" in daemon.config._config.sync_jobs["a"].schedule
    assert len(daemon.told) == 1 and "still run" in daemon.told[0][1] and 'schedule: "0 99' in daemon.told[0][1]
    text, buttons = t.notice({sp.RUNNING: True, sp.CONFIG_REFUSED: daemon.state.config_refused})
    assert "still run" in text and 'line 7: schedule: "0 99' in text and buttons == ("config", "reload")
    daemon.path.write_text(good.replace("0 6", "0 7"))
    assert df.reload_config() and daemon.state.config_refused is None and "0 7" in daemon.config._config.sync_jobs["a"].schedule


def test_tried_again_when_the_other_side_was_away(daemon, monkeypatch):
    queued = []
    monkeypatch.setattr(df, "add_to_sync_queue", queued.append)
    local = os.path.join(str(daemon.config._config.local_base_path), "a")
    says = lambda words, kind="Bisync": daemon.store.update_sync_error(local, kind, 1, words)        # noqa: E731
    waits = []
    for _ in range(4):
        says("The other side cannot be reached.")
        df.plan_retry(daemon.state, "a")
        at = daemon.state.retries["a"][1]
        waits.append(at and round((at - datetime.now()).total_seconds() / 60))
    assert waits == [5, 15, 60, None]
    daemon.state.retries["a"] = (1, datetime.now())
    daemon.state.pause = {"until": None}
    df.try_again(daemon.state)
    assert not queued
    daemon.state.pause = None
    df.try_again(daemon.state)
    df.try_again(daemon.state)
    assert queued == ["a"]
    for error, owed in (("The other side refuses the login", None), ("The other side cannot be reached.", "broken")):
        daemon.state.retries["a"] = (1, None)
        daemon.store.sync_state.resync_reasons["a"] = owed
        says(error)
        df.plan_retry(daemon.state, "a")
        assert "a" not in daemon.state.retries
    says("The other side cannot be reached.", "Resync")
    df.plan_retry(daemon.state, "a")
    assert "a" in daemon.state.retries


def test_the_card_of_a_job_that_is_tried_again():
    v = t.job_view("j", {sp.SYNC_STATUS: "FAILED", sp.RESYNC_STATUS: "COMPLETED", sp.RETRY_AT: datetime.now().isoformat(),
                         sp.JOB_ERROR: {"kind": "network", "message": "x"}}, {})
    assert v.state == "queue" and "tried again at" in v.text and "tried again" in t.headline({sp.RUNNING: True}, [v])
