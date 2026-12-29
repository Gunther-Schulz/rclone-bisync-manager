"""A resync must neither run without rclone asking for one nor overwrite unsynced local work.

The defect these pin: rclone aborted a bisync with exit 7 on a transient HiDrive listing error and
said "Error is retryable without --resync due to --resilient mode". The manager resynced anyway,
and the plain `--resync` (= --resync-mode path1, the remote) replaced local edits that had not
been uploaded yet with the remote's older versions -- silently.
"""

import os
from types import SimpleNamespace

import pytest

from rclone_bisync_manager import sync
from rclone_bisync_manager.sync import (
    RESYNC_BACKUP_DIRNAME,
    resync_verdict,
    resync_safety_args,
    perform_sync_operations,
)

RETRYABLE_OUTPUT = (
    "ERROR : There were errors while building listings. Aborting as it is too dangerous to continue.\n"
    "ERROR : Bisync aborted. Error is retryable without --resync due to --resilient mode.\n"
)
REQUIRED_OUTPUT = "ERROR : Bisync aborted. Must run --resync to recover.\n"


# --- rclone's verdict, read from its own output ------------------------------------------

def test_verdict_retryable():
    assert resync_verdict(RETRYABLE_OUTPUT) == "retryable"


def test_verdict_required():
    assert resync_verdict(REQUIRED_OUTPUT) == "required"


def test_verdict_unknown_when_rclone_said_neither():
    assert resync_verdict("ERROR : something else entirely\n") == "unknown"
    assert resync_verdict("") == "unknown"


# --- the decision after an exit-7 abort -----------------------------------------------------

class FakeSyncState:
    def __init__(self):
        self.sync_status = {"j1": "COMPLETED"}
        self.resync_status = {"j1": "COMPLETED"}
        self.last_sync_times = {}
        self.had_files = {"j1": True}
        self.filter_fingerprints = {"j1": "old"}
        self.resync_reasons, self.resync_choices, self.unfinished, self.folders, self.filters_before = {}, {}, {}, {}, {}
        self.good_starts, self.last_good_times = {}, {}
        self.chosen = lambda *a: None

    def update_job_state(self, key, sync_status=None, resync_status=None, last_sync=None):
        if sync_status is not None:
            self.sync_status[key] = sync_status
        if resync_status is not None:
            self.resync_status[key] = resync_status


class FakeStore:
    remotes = {}
    def __init__(self):
        self.sync_state = FakeSyncState()
        self.sync_errors = {}

    def save(self):
        pass

    def update_sync_error(self, local_path, sync_type, code, message):
        self.sync_errors[local_path] = {"sync_type": sync_type, "error_code": code, "message": message}

    def remove_sync_error(self, local_path):
        self.sync_errors.pop(local_path, None)


def make_context(tmp_path, store):
    (tmp_path / "job1").mkdir(exist_ok=True)
    job = SimpleNamespace(local="job1", rclone_remote="r", remote="job1",
                          rclone_options={}, bisync_options={}, resync_options={})
    return SimpleNamespace(
        job_key="j1", job=job, local_base_path=str(tmp_path), dry_run=False,
        force_bisync=False, force_resync=False, state_store=store,
        rclone_options={}, bisync_options={}, resync_options={}, exclusion_rules_file=None,
        log_state=SimpleNamespace(last_log_position=0, hash_warnings={}),
    )


@pytest.fixture
def run_after_exit_7(tmp_path, monkeypatch):
    """Run one sync whose bisync aborts with exit 7 and the given rclone output."""
    def run(output):
        store = FakeStore()
        calls = {"resync": 0, "notify": []}
        monkeypatch.setattr(sync, "bisync", lambda *a, **k: ("FAILED", 7, output))
        monkeypatch.setattr(sync, "resync", lambda *a, **k: calls.__setitem__("resync", calls["resync"] + 1))
        monkeypatch.setattr(sync, "notify_user", lambda title, body, job=None: calls["notify"].append(title))
        perform_sync_operations("j1", context=make_context(tmp_path, store))
        return store, calls
    return run


def test_retryable_abort_does_not_schedule_a_resync(run_after_exit_7):
    store, calls = run_after_exit_7(RETRYABLE_OUTPUT)
    assert store.sync_state.resync_status["j1"] == "COMPLETED"
    assert calls["resync"] == 0


def test_required_abort_schedules_a_resync(run_after_exit_7):
    store, _ = run_after_exit_7(REQUIRED_OUTPUT)
    assert store.sync_state.resync_status["j1"] == "FAILED"


def test_abort_without_verdict_does_not_resync_and_tells_the_user(run_after_exit_7):
    """Neither marker: we cannot know the listings are unusable, so no automatic resync --
    but the user must hear about it, not find it in a log."""
    store, calls = run_after_exit_7("ERROR : unexpected\n")
    assert store.sync_state.resync_status["j1"] == "COMPLETED"
    assert calls["resync"] == 0
    assert calls["notify"], "an exit 7 without rclone's verdict must notify the user"


# --- a resync that does run keeps the newer file and backs up the loser ---------------------

def test_resync_defaults_to_newer_wins(tmp_path):
    ctx = make_context(tmp_path, FakeStore())
    args = resync_safety_args("j1", os.path.join(str(tmp_path), "job1"), ctx)
    assert args[args.index("--resync-mode") + 1] == "newer"


def test_resync_backs_up_replaced_local_files_outside_the_job(tmp_path):
    local = os.path.join(str(tmp_path), "job1")
    ctx = make_context(tmp_path, FakeStore())
    args = resync_safety_args("j1", local, ctx)
    backup = args[args.index("--backup-dir2") + 1]
    assert backup == os.path.join(str(tmp_path), RESYNC_BACKUP_DIRNAME, "j1", sync.LOCAL_PENDING)
    # rclone refuses an overlapping backup dir, and one inside the job would sync up as data.
    assert os.path.commonpath([backup, local]) != local


def test_configured_resync_mode_and_backup_dir_are_respected(tmp_path):
    ctx = make_context(tmp_path, FakeStore())
    ctx.job.resync_options = {"resync_mode": "path1", "backup_dir2": "/elsewhere"}
    args = resync_safety_args("j1", os.path.join(str(tmp_path), "job1"), ctx)
    assert "--resync-mode" not in args
    assert "--backup-dir2" not in args


def test_backup_lies_outside_a_job_at_the_base_path(tmp_path, monkeypatch):
    """A job whose local path IS the base would contain the usual backup dir, and rclone refuses that."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path.parent / "state"))
    ctx = make_context(tmp_path, FakeStore())
    args = resync_safety_args("j1", str(tmp_path), ctx)
    assert args[args.index("--backup-dir2") + 1] == str(tmp_path.parent / "state/rclone-bisync-manager/backups/j1/local-pending")


def test_no_resync_without_any_place_for_a_backup(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    notes = []
    monkeypatch.setattr(sync, "notify_user", lambda title, body, job=None: notes.append(body))
    monkeypatch.setattr(sync, "run_rclone_command", lambda *a: pytest.fail("rclone was started"))
    with pytest.raises(sync.SyncError):
        sync.resync("j1", "r:job1", str(tmp_path), make_context(tmp_path, FakeStore()))
    assert "backup_dir1" in notes[0]


# --- review round on 8b02c0c ------------------------------------------------------------------

MISSING_LISTINGS_RESILIENT = (
    "ERROR : Bisync critical error: cannot find prior Path1 or Path2 listings, likely due to "
    "critical error on prior run\n"
    "ERROR : Bisync aborted. Error is retryable without --resync due to --resilient mode.\n"
)


def test_missing_listings_need_a_resync_even_under_resilient():
    """rclone 1.75.1 calls missing listings 'retryable' under --resilient, but a bisync cannot
    create listings: the retry can never succeed, and the job would loop forever."""
    assert resync_verdict(MISSING_LISTINGS_RESILIENT) == "required"


@pytest.mark.parametrize("why", ["filters file has changed (must run --resync): /f",
                                 "empty prior Path1 listing: /c/a.path1.lst"])
def test_other_aborts_no_retry_can_heal(why):
    said = f"ERROR : Bisync critical error: {why}\n" + MISSING_LISTINGS_RESILIENT.splitlines()[-1]
    assert resync_verdict(said) == "required"


def test_missing_listings_schedule_a_resync(run_after_exit_7):
    store, _ = run_after_exit_7(MISSING_LISTINGS_RESILIENT)
    assert store.sync_state.resync_status["j1"] == "FAILED"


def test_repeated_retryable_aborts_reach_the_user(tmp_path, monkeypatch):
    """A retryable abort heals itself and stays quiet; one that keeps recurring does not heal,
    and must not stay quiet."""
    sync.RETRYABLE_STREAK.clear()
    notes = []
    monkeypatch.setattr(sync, "bisync", lambda *a, **k: ("FAILED", 7, RETRYABLE_OUTPUT))
    monkeypatch.setattr(sync, "notify_user", lambda title, body, job=None: notes.append(title))
    store = FakeStore()
    for _ in range(sync.RETRYABLE_NOTIFY_AFTER - 1):
        perform_sync_operations("j1", context=make_context(tmp_path, store))
    assert notes == []
    perform_sync_operations("j1", context=make_context(tmp_path, store))
    assert len(notes) == 1


def test_a_successful_bisync_resets_the_retryable_streak(tmp_path, monkeypatch):
    sync.RETRYABLE_STREAK.clear()
    sync.RETRYABLE_STREAK["j1"] = sync.RETRYABLE_NOTIFY_AFTER - 1
    monkeypatch.setattr(sync, "bisync", lambda *a, **k: ("COMPLETED", 0, ""))
    perform_sync_operations("j1", context=make_context(tmp_path, FakeStore()))
    assert sync.RETRYABLE_STREAK.get("j1", 0) == 0


def test_no_backup_dir_inside_another_jobs_tree(tmp_path, monkeypatch):
    """A job at the base path (`local: "."`) would sync every other job's backups up as data."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path.parent / "state"))
    ctx = make_context(tmp_path, FakeStore())
    args = resync_safety_args("j1", os.path.join(str(tmp_path), "job1"), ctx,
                              job_paths=[os.path.join(str(tmp_path), "job1"), str(tmp_path)])
    assert args[args.index("--backup-dir2") + 1].startswith(str(tmp_path.parent / "state") + "/")


def test_configured_backup_dir_is_reported_not_denied(tmp_path, monkeypatch):
    notes = []
    monkeypatch.setattr(sync, "notify_user", lambda title, body, job=None: notes.append(body))
    monkeypatch.setattr(sync, "run_rclone_command", lambda args, ctx: SimpleNamespace(returncode=0, stderr="", stdout=""))
    ctx = make_context(tmp_path, FakeStore())
    ctx.job.resync_options = {"backup_dir2": "/elsewhere"}
    for attr in ("exclusion_rules_file", "rclone_log_file_path"):
        setattr(ctx, attr, None)
    ctx.redirect_rclone_log_output = False
    sync.resync("j1", "r:job1", os.path.join(str(tmp_path), "job1"), ctx)
    assert notes and "/elsewhere" in notes[0]
    assert "not backed up" not in notes[0]


def test_failed_notification_is_logged(monkeypatch):
    errors = []
    monkeypatch.setattr(sync, "log_error", lambda msg: errors.append(msg))
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/notify-send")
    monkeypatch.setattr("subprocess.run", lambda *a, **k: SimpleNamespace(returncode=1))
    sync.notify_user("t", "b")
    assert any("exit 1" in e for e in errors)


# --- a side that is suddenly empty -------------------------------------------------------------

@pytest.fixture
def owed_resync(tmp_path, monkeypatch):
    """One run of a job that owes a resync, with the given files on each side. Returns (rclone resyncs
    started, notices, store)."""
    def run(remote, local, force=False, **state):
        sync.TOLD.clear()
        store, started, notes = FakeStore(), [], []
        store.sync_state.resync_status["j1"] = "FAILED"
        for name, value in state.items():
            setattr(store.sync_state, name, value)
        ctx = make_context(tmp_path, store)
        ctx.force_resync, ctx.exclusion_rules_file = force, None
        ctx.rclone_log_file_path, ctx.redirect_rclone_log_output = str(tmp_path / "log"), False
        monkeypatch.setattr(sync, "list_files", lambda path, *a: remote if path.startswith("r:") else local)
        monkeypatch.setattr(sync, "copy_down", lambda *a: None)
        monkeypatch.setattr(sync, "run_rclone_command", lambda args, c: started.append(args) or SimpleNamespace(
            returncode=0, stdout="", stderr=""))
        monkeypatch.setattr(sync, "notify_user", lambda title, body, job=None: notes.append(body))
        try:
            perform_sync_operations("j1", context=ctx)
        except sync.SyncError:
            pass
        return [a for a in started if "--resync" in a], notes, store
    return run


@pytest.mark.parametrize("remote,local", [(["a"], []), ([], ["a"])])
def test_no_automatic_resync_onto_a_side_that_is_suddenly_empty(owed_resync, remote, local):
    started, notes, store = owed_resync(remote, local)
    assert not started and "not mounted" in notes[0]
    assert store.sync_state.resync_status["j1"] == "FAILED"     # still owed


def test_with_the_caches_gone_the_history_is_a_reason_to_ask_only(owed_resync, tmp_path):
    from datetime import datetime
    from rclone_bisync_manager import runs
    new = lambda: dict(sync_status={}, had_files={})      # noqa: E731 - each run writes into it
    was = dict(job="j1", kind="sync", count=3, result="ok", dry=False, changes=[], started=datetime.now().isoformat(), ended=datetime.now().isoformat())
    assert owed_resync(["a"], [], **new())[0]
    about = runs.read(runs.files(runs.folder("j1"))[-1])
    was.update(local=about["local"], remote=about["remote"])
    for other in ({"dry": True}, {"result": "failed"}, {"remote": "r:else"}, {"local": "/else"}, {"count": 0}, {}):
        for f in runs.files(runs.folder("j1")):
            os.unlink(f)
        runs.keep({**was, "named": True, **other})        # with count 0 it is a quiet entry
        started, notes, store = owed_resync(["a"], [], **new())
        assert bool(started) == bool(other) and (other or "not mounted" in notes[0]), other
    assert owed_resync(["a"], ["a"], **new())[0] and owed_resync(["a"], [], force=True, **new())[0]


def test_an_empty_side_is_filled_when_asked_for_or_new_or_always_empty(owed_resync):
    assert owed_resync(["a"], [], force=True)[0]
    assert owed_resync(["a"], [], sync_status={}, had_files={})[0]
    assert owed_resync(["a"], [], had_files={"j1": False})[0]


def test_a_missing_local_folder_is_not_made_anew(tmp_path, monkeypatch):
    sync.TOLD.clear()
    notes = []
    monkeypatch.setattr(sync, "notify_user", lambda title, body, job=None: notes.append(body))
    ctx = make_context(tmp_path, FakeStore())
    (tmp_path / "job1").rmdir()
    for _ in range(2):
        with pytest.raises(sync.SyncError):
            perform_sync_operations("j1", context=ctx)
    assert not (tmp_path / "job1").exists()
    assert len(notes) == 1      # said once, not at every run


# --- why a job stands still --------------------------------------------------------------------

@pytest.mark.parametrize("said,word", [
    ('ERROR : Safety abort: too many deletes (>50%, 7 of 10) on Path2 "/l/". Run with --force', "7 of 10"),
    ('ERROR : prior lock file found: /c/a.lck\nTip: rclone deletefile "/c/a.lck"', "clears the lock"),
    ("ERROR : something new", "something new"),
])
def test_a_failed_bisync_is_explained_once(tmp_path, monkeypatch, said, word):
    sync.TOLD.clear()
    notes = []
    monkeypatch.setattr(sync, "notify_user", lambda title, body, job=None: notes.append(body))
    monkeypatch.setattr(sync, "bisync", lambda *a, **k: ("FAILED", 1, said))
    store = FakeStore()
    for _ in range(3):
        perform_sync_operations("j1", context=make_context(tmp_path, store))
    assert len(notes) == 1 and word in notes[0]
    assert store.sync_state.resync_status["j1"] == "COMPLETED"


@pytest.mark.parametrize("owed_before", ["COMPLETED", "FAILED"])
def test_filters_changed_during_a_run_leave_the_resync_owed(tmp_path, monkeypatch, owed_before):
    store = FakeStore()
    store.sync_state.resync_status["j1"] = owed_before

    def bisync(*a, **k):
        store.sync_state.resync_status["j1"] = "NONE"          # what a reload does
        store.sync_state.filter_fingerprints["j1"] = "new"
        return "COMPLETED", 0, ""

    monkeypatch.setattr(sync, "bisync", bisync)
    monkeypatch.setattr(sync, "resync", lambda *a, **k: ("COMPLETED", 0))
    context = make_context(tmp_path, store)
    folder = tmp_path / context.job.local
    folder.mkdir(exist_ok=True)
    (folder / "a").touch()
    perform_sync_operations("j1", context=context)
    assert store.sync_state.resync_status["j1"] == "NONE"
    monkeypatch.setattr(sync, "bisync", lambda *a, **k: ("COMPLETED", 0, ""))
    perform_sync_operations("j1", context=make_context(tmp_path, store))
    assert store.sync_state.resync_status["j1"] == "COMPLETED"


# --- failures outside rclone --------------------------------------------------------------------

def test_a_run_that_never_reaches_rclone_is_told_and_recorded(tmp_path, monkeypatch):
    sync.TOLD.clear()
    notes, store = [], FakeStore()
    monkeypatch.setattr(sync, "notify_user", lambda title, body, job=None: notes.append(body))
    ctx = make_context(tmp_path, store)
    ctx.local_base_path = str(tmp_path / "not-mounted")
    for _ in range(2):
        with pytest.raises(sync.SyncError):
            perform_sync_operations("j1", context=ctx)
    assert len(notes) == 1 and "not mounted" in notes[0]
    assert store.sync_state.sync_status["j1"] == "FAILED" and store.sync_errors
    assert not (tmp_path / "not-mounted").exists()


def test_the_same_trouble_with_another_time_is_told_once(monkeypatch):
    sync.TOLD.clear()
    notes = []
    monkeypatch.setattr(sync, "notify_user", lambda title, body, job=None: notes.append(body))
    sync.tell_once("k", "t", "2026/12/27 10:00:00 dial tcp 1.2.3.4:4001: refused")
    sync.tell_once("k", "t", "2026/12/27 10:05:00 dial tcp 1.2.3.4:4977: refused")
    sync.tell_once("k", "t", "something else")
    assert len(notes) == 2


def test_no_further_rclone_call_while_the_daemon_shuts_down(tmp_path, monkeypatch):
    import rclone_bisync_manager.daemon_state as daemon_module
    monkeypatch.setattr(daemon_module, "daemon_state", SimpleNamespace(shutting_down=True))
    monkeypatch.setattr(sync, "execute_rclone_command", lambda **k: pytest.fail("rclone was started"))
    with pytest.raises(sync.SyncError):
        sync.run_rclone_command(["rclone"], make_context(tmp_path, FakeStore()))


def test_rclones_reason_is_not_written_over(tmp_path, monkeypatch):
    store, ctx = FakeStore(), None
    ctx = make_context(tmp_path, store)
    path = str(tmp_path / "job1")

    def fail(key, context):
        store.sync_errors[path] = {"error_code": 7}
        raise sync.SyncError("Resync failed")

    monkeypatch.setattr(sync, "_perform", fail)
    monkeypatch.setattr(sync, "notify_user", lambda *a: None)
    with pytest.raises(sync.SyncError):
        perform_sync_operations("j1", context=ctx)
    assert store.sync_errors[path] == {"error_code": 7}


def test_a_stop_of_the_daemon_is_no_failed_sync(tmp_path, monkeypatch):
    import rclone_bisync_manager.daemon_state as daemon_module
    monkeypatch.setattr(daemon_module, "daemon_state", SimpleNamespace(shutting_down=True))
    store = FakeStore()
    sync.record_failure("j1", make_context(tmp_path, store), "the daemon is shutting down")
    assert not store.sync_errors


def test_an_error_after_a_good_resync_is_recorded(tmp_path, monkeypatch):
    store = FakeStore()
    path = str(tmp_path / "job1")
    store.sync_errors[path] = {"message": "old"}

    def fail(key, context):
        store.sync_errors.pop(path)
        raise sync.SyncError("bisync could not start")

    monkeypatch.setattr(sync, "_perform", fail)
    monkeypatch.setattr(sync, "notify_user", lambda *a: None)
    with pytest.raises(sync.SyncError):
        perform_sync_operations("j1", context=make_context(tmp_path, store))
    assert store.sync_errors[path]["message"] == "bisync could not start"


def test_an_rclone_stopped_at_shutdown_is_no_failure(tmp_path, monkeypatch):
    import rclone_bisync_manager.daemon_state as daemon_module
    state = SimpleNamespace(shutting_down=False)
    monkeypatch.setattr(daemon_module, "daemon_state", state)

    def stopped(**kwargs):
        state.shutting_down = True
        return SimpleNamespace(returncode=143, stderr="", stdout="")

    ctx = make_context(tmp_path, FakeStore())
    ctx.max_cpu_usage_percent = 100
    monkeypatch.setattr(sync, "execute_rclone_command", stopped)
    monkeypatch.setattr(sync, "notify_user", lambda *a: pytest.fail("told"))
    with pytest.raises(sync.SyncError, match="shutting down"):
        sync.run_rclone_command(["rclone"], ctx)
    sync.tell_once("j1", "t", "b")


def test_a_second_job_on_a_synced_folder_is_new(tmp_path, monkeypatch):
    from rclone_bisync_manager import config
    ctx = make_context(tmp_path, FakeStore())
    other = SimpleNamespace(local="job1/")
    monkeypatch.setattr(config, "get_config", lambda: SimpleNamespace(_config=SimpleNamespace(sync_jobs={"j2": ctx.job, "o": other})))
    state = SimpleNamespace(sync_status={"o": "COMPLETED"})
    assert sync._shares_folder("j2", ctx, state)
    state.sync_status = {}
    assert not sync._shares_folder("j2", ctx, state)


def test_a_resync_that_was_cut_off_names_the_local_files_at_the_next_one(tmp_path, monkeypatch):
    ctx, notes = make_context(tmp_path, FakeStore()), []
    monkeypatch.setattr(sync, "notify_user", lambda title, body, job=None: notes.append(body))
    local = tmp_path / "job1"
    pending = tmp_path / RESYNC_BACKUP_DIRNAME / "j1" / sync.LOCAL_PENDING
    pending.mkdir(parents=True)
    for name, now in (("replaced", "new"), ("still-there", "old")):
        (pending / name).write_text("old")
        (local / name).write_text(now)
    sync.report_cut_off("j1", str(local), ctx, "T")
    assert "1 local file" in notes[0] and "replaced" in notes[0] and "still-there" not in notes[0]
    assert (pending.parent / "T-cut-off" / "replaced").read_text() == "old" and not pending.exists()
    sync.report_cut_off("j1", str(local), ctx, "U")
    assert len(notes) == 1


def test_jobs_rclone_cannot_tell_apart_are_found(tmp_path, monkeypatch):
    from rclone_bisync_manager import config

    def twin(local, remote, **options):
        ctx = make_context(tmp_path, FakeStore())
        ctx.job.local, ctx.job.remote = "Fotos {neu}", "Fotos {neu}"
        other = SimpleNamespace(local=local, rclone_remote="r", remote=remote, rclone_options=options,
                                bisync_options={}, resync_options={})
        monkeypatch.setattr(config, "_config_ref", [SimpleNamespace(
            _config=SimpleNamespace(sync_jobs={"j1": ctx.job, "two": other}))])
        return sync.twin_job("j1", ctx)

    assert twin("Fotos {alt}", "Fotos {alt}") == "two"
    assert twin("Fotos {alt}", "Fotos {alt}", workdir="/w") is None
    assert twin("Fotos {alt}", "Musik") is None
    assert twin("Fotos {neu}", "Fotos {neu}/") is None, "the same folders twice are one job under two names"
