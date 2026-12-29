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
    assert v.state == "queue" and "tried again at" in v.text and "next try" in t.headline({sp.RUNNING: True}, [v])


def test_a_try_again_outlives_a_restart(daemon):
    from rclone_bisync_manager import daemon_state
    local = os.path.join(str(daemon.config._config.local_base_path), "a")
    daemon.store.update_sync_error(local, "Bisync", 1, "The other side cannot be reached.")
    df.plan_retry(daemon.state, "a")
    again = SyncStateStore(daemon.store.cache_dir)
    again.load()
    daemon.store.sync_state.retries = again.sync_state.retries
    fresh = daemon_state.DaemonRuntimeState()
    df.read_retries(fresh)
    assert fresh.retries == daemon.state.retries and fresh.retries["a"][0] == 1
    fresh.shutting_down = True      # cut off by the end of the daemon: what was planned stays
    daemon.store.update_sync_error(local, "Bisync", 1, "something else")
    df.plan_retry(fresh, "a")
    assert "a" in fresh.retries
    daemon.store.sync_state.retries = {"a": "nonsense", "b": [1]}
    df.read_retries(daemon_state.DaemonRuntimeState())


def test_rclones_words_are_for_the_log():
    from rclone_bisync_manager.reasons import cause, kind_of, plain
    said = cause('CRITICAL: Failed to create file system for "o:l": NewFs: couldn\'t connect SSH: dial tcp 127.0.0.1:2022: connect: connection refused')
    assert "dial tcp" in said and plain(said) == "The other side cannot be reached. Is the network away?"
    v = t.job_view("j", {sp.SYNC_STATUS: "FAILED", sp.RESYNC_STATUS: "COMPLETED", sp.JOB_ERROR: {
        "kind": "network", "message": f"Not started, nothing was changed: o:l could not be looked at. {said}. The next run tries again."}}, {})
    assert v.text == "The other side cannot be reached. Is the network away?"
    assert kind_of(plain("no idea")) == "other" and plain('x rclone says: "y"') == 'x rclone says: "y"'


def test_a_cloud_that_is_not_set_up(monkeypatch):
    from rclone_bisync_manager import relogin
    from rclone_bisync_manager.reasons import cause, kind_of
    monkeypatch.setattr(relogin, "conf_path", lambda option=None: "x")
    monkeypatch.setattr(relogin, "remotes", lambda path: ["cloud", "office"])
    said = cause('CRITICAL: Failed to create file system for "mycloud:e": didn\'t find section in config file ("mycloud")')
    assert kind_of(said) == "no_remote" and 'called "mycloud"' in said and "There are: cloud, office." in said


def test_in_sync_says_as_of_when_and_what_else_is_true():
    now = datetime(2026, 12, 28, 17, 0)
    job = {sp.SYNC_STATUS: "COMPLETED", sp.RESYNC_STATUS: "COMPLETED", sp.LAST_GOOD: "2026-12-28T16:42:00", sp.LOCAL: "/b/p", sp.REMOTE: "c:p"}
    plain, status = t.job_view("p", job, {}, now), {sp.RUNNING: True}
    old = t.job_view("q", {**job, sp.LAST_GOOD: "2026-12-27T09:00:00", sp.MISSED: "2026-12-28T06:00:00"}, {}, now)
    gone = t.job_view("r", {**job, sp.DELETED: {"at": "2026-12-28T16:41:00", "local": 0, "remote": 4, "names": ["a", "b", "c", "d"]}}, {}, now)
    twice = t.job_view("s", {**job, sp.KEPT_TWICE: [["x.conflict1", "x.conflict2"]]}, {}, now)
    assert plain.title == "In sync as of 16:42" and t.headline(status, [plain], now=now) == "All in sync as of 16:42"
    assert t.headline(status, [plain, old], now=now) == "All in sync as of yesterday 09:00, q: a run was missed" and "06:00 did not take place" in old.text
    assert "4 files were deleted on c:p at 16:41, because they were gone here: a, b, c, d" in gone.text and "r: files were deleted" in t.headline(status, [gone], now=now)
    assert "s: a file in two versions" in t.headline(status, [twice], now=now)
    refused = {**status, sp.CONFIG_REFUSED: {"error": "x"}}
    assert t.headline(refused, [plain], now=now) == "The changed config has an error, all in sync as of 16:42"


def test_a_job_that_waits_for_its_next_try_is_not_green_and_not_at_the_bottom():
    good = {sp.SYNC_STATUS: "COMPLETED", sp.RESYNC_STATUS: "COMPLETED"}
    held = {sp.SYNC_STATUS: "FAILED", sp.RESYNC_STATUS: "COMPLETED", sp.RETRY_AT: datetime.now().isoformat(), sp.JOB_ERROR: {"kind": "network", "message": "x"}}
    status = {sp.RUNNING: True, sp.SYNC_JOBS: {"a": good, "b": held}}
    assert sp.status_to_display_state(status) == sp.DaemonState.WAITING and [j.key for j in t.jobs_of(status)] == ["b", "a"]


def test_a_missed_run():
    from rclone_bisync_manager.status_server import _missed
    started = datetime(2026, 12, 28, 9, 0)
    assert _missed("0 6 * * *", {"last_sync": datetime(2026, 12, 27, 6, 1)}, started) == datetime(2026, 12, 28, 6, 0)
    assert _missed("0 6 * * *", {"last_sync": datetime(2026, 12, 28, 6, 1)}, started) is None
    assert _missed("0 6 * * *", {"last_sync": datetime(2026, 12, 28, 9, 5)}, started) is None and _missed("", {"last_sync": None}, started) is None


def test_the_question_about_start_at_login(tmp_path, monkeypatch):
    from rclone_bisync_manager import autostart
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "c"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "s"))
    assert autostart.to_ask()
    wants = tmp_path / "c/systemd/user/default.target.wants"
    wants.mkdir(parents=True)
    (wants / "rclone-bisync-manager.service").symlink_to("/nowhere")
    assert not autostart.to_ask()
    (wants / "rclone-bisync-manager.service").unlink()
    autostart.decline()
    assert not autostart.to_ask()


def test_a_folder_that_is_empty_needs_no_rclone_to_say_what_comes():
    from rclone_bisync_manager import resync_plan
    plan = resync_plan.make("c:p", "/b/p", {}, [], ["b", "a"], None, "newer")
    assert plan["to_local"] == ["a", "b"] and plan["to_local_count"] == 2 and not plan["to_remote_count"] and not plan["differ_count"]


def test_the_log_names_the_way_in_a_terminal_when_deletions_are_held_back(monkeypatch):
    from rclone_bisync_manager import sync
    said = []
    monkeypatch.setattr(sync, "log_message", lambda text, *more: said.append(text))
    sync.without_window("my photos", sync.explain('ERROR : Safety abort: too many deletes (>50%, 7 of 10) on Path2 "/l/". Run with --force'))
    assert len(said) == 1 and "sync 'my photos' --force-bisync` deletes them" in said[0] and "--resync" in said[0]
    sync.without_window("p", None)
    assert len(said) == 1


def test_a_run_that_was_cut_off_is_done_again(daemon, monkeypatch):
    from rclone_bisync_manager import sync
    queued, kept, context = [], daemon.store.sync_state, SimpleNamespace(dry_run=False, state_store=daemon.store)
    monkeypatch.setattr(df, "add_to_sync_queue", queued.append)
    sync.note_run("a", SimpleNamespace(dry_run=True, state_store=daemon.store), begins=True)
    assert not kept.unfinished
    sync.note_run("a", context, begins=True)
    after = SyncStateStore(daemon.store.cache_dir)
    after.load()
    assert list(after.sync_state.unfinished) == ["a"]        # what a power cut leaves behind
    daemon.state.pause = {"until": None}
    df.go_on_after_cut(daemon.state)
    daemon.state.pause, daemon.state.currently_syncing = None, "a"
    df.go_on_after_cut(daemon.state)
    daemon.state.currently_syncing = None
    kept.resync_reasons["a"] = "filters"        # the user can look at that resync before
    df.go_on_after_cut(daemon.state)
    assert not queued
    kept.resync_reasons["a"] = "asked"
    df.go_on_after_cut(daemon.state)
    assert queued == ["a"]
    sync.note_run("a", context, begins=False)
    df.go_on_after_cut(daemon.state)
    assert queued == ["a"] and not kept.unfinished


@pytest.mark.parametrize("stopping, by_hand, unfinished, tries", [(False, True, [], 1), (False, False, [], 3), (True, True, ["a"], 0)])
def test_the_end_of_a_run_is_written_down(daemon, monkeypatch, stopping, by_hand, unfinished, tries):
    """Also of one that could not begin, else it is queued every second. A try by hand uses up none of those that go by themselves."""
    def run(key, context):
        daemon.store.sync_state.unfinished["a"] = "2026-12-28T10:00:00"
        daemon.state.shutting_down = stopping
        daemon.store.update_sync_error(os.path.join(str(daemon.config._config.local_base_path), "a"), "Bisync", 1, "The other side cannot be reached.")
        raise OSError("away")
    monkeypatch.setattr(df, "perform_sync_operations", run)
    monkeypatch.setattr("rclone_bisync_manager.sync_context.get_sync_state_store", lambda: daemon.store)
    monkeypatch.setattr(df, "tell_failure", lambda *a: None)
    daemon.state.retries["a"] = (2, None)
    df.add_to_sync_queue("a")
    if by_hand:
        daemon.state.automatic.discard("a")
    df.process_sync_queue()
    assert list(daemon.store.sync_state.unfinished) == unfinished
    assert daemon.state.retries.get("a", (0,))[0] == tries


def test_a_config_that_cannot_be_read_says_where(daemon):
    daemon.path.write_text(daemon.path.read_text() + "x: {a: 1\ny: 2\n")
    with pytest.raises(ValueError) as e:
        daemon.config.load_and_validate_config(ARGS)
    assert "\n" not in str(e.value) and "line 9" in str(e.value) and "y: 2" in str(e.value)


def test_other_folders_than_at_the_last_run_are_not_in_sync():
    job = {sp.SYNC_STATUS: "COMPLETED", sp.RESYNC_STATUS: "COMPLETED", sp.LAST_GOOD: "2026-12-28T10:00:00", sp.MOVED: True}
    status = {sp.RUNNING: True, sp.SYNC_JOBS: {"j": job}}
    jobs = t.jobs_of(status)
    assert jobs[0].state == "new" and "other folders" in jobs[0].text and "in sync" not in t.headline(status, jobs).lower()
    assert sp.status_to_display_state(status) == sp.DaemonState.WAITING


def test_small_words_of_the_testers():
    from rclone_bisync_manager import sync, tray_runs
    gone = "ERROR : Local file system at /r/x: error reading source root directory: directory not found"
    assert "nothing to sync yet" in sync._resync_reason_of(gone, True) and "had files there" in sync._resync_reason_of(gone, False)
    assert "of photos only" in tray_runs.search([("p", {"job": "photos", "started": "2026-12-28T10:00:00"})], "x", job="photos")[1]
    assert "cannot start again" in t.stop_question(None, refused=True).text and "cannot start" not in t.stop_question(None).text


@pytest.mark.parametrize("name", ["resilient", "recover"])
@pytest.mark.parametrize("options, given", [({}, True), ({"x": False}, False), ({"x": None}, True)])
def test_resilient_and_recover_unless_the_config_says_otherwise(options, given, name):
    options = {name: v for v in options.values()}
    from rclone_bisync_manager import sync
    job = SimpleNamespace(rclone_options={}, bisync_options=options, resync_options={})
    context = SimpleNamespace(rclone_options={}, bisync_options={}, resync_options={}, job=job, dry_run=False, force_bisync=False,
                              exclusion_rules_file=None, rclone_log_file_path=None, resync_mode=None, redirect_rclone_log_output=False)
    assert (f"--{name}" in sync.get_rclone_args("bisync", context)) is given
    assert f"--{name}" not in sync.get_rclone_args("resync", context)


def test_try_again_says_when_it_is_a_resync():
    job = {sp.SYNC_STATUS: "FAILED", sp.RESYNC_STATUS: "FAILED", sp.LOCAL: "/b/j", sp.JOB_ERROR: {"kind": "empty", "side": "local", "message": "x"}}
    assert "come back" in t.job_view("j", {**job, sp.RESYNC_REASON: "broken"}, {}).text
    assert "come back" not in t.job_view("j", {**job, sp.RESYNC_STATUS: "COMPLETED"}, {}).text


def test_a_failure_held_back_is_told_when_no_try_follows(monkeypatch):
    """The server fails in the middle, the job needs a resync now, and that waits for its planned time: nobody heard of it."""
    from rclone_bisync_manager import sync
    told, body = [], "The other side did not answer as it should. rclone says: \"x\""
    state = SimpleNamespace(sync_state=SimpleNamespace(resync_reasons={"a": "broken"}))
    monkeypatch.setattr(sync, "notify_user", lambda *a: told.append(a))
    monkeypatch.setattr(sync, "get_sync_state_store", lambda: state)
    monkeypatch.setattr(sync, "_shutting_down", lambda: False)
    sync.TOLD.clear()
    for soon in (True, False):
        sync.HOLD.add("a")
        sync.tell_once("a", "Sync of a: failed", body)
        assert not told
        sync.tell_withheld("a", soon)
        assert bool(told) is not soon and not sync.WITHHELD
    assert told[0][0] == "a: the other side has a problem" and "needs a resync now" in told[0][1] and "rclone says" not in told[0][1]
    sync.TOLD.clear()


@pytest.mark.parametrize("change, said", [
    ({"shedule": "x"}, "Did you mean schedule?"), ({"active": "maybe"}, "active has to be true or false"),
    ({"rclone_remote": None}, "rclone_remote has to be one text"), ({"schedule": "every hour"}, "is no time this program knows")])
def test_a_mistake_in_the_config_is_said_in_words(change, said, tmp_path):
    from rclone_bisync_manager.config import Config
    import yaml
    job = {"local": "a", "rclone_remote": "c", "remote": "a", **change}
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump({"local_base_path": str(tmp_path), "sync_jobs": {"docs": job}}))
    c = Config()
    c.config_file = str(path)
    with pytest.raises(ValueError) as e:
        c.load_and_validate_config(SimpleNamespace(config=str(path), command="x"))
    assert str(e.value).startswith("Job 'docs': ") and said in str(e.value) and "Value error" not in str(e.value)


def test_a_removed_job_is_named_among_what_is_not_in_force(tmp_path):
    from rclone_bisync_manager.config import Config
    c = Config()
    c.config_file = str(tmp_path / "c")
    c.in_force = "sync_jobs:\n  a:\n    local: a\n    remote: a\n  b:\n    local: b\n    remote: b\nlast: 1\n"
    (tmp_path / "c").write_text("sync_jobs:\n  a:\n    local: a\n    remote: a\nlast: 1\n")
    assert c.not_in_force() == ["taken out: b: (and 2 more lines below it)"]
    (tmp_path / "c").write_text("sync_jobs:\n  a:\n    local: a\n    remote: [\nlast: 1\n")
    assert "taken out: b:" in c.not_in_force()


# --- the reports of C1 and C2
def test_a_dry_run_is_never_called_in_sync():
    now = datetime(2026, 12, 28, 19, 10)
    for left in ({}, {sp.RESYNC_REASON: "filters", sp.RESYNC_STATUS: "NONE"}, {sp.SYNC_STATUS: "FAILED", sp.JOB_ERROR: {"kind": "network", "message": "x"}}):
        job = {sp.SYNC_STATUS: "COMPLETED", sp.RESYNC_STATUS: "COMPLETED", sp.LAST_GOOD: "2026-12-28T19:05:00", sp.DRY_RUN: True, **left}
        for others in ({}, {"b": {**job, sp.DRY_RUN: False, **{k: "COMPLETED" for k in left if "STATUS" in k}}} if not left else {}):
            s = {"running": True, sp.SYNC_JOBS: {"a": job, **others}}
            jobs = t.jobs_of(s, now)
            assert "Dry run" in jobs[0].title + jobs[-1].title and not t.headline(s, jobs, now=now).startswith("All in sync")
            assert "dry run" in t.headline(s, jobs, now=now).lower()
    q = t.dry_question(t.Question("x", "will be copied", "Resync"), job)
    assert q.text.startswith("This job is a dry run") and t.dry_question(t.Question("x", "y", "z"), {}).text == "y"


def test_a_resync_that_waits_for_the_user_is_no_green_icon():
    job = {sp.SYNC_STATUS: "COMPLETED", sp.RESYNC_STATUS: "NONE", sp.RESYNC_REASON: "filters"}
    assert sp.status_to_display_state({"running": True, sp.SYNC_JOBS: {"a": job}}) == sp.DaemonState.SYNC_ISSUES


def test_names_that_begin_like_rclones_own_marks():
    from rclone_bisync_manager.runs import Words
    w = Words()
    for line in ('Synching Path1 "r:/" with Path2 "/l/"', "- Path1    Queue copy to Path2       - /l/- liste.txt", "- Path2    Do queued copies to                          - Path1",
                 "- liste.txt: Copied (new)", "- alt.txt: Deleted", "x: Copied (new)"):
        w.hear("2026/12/28 11:00:00 INFO  : " + line)
    assert w.changes == [["new", "remote", "- liste.txt"], ["deleted", "remote", "- alt.txt"], ["new", "remote", "x"]]


def test_a_file_kept_in_two_versions_is_not_told_as_deleted(tmp_path, monkeypatch):
    from rclone_bisync_manager import deletions
    before, after = tmp_path / "before", tmp_path / "after"
    line = '- {} - - 2026-12-28T11:00:0{}.000000000+0000 "{}"\n'
    before.write_text("".join(line.format(9, i, f"f{i}") for i in range(8)))
    w = deletions.Watch(str(tmp_path), {"workdir": str(tmp_path / "none")})
    for names, told in (([f"f{i}.conflict{n}" for i in range(4) for n in (1, 2)], None), ([], 4)):
        after.write_text("".join(line.format(9, i, f"f{i}") for i in range(4, 8)) + "".join(line.format(5, 1, n) for n in names))
        w.earlier = {str(after): ((0, 0), deletions.read_listing(str(before)))}
        monkeypatch.setattr(deletions, "_listings", lambda *a: [str(after)])
        found = w.result()
        assert found is None if told is None else len(found[0]) + len(found[1]) == told


def test_two_jobs_of_the_same_name_are_an_error(tmp_path):
    c = Config()
    c.config_file = str(tmp_path / "c.yaml")
    job = "    local: a\n    rclone_remote: c\n    remote: a\n"
    for text, said in ((f"sync_jobs:\n  a:\n{job}  a:\n{job}", "the job a stands there a second time, the first is in line 3"),
                       (f"sync_jobs:\n  a:\n{job}sync_jobs:\n  b:\n{job}", "Put all jobs below one")):
        (tmp_path / "c.yaml").write_text(f"local_base_path: {tmp_path}\n{text}")
        with pytest.raises(ValueError) as e:
            c.load_and_validate_config(SimpleNamespace(command="x"))
        assert said in str(e.value)


def test_a_filter_changed_back_before_any_run_owes_no_resync(tmp_path, monkeypatch):
    from rclone_bisync_manager import utils
    store = SyncStateStore(str(tmp_path))
    now, state = ["A"], store.sync_state
    monkeypatch.setattr(utils, "compute_filter_fingerprint", lambda *a, **k: now[0])
    cfg = SimpleNamespace(_config=SimpleNamespace(sync_jobs={"a": None}))
    state.sync_status["a"] = state.resync_status["a"] = "COMPLETED"

    def filters(f):
        now[0] = f
        utils._mark_changed_filters(cfg, store, [])
        return state.resync_status["a"], state.resync_reasons.get("a")
    assert filters("A") == ("COMPLETED", None)
    assert filters("B") == filters("C") == ("NONE", "filters") and filters("A") == ("COMPLETED", None)
    filters("B")
    state.filters_before.pop("a")       # what a run does when it begins
    assert filters("A") == ("NONE", "filters")


def test_rclone_that_was_ended_gives_no_success_as_the_reason():
    from rclone_bisync_manager import sync
    assert "ended from outside" in sync.reason_of("2026/12/28 11:00:00 INFO  : n0: Copied (new)\n")
    assert "went wrong" in sync.reason_of("went wrong\n") and "limit" in sync.reason_of("INFO  : x\n2026/12/28 11:00:00 NOTICE: limit\n")


def test_sync_all_leaves_out_what_would_bring_deleted_files_back():
    ok = {sp.SYNC_STATUS: "COMPLETED", sp.RESYNC_STATUS: "COMPLETED"}
    owes = {**ok, sp.RESYNC_STATUS: "NONE", sp.RESYNC_REASON: "filters"}
    runs, out = t.for_sync_all({sp.SYNC_JOBS: {"a": ok, "b": owes, "c": {sp.SYNC_STATUS: "NONE", sp.RESYNC_STATUS: "NONE"}, "d": {**owes, sp.DRY_RUN: True}}})
    assert sorted(runs) == ["a", "c", "d"] and out == ["b"]
    q = t.left_out(3, 4, out)
    assert q.title.startswith("3 of 4 jobs run now") and q.text.startswith("b needs a resync first") and not q.yes


# --- the promises of P1
@pytest.mark.parametrize("text, said", [
    ("rclone_options:\n  max_delete: 5\n  max_delete: 90\nsync_jobs:\n  a: {local: a, rclone_remote: c, remote: a}\n", "max_delete of rclone_options stands there a second time, the first is in line 3"),
    ("sync_jobs:\n  a: {local: a, rclone_remote: c, remote: a, remote: b}\n", "remote of sync_jobs / a stands"),
    ("sync_jobs:\n  a: {local: a, rclone_remote: 'c:', remote: a}\n", "write the name without the colon at the end: c."),
    ("sync_jobs:\n  a: {local: a, rclone_remote: c, remote: 'c:a'}\n", "remote is the folder alone"),
    ("sync_jobs:\n  a: {local: a, rclone_remote: ':sftp,host=x', remote: 'a:b'}\n", None)])
def test_what_would_be_taken_otherwise_than_it_was_meant(tmp_path, text, said):
    c = Config()
    c.config_file = str(tmp_path / "c.yaml")
    (tmp_path / "c.yaml").write_text(f"local_base_path: {tmp_path}\n{text}")
    if said is None:
        return c.load_and_validate_config(SimpleNamespace(command="x"))
    with pytest.raises(ValueError) as e:
        c.load_and_validate_config(SimpleNamespace(command="x"))
    assert said in str(e.value)


def test_another_config_for_a_running_daemon_is_refused(monkeypatch, tmp_path):
    from rclone_bisync_manager import commands
    a = SimpleNamespace(command="add-sync", config=str(tmp_path / "other"))
    monkeypatch.setattr(commands, "request_status", lambda: {"config_file_location": str(tmp_path / "one")})
    assert "uses" in commands._other_config(a)
    a.config = str(tmp_path / "one")
    assert commands._other_config(a) is None
    a.command, a.config = "sync", str(tmp_path / "other")
    assert commands._other_config(a) is None


@pytest.mark.parametrize("line, said", [("  a: {local: a, rclone_remote: c, remote: a, schedule: '54 20 * * * *'}", "has five parts"),
                                        ("  a:\n\tlocal: a", "there is a tab in this line")])
def test_slips_in_the_config_are_named(tmp_path, line, said):
    c = Config()
    c.config_file = str(tmp_path / "c.yaml")
    (tmp_path / "c.yaml").write_text(f"local_base_path: {tmp_path}\nsync_jobs:\n{line}\n")
    with pytest.raises(ValueError, match=said):
        c.load_and_validate_config(SimpleNamespace(command="x"))


def test_warnings_about_the_config_reach_the_window(tmp_path):
    c = Config()
    c.config_file = str(tmp_path / "c.yaml")
    (tmp_path / "c.yaml").write_text(f"local_base_path: {tmp_path}\nsync_jobs:\n  a: {{local: x, rclone_remote: c, remote: a, rclone_options: {{max_size: 1M}}}}\n"
                                     "  b: {local: x/sub, rclone_remote: c, remote: b}\n  d: {local: d, rclone_remote: c, remote: ''}\n"
                                     "  idle: {local: x, rclone_remote: c, remote: a, active: false}\n  e: {local: xy, rclone_remote: k, remote: a}\n")
    for _ in range(2):      # not twice as many at the second reading
        c.load_and_validate_config(SimpleNamespace(command="x"))
        said = "\n".join(c.warnings)
        assert len(c.warnings) == 4 and "Job a filters by max_size" in said and "one inside the other" in said and " e " not in said and "idle" not in said


def test_a_failure_belongs_to_the_folders_it_happened_with(tmp_path):
    from rclone_bisync_manager.sync_state_store import SyncStateStore
    store = SyncStateStore(str(tmp_path))
    store.remotes["/b/x"] = "c:wrong"
    store.update_sync_error("/b/x", "Sync", 1, "m")
    assert store.error_of("/b/x", "c:wrong") and store.error_of("/b/x", "c:right") is None
    del store.sync_errors["/b/x"]["remote"]         # written by an earlier version
    assert store.error_of("/b/x", "c:right")


def test_a_schedule_written_while_the_daemon_runs_has_missed_nothing():
    from rclone_bisync_manager.status_server import _since_start
    state = SimpleNamespace(schedules={})
    assert _since_start(state, "a", "0 18 * * *") == "0 18 * * *" and _since_start(state, "a", "* * * * *") is None and _since_start(None, "a", "x") == "x"


def test_a_file_in_two_versions_is_told(monkeypatch):
    from rclone_bisync_manager import runs, sync
    told = []
    monkeypatch.setattr(sync, "notify_user", lambda *a: told.append(a))
    rec = SimpleNamespace(key="a", catch_up=lambda: None, words=SimpleNamespace(changes=[["conflict", "local", "f.conflict2"], ["conflict", "remote", "f.conflict1"]]))
    monkeypatch.setattr(runs, "CURRENT", rec)
    sync.report_two_versions("a")
    assert told[0][0] == "a: 1 file in two versions" and "f.conflict1 and f.conflict2" in told[0][1]
    rec.words.changes = [["new", "local", "g"]]
    sync.report_two_versions("a")
    assert len(told) == 1


def test_come_back_is_said_only_where_something_does():
    from rclone_bisync_manager.tray_text import _comes_back
    plan = {"to_local": [], "to_local_count": 0, "to_remote": ["new"], "to_remote_count": 1}
    assert not _comes_back({"here": ["a"], "here_count": 1, "there": ["a"], "there_count": 1}, plan)
    assert _comes_back({"there": ["new"], "there_count": 1}, plan) and _comes_back({"here": ["a"], "here_count": 9000}, plan)


def test_the_icon_is_amber_while_a_file_lies_there_in_two_versions():
    good = {sp.SYNC_STATUS: "COMPLETED", sp.RESYNC_STATUS: "COMPLETED", sp.LAST_GOOD: "2026-12-28T16:42:00"}
    twice = {**good, sp.KEPT_TWICE: [["x.conflict1", "x.conflict2"]]}
    now = datetime(2026, 12, 28, 17, 0)
    state = lambda **jobs: sp.status_to_display_state({sp.RUNNING: True, sp.SYNC_JOBS: jobs})
    assert state(a=good, b=twice) == sp.DaemonState.WAITING and state(a=good, b=good) == sp.DaemonState.RUNNING
    assert state(a={**good, sp.SYNC_STATUS: "FAILED"}, b=twice) == sp.DaemonState.SYNC_ISSUES
    status = {sp.RUNNING: True, sp.SYNC_JOBS: {"a": good, "b": twice}}
    views = [t.job_view(k, j, status, now) for k, j in status[sp.SYNC_JOBS].items()]
    head = t.overall(status, views, now=now)
    assert head == "All synced at 16:42, 1 file in two versions"
    assert any("Sync b now" in e[0] and "1 file in two versions" in e[0] for e in t.menu(head, views) if e)


@pytest.mark.parametrize("where", ["rclone_options", "bisync_options"])
def test_resync_mode_outside_the_resync_makes_no_run_a_resync(tmp_path, where):
    """rclone resyncs whenever it is given a --resync-mode: each run then threw away what had changed on this computer."""
    from rclone_bisync_manager.config import options_for
    path = tmp_path / "config.yaml"
    path.write_text(f"local_base_path: {tmp_path}\n{where}:\n  resync-mode: path1\n"
                    f"sync_jobs:\n  a:\n    local: a\n    rclone_remote: r\n    remote: a\n    {where}:\n      resync_mode: path1\n")
    c = config(path)
    general = c._config
    assert "resync_mode" not in options_for("bisync", general, general.sync_jobs["a"])
    assert options_for("resync", general, general.sync_jobs["a"]).get("resync_mode") == ("path1" if where == "rclone_options" else None)
    said = [w for w in c.warnings if "resync_mode" in w]
    assert len(said) == 2 and ("does nothing" in said[0] if where == "bisync_options" else "for resyncs only" in said[0])


def test_the_first_config_of_the_window_is_as_safe_as_the_example(tmp_path):
    path = tmp_path / "config.yaml"
    starter.create(str(path))
    example = tmp_path / "example.yaml"
    with open(os.path.join(os.path.dirname(__file__), "..", "examples", "config.yaml.example"), encoding="utf-8") as f:
        example.write_text(f.read().replace("/path/to/your/local/base/directory", str(tmp_path)))
    mine, its = config(path)._config, config(example)._config
    for name in ("rclone_options", "bisync_options", "resync_options", "run_missed_jobs", "redirect_rclone_log_output"):
        assert getattr(mine, name) == getattr(its, name), name
    assert mine.rclone_options["max_delete"] == 5


DANGEROUS = {"delete_excluded": None, "force": None, "check_sync": "only", "compare_dest": "r:other"}


@pytest.mark.parametrize("name", DANGEROUS)
@pytest.mark.parametrize("group", ["rclone_options", "bisync_options", "resync_options"])
def test_options_that_undo_a_guard_reach_no_run_and_that_is_said(tmp_path, name, group):
    """delete_excluded empties both sides past max_delete, force switches max_delete off, check_sync: only syncs nothing and is called a good run,
    compare_dest deletes a new file that lies in the other folder too."""
    from rclone_bisync_manager.sync import get_rclone_args
    from rclone_bisync_manager.sync_context import build_sync_context
    value = "null" if DANGEROUS[name] is None else DANGEROUS[name]
    path = tmp_path / "config.yaml"
    path.write_text(f"local_base_path: {tmp_path}\nsync_jobs:\n  a:\n    local: a\n    rclone_remote: r\n    remote: a\n    {group}:\n      {name}: {value}\n")
    c = config(path)
    context = build_sync_context("a", c)
    for operation in ("bisync", "resync"):
        args = get_rclone_args(operation, context)
        assert "--" + name.replace("_", "-") not in args and "only" not in args
    said = [w for w in c.warnings if f"`{name}`" in w or f"`{name}: only`" in w]
    assert len(said) == 1 and "job a" in said[0]
    path.write_text(path.read_text().replace(f"{name}: {value}", f"{name}: false"))
    assert not config(path).warnings


def test_check_sync_false_is_still_the_users_choice(tmp_path):
    from rclone_bisync_manager.config import options_for
    path = tmp_path / "config.yaml"
    path.write_text(f"local_base_path: {tmp_path}\nrclone_options: {{check_sync: 'false'}}\nsync_jobs:\n  a: {{local: a, rclone_remote: r, remote: a}}\n")
    c = config(path)
    assert options_for("bisync", c._config, c._config.sync_jobs["a"])["check_sync"] == "false" and not c.warnings


def test_variables_of_rclone_that_undo_a_guard_are_named(tmp_path, monkeypatch):
    path = tmp_path / "config.yaml"
    starter.create(str(path))
    assert not config(path).warnings
    for name, value in (("RCLONE_FORCE", "true"), ("RCLONE_DELETE_EXCLUDED", "1"), ("RCLONE_COMPARE_DEST", "r:other"), ("RCLONE_CHECK_SYNC", "only"), ("RCLONE_RESYNC_MODE", "path1"), ("RCLONE_DRY_RUN", "true")):
        monkeypatch.setenv(name, value)
        said = config(path).warnings
        assert len(said) == 1 and name in said[0], name
        monkeypatch.delenv(name)
    monkeypatch.setenv("RCLONE_FORCE", "false")
    monkeypatch.setenv("RCLONE_CHECK_SYNC", "false")
    assert not config(path).warnings


def test_a_dry_run_of_the_environment_is_one_for_the_manager_too(tmp_path, monkeypatch):
    """rclone took it and changed nothing, and the run was called a good sync."""
    from rclone_bisync_manager.sync_context import build_sync_context
    path = tmp_path / "config.yaml"
    path.write_text(f"local_base_path: {tmp_path}\nsync_jobs:\n  a: {{local: a, rclone_remote: r, remote: a}}\n")
    assert build_sync_context("a", config(path)).dry_run is False
    monkeypatch.setenv("RCLONE_DRY_RUN", "false")
    assert build_sync_context("a", config(path)).dry_run is False
    monkeypatch.setenv("RCLONE_DRY_RUN", "true")
    assert build_sync_context("a", config(path)).dry_run is True


@pytest.mark.parametrize("name", ["resync-mode=path1", "resync=true", "force ", "-force"])
def test_a_key_that_is_no_option_name_is_refused(tmp_path, name):
    path = tmp_path / "config.yaml"
    path.write_text(f"local_base_path: {tmp_path}\nrclone_options:\n  '{name}': null\nsync_jobs: {{}}\n")
    with pytest.raises(ValueError, match="no name of an option"):
        config(path)
