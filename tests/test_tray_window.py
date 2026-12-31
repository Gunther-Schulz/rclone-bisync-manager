import sys
"""The window without a desktop (Qt's offscreen screen), and what stands behind it. tests/tray tries the real one."""

import os
import socket
from types import SimpleNamespace

import pytest

from rclone_bisync_manager import sync, tray_link, tray_text, tray_watch
from rclone_bisync_manager.status_protocol import DaemonState as S


def status(**job):
    job = {"sync_status": "COMPLETED", "resync_status": "COMPLETED", "last_sync": "2026-01-01T10:00:00", "local": "/b/x",
           "remote": "nas:x", **job}
    return {"running": True, "sync_jobs": {"calm": dict(job, error=None, sync_status="COMPLETED"), "x": job}, "queued_paths": []}


BAD = {"sync_status": "FAILED", "error": {"kind": "deletions", "message": "than max_delete allows"}}


# -- the line between daemon and window
def test_the_line(tmp_path, monkeypatch):
    monkeypatch.setattr(tray_link, "get_window_socket_path", lambda: str(tmp_path / "w"))
    got = []
    assert not tray_link.tell("t", "b", "x")        # no window: notify-send has to do it
    line = tray_link.Line(lambda m: got.append(m) or "tell" in m)
    assert line.open() and not tray_link.Line(got.append).open()
    assert tray_link.tell("t", "b", "x") and got == [{"tell": {"title": "t", "body": "b", "job": "x"}}]
    assert not tray_link.send({"other": 1})
    with socket.socket(socket.AF_UNIX) as s:
        s.connect(str(tmp_path / "w"))
        s.sendall(b"no json\n")
        assert s.recv(10) == b""
    line.close()
    assert not tray_link.tell("t", "b")
    line.lock.close()
    (tmp_path / "w").write_text("left by a crash")
    again = tray_link.Line(lambda m: True)
    assert again.open() and tray_link.tell("t", "b")
    again.close()


def test_the_daemon_tells_the_window_or_else_the_desktop(monkeypatch):
    sent, told = [], []
    monkeypatch.setattr("subprocess.run", lambda *a, **k: sent.append(a) or SimpleNamespace(returncode=0))
    monkeypatch.setattr(sync.tray_link, "tell", lambda *a: told.append(a) or True)
    sync.TOLD.clear()
    sync.tell_once("x", "t", "b")
    assert told == [("t", "b", "x")] and not sent
    monkeypatch.setattr(sync.tray_link, "tell", lambda *a: False)
    monkeypatch.setattr("shutil.which", lambda n: n)
    sync.notify_user("t", "b")
    assert len(sent) == 1


# -- what the window knows
def test_the_watch_recovers_from_everything(monkeypatch):
    monkeypatch.setattr(tray_watch, "read_crash_log", lambda: "crashed")
    w = tray_watch.DaemonWatch()
    assert w.state() == S.INITIAL
    w.take(status())
    w.take(None)
    w.take({"status": "error", "message": "Server busy"})
    assert w.status and w.state() == S.RUNNING          # two misses are none
    w.take(None)
    assert w.status is None and w.start_error == "crashed" and w.state() == S.FAILED
    w.take(status())
    assert w.start_error is None and w.state() == S.RUNNING
    w.take(status(last_sync="2026-01-01T11:00:00"))
    assert w.state() == S.SYNCING                       # so short a run is seen all the same


def test_a_start_that_fails_says_why_once(monkeypatch):
    monkeypatch.setattr(tray_watch, "daemon_command", lambda: "x")
    monkeypatch.setattr(tray_watch, "request_status", lambda **k: None)

    def popen(command, stdout, env, **k):
        assert command == ["x", "daemon", "start", "--config", "/c"] and "INVOCATION_ID" not in env and "PATH" in env
        stdout.write("bad cron\nbad cron\n\nusing /c\n")
        return SimpleNamespace(wait=lambda timeout: 1)
    monkeypatch.setenv("INVOCATION_ID", "of the desktop")
    monkeypatch.setattr(tray_watch.subprocess, "Popen", popen)
    w = tray_watch.DaemonWatch("/c")
    assert w.start() == "bad cron\nusing /c" == w.start_error and w.state() == S.FAILED and not w.starting


def test_a_start_without_an_end_is_not_killed(monkeypatch):
    def wait(timeout):
        raise tray_watch.subprocess.TimeoutExpired("x", timeout)
    answers = [None, status()]
    monkeypatch.setattr(tray_watch, "START_TIMEOUT", .2)
    monkeypatch.setattr(tray_watch, "daemon_command", lambda: "x")
    monkeypatch.setattr(tray_watch, "request_status", lambda **k: answers.pop(0) if answers else status())
    monkeypatch.setattr(tray_watch.subprocess, "Popen", lambda *a, **k: SimpleNamespace(wait=wait))     # has no kill
    assert tray_watch.DaemonWatch().start() is None and not answers
    monkeypatch.setattr(tray_watch, "request_status", lambda **k: None)
    assert "The start goes on" in tray_watch.DaemonWatch().start()


@pytest.mark.parametrize("env, parent, service", [
    ({}, "systemd", False), ({"INVOCATION_ID": "a"}, "gnome-shell", False), ({"INVOCATION_ID": "a"}, "systemd", True),
    ({"INVOCATION_ID": "a", "SYSTEMD_EXEC_PID": "own"}, "fish", True), ({"INVOCATION_ID": "a", "SYSTEMD_EXEC_PID": "1"}, "systemd", False)])
def test_what_counts_as_a_systemd_service(monkeypatch, tmp_path, env, parent, service):
    import builtins
    import os
    from rclone_bisync_manager import commands
    (tmp_path / "comm").write_text(parent + "\n")
    for k in ("INVOCATION_ID", "SYSTEMD_EXEC_PID"):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, str(os.getpid()) if v == "own" else v)
    real = open
    monkeypatch.setattr(builtins, "open", lambda p, *a, **k: real(tmp_path / "comm" if str(p).endswith("/comm") else p, *a, **k))
    assert commands.is_systemd_service() is service


def test_trouble_is_on_top_and_the_queue_has_an_order():
    s = status(**BAD)
    assert [j.key for j in tray_text.jobs_of(s)] == ["x", "calm"]
    s = {**status(), "currently_syncing": "calm", "queued_paths": ["b", "x"]}
    assert [j.title for j in tray_text.jobs_of(s)] == ["Syncing", "Waiting its turn, 1 before it"]


def test_the_copied_details_name_no_job():
    text = tray_text.details(status(**BAD), None, "1", "/c.yaml", "Linux")
    assert "1 in sync, 1 stopped" in text and "calm" not in text and "nas" not in text


def test_long_names():
    assert tray_text.shorten("x" * 50 + "end") == "x" * 26 + "…" + "x" * 9 + "end"
    long = "/a/" + "ü_" * 40
    assert tray_text.breakable(long).replace("\u200b", "") == long and tray_text.breakable("short/path") == "short/path"


# -- the window itself
@pytest.fixture(scope="module")
def qt():
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    widgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
    yield widgets.QApplication.instance() or widgets.QApplication([])


@pytest.fixture
def window(qt, tmp_path):
    from rclone_bisync_manager.tray_window import Window
    done = []
    note = lambda name: lambda *a: done.append((name, *a))      # noqa: E731
    app = SimpleNamespace(window=None, asked={}, watch=tray_watch.DaemonWatch(), last_status=None, config_file=lambda: "/c.yaml",
                          **{n: note(n) for n in ("act", "open", "sync_all", "start_daemon", "stop_daemon", "open_config",
                                                  "reload", "quit", "window_closed", "pause", "resume", "create_config", "restart", "start_at_login", "end_silent")})
    app.window = Window(app)
    app.window.done = done

    def show(s, icon=True):
        app.watch.take(s)
        app.last_status = s
        app.window.show_status(app.watch, tray_text.jobs_of(s), icon)
        app.window.show()
    app.window.feed = show
    yield app.window
    app.window.hide()


def press(box, text):
    from PySide6.QtWidgets import QPushButton
    [b for b in box.findChildren(QPushButton) if b.text() == text and b.isVisible()][0].click()


def test_the_buttons_of_a_card(window, tmp_path):
    window.feed(status(**BAD))
    card = window.cards["x"][1]
    press(card, "Bring the files back…")
    press(card, "Delete them on the other side too…")
    for a in card.menu.actions():
        a.trigger()
    assert window.done == [("act", "x", "restore"), ("act", "x", "delete"), ("open", "/b/x"), ("open_config",), ("act", "x", "resync")]
    log = tmp_path / "log"
    log.write_text("about calm\nabout x\n")
    window.app.last_status["log_file_location"] = str(log)
    from rclone_bisync_manager import runs
    at = {"started": "2026-12-27T22:00:00", "ended": "2026-12-27T22:01:00"}
    runs.keep({"job": "x", "kind": "sync", **at, "result": "failed", "error": {"kind": "other", "message": "why it failed"},
               "changes": [["new", "local", "song.txt"]], "count": 1, "words": "ERROR : bad", "local": "/b/x", "remote": "nas:x"})
    press(card, "Log")
    assert window.tabs.currentIndex() == 1 and window.runs.count() == 1
    assert "why it failed" in window.log.toPlainText() and "✖ ERROR" in window.log.toPlainText()
    window.only.setText("SONG")
    assert "copied to this computer" in window.runs.item(0).text() and window.log.textCursor().selectedText() == "song.txt"
    window.only.setText("nothere")
    assert window.runs.count() == 0 and "No file with" in window.reach.text()
    window.show_log("")
    assert window.log.toPlainText() == "about calm\nabout x\n"


def test_a_card_changes_only_with_its_job_and_keeps_the_focus(window):
    window.feed(status())
    calm, x = window.cards["calm"][1], window.cards["x"][1]
    window.feed(status(last_good="2026-01-01T12:00:00"))
    window.feed(status(last_good="2026-01-01T12:00:00"))
    assert window.cards["x"][1] is not x
    assert calm is not window.cards["calm"][1]
    same = window.cards["x"][1]
    window.feed(status(last_good="2026-01-01T12:00:00"))
    assert window.cards["x"][1] is same


def test_the_questions_default_is_no(window):
    window.feed(status())
    said = []
    window.ask(tray_text.Question("Delete?", "text", "Delete", True, [("Missing", ["a"], 3)]), lambda: said.append(1))
    d = window.question
    from PySide6.QtWidgets import QPushButton
    assert [b.text() for b in d.findChildren(QPushButton) if b.isDefault()] == ["Cancel"]
    press(d, "Cancel")
    assert not said and window.question is None
    window.ask(tray_text.Question("Delete?", "text", "Delete"), lambda: said.append(1))
    press(window.question, "Delete")
    assert said == [1]


def test_the_choice_of_the_winner(window):
    window.feed(status())
    said = []
    q = tray_text.Question("Resync?", "text", "Resync", names=[("Differs", ["a"], 1)], request={"resync": True},
                           choices=[("path2", "this one", [("Differs", ["a here"], 1)]), ("path1", "that one", [("Differs", ["a there"], 1)])],
                           ask="keep:")
    window.ask(q, lambda: said.append(dict(q.request)))
    from PySide6.QtWidgets import QPlainTextEdit, QPushButton, QRadioButton
    d = window.question
    yes = [b for b in d.findChildren(QPushButton) if b.text() == "Resync"][0]
    assert not yes.isEnabled()
    [r for r in d.findChildren(QRadioButton) if r.text() == "that one"][0].setChecked(True)
    assert yes.isEnabled() and "a there" in d.findChildren(QPlainTextEdit)[0].toPlainText()
    yes.click()
    assert said == [{"resync": True, "mode": "path1"}]


def test_no_daemon_and_no_icon(window):
    for _ in range(3):
        window.feed(None, icon=False)
    assert window.notice_buttons["start"].isVisible() and window.no_icon.isVisible() and not window.cards
    press(window.notice, "Start the daemon")
    assert window.done == [("start_daemon",)]


def test_every_state_has_its_picture(qt):
    from rclone_bisync_manager.tray_icon import LOOKS, draw
    assert set(LOOKS) == set(S) and len(set(LOOKS.values())) == 11
    assert all(not draw(s, style).isNull() for s in S for style in (1, 2))


def test_a_start_with_a_faulty_config_names_all_errors():
    said = "ERROR: bad: j0: wrong\nj1: wrong\nError loading configuration: j0: wrong\nj1: wrong\n"
    assert tray_watch.start_problem(said) == "j0: wrong\nj1: wrong"


def test_without_a_config_nothing_is_called_a_fault():
    w = tray_watch.DaemonWatch()
    w.known, w.start_error = True, "Configuration file not found: /c"
    assert w.fresh() and w.state() == S.OFFLINE
    w.start_error = "else"
    assert not w.fresh() and w.state() == S.FAILED
    assert tray_text.headline(None, [], fresh=True).startswith("Welcome")


def test_the_frame_of_a_job_goes_after_a_while_and_not_after_its_window(window, qt):
    from PySide6.QtCore import QCoreApplication, QEvent
    from shiboken6 import isValid
    window.feed(status(**BAD))
    window.show_job("x")
    assert window.marked == "x" and window.marking.isActive() and window.cards["x"][1].lineWidth() == 3
    window.marking.timeout.emit()
    assert window.marked is None and window.cards["x"][1].lineWidth() == 1
    other = type(window)(window.app)        # a new look builds another window and drops the old one
    other.show_job("x")
    timer = other.marking
    other.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not isValid(timer)


def test_what_came_back_is_listed_by_folder_and_each_folder_opens(window):
    from rclone_bisync_manager import runs
    back = {"record": "ok", "since": "2026-12-27T21:00:00", "dates": True, "sure": True, "count": 3, "maybe": [], "maybe_count": 0, "groups": [
        {"side": "local", "since": "2026-12-27T21:00:00", "count": 3, "unsure": 0,
         "folders": [["", 1, 0], ["old\nline", 2, 0]], "names": [["old\nline/a", False, None], ["old\nline/b", False, None], ["top", False, None]]}]}
    at = "2026-12-27T22:01:00"
    runs.keep({"job": "x", "kind": "resync", "started": "2026-12-27T22:00:00", "ended": at, "result": "ok", "local": "/b/x", "remote": "nas:x",
               "changes": [["new", "local", "top"]], "count": 1, "resync": {"why": "filters", "mode": "newer", "back": back}})
    runs.keep({"job": "x", "kind": "sync", "started": "2026-12-27T23:00:00", "ended": "2026-12-27T23:01:00", "result": "ok",
               "changes": [["new", "local", "later"]], "count": 1, "local": "/b/x", "remote": "nas:x"})
    opened = []
    window.app.open_folder = opened.append
    window.feed(status(brought_back={"at": at, "back": back}))
    assert ("back", "Show what came back") in tray_text.jobs_of(window.app.last_status)[-1].actions
    window.show_log("x", at)
    assert window.runs.currentRow() == 1 and window.back.isVisible()        # the resync, not the newer run
    head = window.back.topLevelItem(0)
    lines = [head.child(i) for i in range(head.childCount())]
    assert [line.text(0) for line in lines] == ["1 file directly in the job's folder", "2 files in old\ufffdline"]
    assert not lines[1].isExpanded() and [lines[1].child(i).text(0) for i in range(2)] == ["a", "b"]
    for line in lines:
        window.back.itemWidget(line, 1).click()
    assert opened == ["/b/x", "/b/x/old\nline"]
    lines[1].setExpanded(True)
    window.read_log()
    assert window.back.topLevelItem(0).child(1).isExpanded()        # what was opened stays open
    window.runs.setCurrentRow(0)
    assert not window.back.isVisible()


def test_a_drive_that_hangs_does_not_freeze_open_folder():
    import inspect
    from rclone_bisync_manager import system_tray
    body = inspect.getsource(system_tray).split("def open_folder(self, path):")[1].split("def quit")[0]
    assert "def work():" in body and body.index("def work():") < body.index("os.path.isdir")


def test_a_side_can_be_picked_in_a_question_without_names(window, monkeypatch):
    raised = []
    monkeypatch.setattr(sys, "excepthook", lambda *a: raised.append(a[1]))     # Qt hands what a slot raises to this, and goes on
    q = tray_text.Question("Resync job?", "text", "Resync", choices=[("path1", "one", []), ("path2", "two", [])])
    window.ask(q, lambda: None)
    from PySide6.QtWidgets import QRadioButton
    for radio in window.question.findChildren(QRadioButton):
        radio.click()
    assert not raised and q.request["mode"] == "path2"


def test_the_commands_for_the_check_file_can_be_copied_as_they_are(qt):
    from PySide6.QtWidgets import QPushButton, QWidget

    from rclone_bisync_manager import tray_window

    commands = "mkdir -p '/home/u/a very/long_folder_name_that_gets_places_to_break_at'\ntouch /home/u/x/RCLONE_TEST"
    job = tray_text.Job("x", "wait", "Waiting", "waiting", "There is no file.\nIn a terminal:\n" + commands, "", [], "/b/x", "", "nas:x", "",
                        commands=commands)
    app = SimpleNamespace(asked={}, window=QWidget(), act=lambda *a: None, open_config=None, open=None)
    card = tray_window.Card(app, job)
    next(b for b in card.findChildren(QPushButton) if b.text() == "Copy commands").click()
    assert qt.clipboard().text() == commands
