"""Pause: nothing starts by itself, a request runs, and each job that was due meanwhile runs once, also after a restart."""

import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

import rclone_bisync_manager.daemon_functions as df
import rclone_bisync_manager.daemon_state as ds
from rclone_bisync_manager import pause as pauses
from rclone_bisync_manager.scheduler import SyncScheduler
from rclone_bisync_manager.status_server import generate_status_report
from rclone_bisync_manager.sync_state_store import SyncStateStore

AGO, SOON = timedelta(minutes=5), timedelta(hours=1)


class Daemon:
    def __init__(self, tmp_path, monkeypatch):
        self.store = SyncStateStore(str(tmp_path))
        self.store.load()
        monkeypatch.setattr("rclone_bisync_manager.scheduler.get_sync_state_store", lambda: self.store)
        self.jobs = {k: SimpleNamespace(local=k, active=True, schedule="0 0 1 1 *") for k in ("photos", "music")}
        config = SimpleNamespace(sync_jobs=self.jobs, local_base_path=str(tmp_path))
        monkeypatch.setattr(df, "_daemon_config", SimpleNamespace(_config=config))
        monkeypatch.setattr(df, "missing_drive", lambda path: None)
        self.monkeypatch = monkeypatch
        self.start()

    def start(self):
        """As daemon_main does it."""
        self.state = ds.DaemonRuntimeState()
        self.state.in_limbo = False
        self.state.pause = pauses.load()
        self.monkeypatch.setattr(ds, "daemon_state", self.state)
        self.scheduler = SyncScheduler()
        self.monkeypatch.setattr(df, "_daemon_scheduler", self.scheduler)
        df._keep_what_the_pause_holds(self.state)
        self.scheduler.schedule_tasks(self.jobs, False)

    def due(self, key, ago=timedelta(0)):
        self.scheduler.schedule_task(key, datetime.now() - ago)

    def waiting(self):
        df.check_scheduled_tasks()
        return [i[0] for i in self.state.sync_queue.queue]


@pytest.fixture
def daemon(tmp_path, monkeypatch):
    return Daemon(tmp_path, monkeypatch)


def test_nothing_starts_by_itself_but_a_request_does(daemon):
    assert df.pause()[0]
    daemon.due("photos")
    assert daemon.waiting() == []
    assert df.request_sync("music")[0] and daemon.waiting() == ["music"]
    ok, said = df.resume()
    assert ok and "1 job that was due" in said
    assert daemon.waiting() == ["music", "photos"] and daemon.waiting() == ["music", "photos"]
    assert not daemon.scheduler.due()


def test_what_the_schedule_queued_goes_back_and_what_was_asked_for_stays(daemon):
    daemon.state.currently_syncing = "other"
    daemon.due("photos")
    daemon.due("music")
    assert sorted(daemon.waiting()) == ["music", "photos"]
    df.request_sync("music")
    said = df.pause()[1]
    assert daemon.waiting() == ["music"] and daemon.state.queued_paths == {"music"} and "other still finishes" in said
    df.resume()
    assert daemon.waiting() == ["music", "photos"]


def test_a_restart_during_the_pause_forgets_nothing(daemon):
    df.pause()
    daemon.state.pause["since"] = datetime.now() - 2 * AGO
    pauses.save(daemon.state.pause)
    daemon.due("photos", AGO)
    daemon.start()
    assert daemon.state.pause and daemon.waiting() == []
    daemon.start()
    df.resume()
    assert daemon.waiting() == ["photos"] and pauses.load() is None
    daemon.start()
    assert daemon.waiting() == []


def test_a_pause_that_ended_while_the_daemon_was_away(daemon):
    now = datetime.now()
    pauses.save({"since": now - 3 * AGO, "until": now - AGO})
    daemon.due("photos", 2 * AGO)       # in the pause
    daemon.due("music", AGO / 2)        # after it: that is what run_missed_jobs is for
    daemon.start()
    assert pauses.is_over(daemon.state.pause)
    df.resume()
    assert daemon.waiting() == ["photos"]


def test_a_reload_during_the_pause(daemon):
    df.pause()
    daemon.due("photos")
    daemon.jobs["new"] = SimpleNamespace(local="new", active=True, schedule="0 0 1 1 *")
    daemon.scheduler.clear_tasks()
    df._keep_what_the_pause_holds(daemon.state)
    daemon.scheduler.schedule_tasks(daemon.jobs, False)
    df.resume()
    assert daemon.waiting() == ["photos"]


def test_longer_and_shorter_and_wrong(daemon):
    end = (datetime.now() + SOON).isoformat()
    df.pause()
    since = daemon.state.pause["since"]
    assert df.pause(end)[0] and daemon.state.pause == {"since": since, "until": datetime.fromisoformat(end)}
    assert not pauses.is_over(daemon.state.pause) and pauses.is_over(daemon.state.pause, datetime.now() + 2 * SOON)
    for bad in ("soon", (datetime.now() - SOON).isoformat()):
        assert not df.pause(bad)[0]
    assert pauses.load() == daemon.state.pause
    status = json.loads(generate_status_report(daemon.state, SimpleNamespace(_config=None)))
    assert status["paused"]["until"] == end


def test_a_damaged_file_is_no_pause(daemon):
    df.pause()
    with open(pauses._file(), "w") as f:
        f.write("{")
    assert pauses.load() is None


def test_more_jobs_than_the_queue_holds(daemon, monkeypatch):
    monkeypatch.setattr(df, "MAX_QUEUE_SIZE", 1)
    daemon.due("photos")
    daemon.due("music")
    assert len(daemon.waiting()) == 1
    daemon.state.sync_queue.get_nowait()
    daemon.state.queued_paths.clear()
    assert len(daemon.waiting()) == 1 and not daemon.scheduler.due()
