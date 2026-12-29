"""rclone's lock file: only one of an rclone that has ended for certain is cleared without asking."""
import json
import os
import subprocess
from datetime import datetime, timedelta, timezone

import pytest

from rclone_bisync_manager import locks, runs, tray_text
from rclone_bisync_manager import status_protocol as sp


@pytest.fixture
def lock(tmp_path, monkeypatch):
    monkeypatch.setattr(runs, "get_state_dir", lambda: str(tmp_path / "state"))
    read = locks._read          # a container may have no machine-id
    monkeypatch.setattr(locks, "_read", lambda p: "abc" if p == "/etc/machine-id" else read(p))
    path = str(tmp_path / "a..b.lck")

    def write(pid, expires=timedelta(days=70000), renewed=timedelta(0), session=path[:-4]):
        now = datetime.now(timezone.utc)
        text = json.dumps({"Session": session, "PID": str(pid), "TimeRenewed": (now + renewed).isoformat().replace("+00:00", "123Z"),
                           "TimeExpires": (now + expires).isoformat()})
        with open(path, "w") as f:
            f.write(text + "\n")
        return path
    return write


def ended():
    p = subprocess.Popen(["sleep", "0.05"])
    locks.note("j", p.pid, ["rclone", "bisync"])
    p.wait()
    return p.pid


def test_an_rclone_that_ended_for_certain(lock):
    path = lock(ended())
    assert locks.look(path).state == locks.DEAD
    assert locks.clear_if_ended("j", f'Tip\nrclone deletefile "{path}"') and not os.path.exists(path)
    assert not [n for n in os.listdir(os.path.dirname(path)) if "lck" in n]
    assert locks.look(path).state == locks.GONE and locks.clear_if_ended("j", f'rclone deletefile "{path}"')


def changed(**what):
    path = next(os.path.join(runs.folder("j"), n) for n in os.listdir(runs.folder("j")))
    with open(path) as f:
        noted = json.load(f)
    with open(path, "w") as f:
        json.dump({**noted, **what}, f)


@pytest.mark.parametrize("what, state", [
    ({"space": "pid:[1]"}, "unknown"),                              # of a container
    ({"boot": "x"}, "dead"),                                        # the computer was started anew
    ({"boot": "x", "machine": "other"}, "unknown"),                 # another computer, one cache folder
    ({"boot": "x", "machine": ""}, "unknown"),
    ({"in_place": True}, "unknown"),
    ({"at": 0}, "unknown"),                                         # far too early for this lock
    ({"since": "1"}, "dead")])
def test_what_is_certain(lock, what, state):
    path = lock(ended())
    changed(**what)
    assert locks.look(path).state == state
    assert locks.clear_if_ended("j", f'rclone deletefile "{path}"') is (state == "dead")
    assert os.path.exists(path) is (state != "dead")


def test_later_runs_do_not_push_the_note_out(lock, monkeypatch):
    path = lock(ended())
    ended()
    assert locks.look(path).state == locks.DEAD
    monkeypatch.setattr(locks, "NOTES", 2)
    ended(), ended()
    assert len(os.listdir(runs.folder("j"))) == 2 and locks.look(path).state == "unknown"


def test_what_cannot_be_told(lock, tmp_path):
    pid = ended()
    assert locks.look(lock(2 ** 30)).state == "unknown"             # not started by the manager
    assert locks.look(lock(pid, session="/x")).state == "unknown"
    assert locks.look(lock(pid, renewed=timedelta(hours=-1))).state == "unknown"        # of a process before it
    for text in ("", str(pid), "{", "[]"):
        path = lock(pid)
        with open(path, "w") as f:
            f.write(text)
        assert locks.look(path).state == "unknown" and not locks.clear_if_ended("j", f'rclone deletefile "{path}"')
    found = locks.look(lock(2 ** 30, expires=timedelta(minutes=2)))
    assert found.state == "unknown" and found.until
    assert locks.look(lock(2 ** 30, expires=timedelta(minutes=-2))).state == "expired"


def test_a_process_that_lives(lock, monkeypatch):
    p = subprocess.Popen(["sleep", "30"])
    try:
        locks.note("j", p.pid, ["rclone", "bisync"])
        path = lock(p.pid)
        assert locks.look(path).state == "unknown" and not locks.clear_if_ended("j", f'rclone deletefile "{path}"')
        monkeypatch.setattr(locks, "_is_bisync", lambda pid: pid == p.pid)
        assert locks.look(path).state == "running" and not locks.clear_if_ended("j", f'rclone deletefile "{path}"')
    finally:
        p.kill()
        p.wait()


def test_another_lock_is_not_cleared(lock):
    path = lock(ended())
    seen = locks.look(path).id
    lock(4711)
    assert not locks.clear(path, seen) and locks.look(path).pid == 4711 and not os.path.exists(path + ".cleared")


def test_the_lock_is_found_in_words_of_every_version():
    for text in ('x rclone deletefile "/c/a b.lck"', "words. The lock file is /c/a b.lck.", "delete the lock file /c/a b.lck. With `max_lock`"):
        assert locks.named_in(text) == "/c/a b.lck"
    assert locks.named_in("nothing") is None is locks.named_in(None)


def card(state, **more):
    status = {sp.RUNNING: True, sp.SYNC_JOBS: {"j": {sp.SYNC_STATUS: "FAILED", sp.RESYNC_STATUS: "COMPLETED", sp.LOCAL: "/b/j", sp.REMOTE: "r:j",
              sp.JOB_ERROR: {"kind": "lock", "message": "x", "lock": {"state": state, "pid": 5, "id": "i", "until": None}}}}, **more}
    return status, tray_text.jobs_of(status)[0]


def test_the_window_says_what_is_true_now():
    status, job = card("running")
    assert job.state == "queue" and "still working" in job.title and not job.actions
    assert sp.status_to_display_state(status) == sp.DaemonState.WAITING
    assert tray_text.unlock_question("j", status).yes == ""
    assert "by itself in a moment" in card("gone")[1].text and "when you resume" in card("dead", paused={"until": None})[1].text
    status, job = card("unknown")
    assert job.actions[0][0] == "unlock" and sp.status_to_display_state(status) == sp.DaemonState.SYNC_ISSUES
    q = tray_text.unlock_question("j", status)
    assert q.request == {"unlock": "i"} and "/b/j" in q.text and "r:j" in q.text and "no good run yet" not in job.when


@pytest.mark.parametrize("text", ["2026-12-29T07:55:40.5Z", "2026-12-29T07:55:40.500000001Z", "2026-12-29T08:55:40.5+01:00"])
def test_the_times_rclone_writes(text):
    assert locks._time(text) == datetime(2026, 12, 29, 7, 55, 40, 500000, timezone.utc).timestamp()
