"""A run in which nothing moves: seen without anybody looking, told once where the other side does not answer, taken back."""
import os
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from rclone_bisync_manager import reasons, runs, standstill, tray_link, tray_text
from rclone_bisync_manager import status_protocol as sp
from conftest import REAL
from test_runs import context

STATS = """Transferred:   	    {} / 9.5 GiB, 8%, {}, ETA 1h2m
Checks:                28 / 28, 100%, Listed 41
Transferred:            1 / 2, 50%
Elapsed time:       {}m1.0s
Transferring:
 *                                           big:  8% / 9.5 GiB, 0 B/s, -

"""


@pytest.fixture
def clock(monkeypatch):
    now = SimpleNamespace(at=1000.0)
    monkeypatch.setattr(runs.time, "monotonic", lambda: now.at)
    return now


@pytest.fixture
def run(tmp_path, monkeypatch, clock):
    monkeypatch.setattr(runs, "get_state_dir", lambda: str(tmp_path / "state"))
    r = runs.Recorder("j", context(tmp_path))
    r.minute = 0

    def minutes(n, sent="800 MiB", speed="0 B/s", quiet=False):
        for _ in range(n):
            clock.at += 60
            r.minute += 1
            if not quiet:
                for line in STATS.format(sent, speed, r.minute).splitlines(True):
                    r.hear(line)
            r.progress()
        return r.progress()
    r.minutes = minutes
    yield r
    r.end("ok")


def test_bytes_that_move_are_movement(run):
    for i in range(9):      # one large file on a slow line
        assert run.minutes(1, f"{800 + i}.1 MiB")["still"] == 0
    assert run.minutes(9, "1.234 TiB", "900.1 KiB/s")["still"] == 0        # too large a number to show it, but it has a speed
    p = run.minutes(7, "1.234 TiB")
    assert p["still"] == 7 * 60 and not p["silent"]


def test_a_speed_that_only_fades_away_is_no_movement(run):
    run.minutes(1, "900 MiB", "2.1 MiB/s")
    assert run.minutes(1, "900 MiB", "90.2 KiB/s")["still"] == 60 and run.minutes(1, "900 MiB", "3.2 KiB/s")["still"] == 120


def test_the_time_of_the_last_movement_is_kept(run):
    run.minutes(1, "900 MiB")
    before = run.progress()["since"]
    assert run.minutes(6)["since"] == run.minutes(1)["since"] >= before and datetime.fromisoformat(before)


def test_an_rclone_that_reports_nothing_is_not_called_still(run):
    assert run.minutes(9, quiet=True)["silent"]


class Said:
    def __init__(self):
        self.told, self.back = [], 0

    def tell(self, *a):
        self.told.append(a)
        return self

    def take_back(self):
        self.back += 1


@pytest.fixture
def watch(run, monkeypatch):
    said, w = Said(), standstill.Watch(run, "nas:m")
    monkeypatch.setattr(standstill, "tell", said.tell)
    w.up, w.asked, w.known = True, 0, [(2, "10.0.0.1", 443)]

    def answers(*_):
        w.asked += 1
        return w.up
    monkeypatch.setattr(standstill, "answers", answers)
    w.said = said

    def minutes(n, *a, **k):
        for _ in range(n):
            run.minutes(1, *a, **k)
            w.look()
    w.minutes = minutes
    return w


def test_no_answer_is_told_once_and_taken_back(run, watch):
    watch.minutes(2, "900 MiB")
    assert watch.asked == 0
    watch.up = False
    watch.minutes(30)
    assert len(watch.said.told) == 1 and run.progress()["answers"] is False
    assert watch.said.told[0][2] == run.progress()["since"]
    watch.minutes(1, "901 MiB")         # rclone's own next try sends something into the void
    assert len(watch.said.told) == 1 and not watch.said.back and run.progress()["answers"] is False
    since = run.progress()["since"]
    watch.up = True
    watch.minutes(2)
    assert watch.said.back == 1 and run.progress()["answers"] is not False and datetime.fromisoformat(since)
    watch.up = False
    watch.minutes(20)
    assert len(watch.said.told) == 2
    watch.end()
    assert watch.said.back == 2


def test_tries_of_rclone_itself_do_not_hide_it(run, watch):
    """rclone gives a dead connection up after five minutes and begins again, which sends some bytes into the void (SFTP, S3)."""
    watch.up, sent = False, 800
    for _ in range(3):
        sent += 5
        watch.minutes(1, f"{sent} MiB", "90.1 KiB/s")
        watch.minutes(4, f"{sent} MiB")
    assert len(watch.said.told) == 1


def test_one_lost_question_is_not_told(run, watch):
    watch.up = False
    while not watch.asked:
        watch.minutes(1)
    watch.up = True
    watch.minutes(20)
    assert not watch.said.told


def test_no_wolf_while_the_other_side_answers(run, watch):
    watch.minutes(120)          # a server that copies for hours by itself, a huge file being read
    assert not watch.said.told and watch.asked < 30


def test_a_silent_rclone_is_watched_too(run, watch):
    watch.up = False
    watch.minutes(10, quiet=True)
    assert len(watch.said.told) == 1


def test_the_addresses_of_a_process_and_whether_they_answer(monkeypatch):
    import socket
    monkeypatch.setattr(socket, "socket", REAL)         # to a server of this test only
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        port = server.getsockname()[1]
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as c:
            c.connect(("127.0.0.1", port))
            assert (socket.AF_INET, "127.0.0.1", port) in standstill.peers(os.getpid())
        assert standstill.answers([(socket.AF_INET, "127.0.0.1", port)]) is True
    assert standstill.answers([(socket.AF_INET, "127.0.0.1", port)]) is False
    assert standstill.peers(2 ** 30) == []


def test_without_a_known_address_nothing_is_claimed(run, watch):
    watch.known, watch.up = [], False
    watch.minutes(30)
    assert not watch.said.told and run.progress()["answers"] is None and not watch.asked


def test_a_token_that_cannot_be_renewed_without_a_network_is_no_refused_login():
    said = ("2026/12/29 10:44:22 CRITICAL: Failed to create file system for \"h:x\": Get \"https://a/\": couldn't fetch token: "
            "Post \"https://b/token\": dial tcp: lookup b: Temporary failure in name resolution")
    assert reasons.kind_of(reasons.cause(said)) == "network"
    for end in ("EOF", "context deadline exceeded (Client.Timeout exceeded while awaiting headers)", "dial udp 1.1.1.1:53: connect: network is down"):
        assert reasons.kind_of(reasons.cause(f"CRITICAL: couldn't fetch token: Post \"https://b/token\": {end}")) == "network"
    assert reasons.kind_of(reasons.cause(said + "\nERROR : /b/m/x: no space left on device")) == "full"
    assert reasons.kind_of(reasons.cause("CRITICAL: couldn't fetch token: invalid_grant: maybe token expired?")) == "login"


def test_the_notification_goes_with_the_window_or_without(monkeypatch, tmp_path):
    sent = []
    monkeypatch.setattr(tray_link, "send", lambda m, **_: sent.append(m) or True)
    standstill.tell("j", "nas:m", "2026-12-29T10:52:00").take_back()
    assert sent[0]["tell"]["job"] == "j" and "10:52" in sent[0]["tell"]["body"] and sent[1] == {"untell": sent[0]["tell"]["id"]}
    monkeypatch.setattr(tray_link, "send", lambda m, **_: False)
    fake, out = tmp_path / "notify-send", tmp_path / "out"
    fake.write_text(f"#!/bin/sh\ntrap 'echo gone >> {out}; exit' INT\necho \"$@\" >> {out}\nwhile :; do sleep 0.05; done\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    note = standstill.tell("j", "nas:m", "2026-12-29T10:52:00")
    time.sleep(0.3)
    note.take_back()
    time.sleep(0.3)
    assert out.read_text().splitlines()[-1] == "gone" and "--wait" in out.read_text()


def view(**progress):
    now = datetime(2026, 12, 29, 11, 2)
    status = {sp.CURRENTLY_SYNCING: "j", sp.SYNC_STARTED: "2026-12-29T10:40:00", sp.RUNNING: True, sp.SYNC_JOBS: {"j": {sp.REMOTE: "nas:m", sp.LOCAL: "/b/m"}},
              sp.PROGRESS: {"kind": "sync", "copied": 1, "queued": 3, "listed": 9, "copying": True, "still": 600, "since": "2026-12-29T10:52:00",
                            "silent": False, "answers": None, **progress}}
    jobs = tray_text.jobs_of(status, now)
    return jobs[0], status, jobs


def test_the_window_says_since_when_and_why():
    away, status, jobs = view(answers=False)
    assert "nas:m does not answer" in away.text and "since 10:52" in away.text and "trying" in away.text and ("stop_run", "Stop this run…") in away.actions
    assert tray_text.overall(status, jobs) == "Waiting for the other side" and "waits for the other side" in tray_text.headline(status, jobs)
    there = view(answers=True)[0]
    assert "since 10:52" in there.text and "nas:m can be reached" in there.text and "does not answer" not in there.text
    silent = view(answers=True, silent=True)[0]
    assert "Nothing has moved" not in silent.text and "cannot be told" in silent.text
    assert "10:52" not in view(still=100)[0].text and "10:52" in view(still=10, answers=False)[0].text
