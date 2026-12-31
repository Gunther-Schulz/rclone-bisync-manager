#!/usr/bin/env python3
"""The program with the window and the icon: `rclone-bisync-manager-tray`."""

import argparse
import logging
import os
import re
import signal
import subprocess
import sys
import threading
import time

from rclone_bisync_manager import status_protocol as sp
from rclone_bisync_manager import tray_link, tray_text
from rclone_bisync_manager import autostart, relogin, starter
from rclone_bisync_manager.config import get_default_config_file
from rclone_bisync_manager.daemon_client import (
    request_pause, request_preview, request_reload, request_resume, request_run, request_status, request_stop, request_stop_run)
from rclone_bisync_manager.logging_utils import log_message, set_config, setup_loggers
from rclone_bisync_manager.tray_watch import DaemonWatch, living_daemon, open_path, open_versions

NAME = "rclone-bisync-manager"
DESKTOP_FILE = f"{NAME}-tray"
UNREACHABLE = 60        # seconds without window and icon after which the program ends


class Notes:
    """Desktop notifications. Sent by notify-send, which waits for the answer: it has to live as long as the
    button is to work. The button only ever opens the window."""

    def __init__(self, on_click):
        self.on_click = on_click        # (job, token), called in a thread
        self.waiting = set()
        self.of_job = {}                # job -> [notify-send, when, whether the job was in trouble while it was shown]
        self.by_id = {}                 # those that the daemon takes back itself
        self.closed = False
        try:
            can = subprocess.run(["notify-send", "--help"], capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.SubprocessError):
            can = ""
        self.buttons, self.tokens = "--action" in can, "--activation-token-fd" in can

    def show(self, title, body, job=None, urgent=False, label="Open Rclone Bisync Manager", id=None):
        """False if it could not be sent."""
        command = ["notify-send", f"--app-name={NAME}", f"--icon={NAME}", f"--hint=string:desktop-entry:{DESKTOP_FILE}",
                   f"--urgency={'critical' if urgent else 'normal'}"]
        read = write = None
        if self.buttons:
            command += ["--action=default=Open", f"--action=show={label}"]
            if self.tokens:
                read, write = os.pipe()
                command.append(f"--activation-token-fd={write}")
        try:
            p = subprocess.Popen(command + ["--", str(title), str(body)], stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, text=True, pass_fds=[write] if write else [])
        except OSError as e:
            log_message(f"Notification not sent ({e}): {title} - {body}", level=logging.WARNING)
            if read:
                os.close(read)
            return False
        finally:
            if write:
                os.close(write)
        self.waiting.add(p)
        if id:
            self.by_id[id] = p
        elif job:
            self.of_job.setdefault(job, []).append([p, time.monotonic(), False])
        threading.Thread(target=self._wait, args=(p, read, job), daemon=True).start()
        try:
            return p.wait(0.3) == 0         # still waiting: shown
        except subprocess.TimeoutExpired:
            return True

    def _wait(self, p, read, job):
        chosen = p.stdout.read().strip()
        p.wait()
        self.waiting.discard(p)
        token = None
        if read:
            with os.fdopen(read) as f:
                token = f.read().strip() or None
        if chosen and not self.closed:
            self.on_click(job, token)

    def keep_true(self, troubled, well):
        """Takes back what was said about a trouble that is over. notify-send does that when it is interrupted.
        News about a job that is well (files deleted, a resync done) stay."""
        for job, shown in list(self.of_job.items()):
            shown[:] = [n for n in shown if n[0].poll() is None]
            for n in list(shown):
                if job in troubled and time.monotonic() - n[1] > 3:     # the state may be older than the message
                    n[2] = True
                elif job in well and n[2]:
                    n[0].send_signal(signal.SIGINT)

    def take_back(self, id):
        p = self.by_id.pop(id, None)
        if p is not None and p.poll() is None:
            p.send_signal(signal.SIGINT)
        return p is not None

    def close(self):
        """Their buttons lead nowhere once the program has gone."""
        self.closed = True
        for p in list(self.waiting):
            p.terminate()


JUST_CHANGED = 2.0      # seconds


def menu_shape(spec):
    """What of the icon's menu cannot be changed by new words alone: which lines there are, and what those without a job do."""
    return [e if e is None or not i or e[2] is None and i else ("job", e[2]) for i, e in enumerate(spec) if i]


def own_command():
    path = os.path.abspath(sys.argv[0])
    return path if os.access(path, os.X_OK) and os.path.isfile(path) else f"{NAME}-tray"


def arguments(argv=None):
    parser = argparse.ArgumentParser(description="Window and tray icon of rclone-bisync-manager.")
    parser.add_argument("--background", action="store_true", help="Start with the icon only (for the autostart)")
    parser.add_argument("--icon-style", type=int, choices=(1, 2), default=1)
    parser.add_argument("--icon-thickness", type=int, default=40)
    parser.add_argument("--log-level", choices=("NONE", "DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"), default="NONE")
    parser.add_argument("--enable-experimental", action="store_true", help=argparse.SUPPRESS)     # does nothing
    parser.add_argument("--config", default=get_default_config_file(),
                        help="Config file path (default: same XDG path as CLI)")
    return parser.parse_args(argv)


def log_to_console(level):
    settings = type("TrayLogConfig", (), {})()
    settings.console_log = level != "NONE"
    settings.log_file_path = None
    settings.min_console_level = getattr(logging, level) if level != "NONE" else logging.CRITICAL + 1
    set_config(settings)
    setup_loggers(console_log=settings.console_log)


def clean_copies(clipboard):
    """Long paths are shown with invisible places to break at (tray_text.breakable). A copied command must work."""
    from PySide6.QtCore import QTimer

    def clean(mode):
        text = clipboard.text(mode)
        own = clipboard.ownsSelection() if mode == clipboard.Mode.Selection else clipboard.ownsClipboard()
        if own and "\u200b" in text:
            clipboard.setText(text.replace("\u200b", ""), mode)

    clipboard.changed.connect(lambda mode: QTimer.singleShot(0, lambda: clean(mode)))


def run(args):
    from PySide6.QtCore import QObject, Qt, Signal, Slot
    from PySide6.QtDBus import QDBusConnection, QDBusInterface, QDBusMessage, QDBusVariant
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon
    from rclone_bisync_manager.tray_icon import draw
    from rclone_bisync_manager.tray_window import Window

    class Desk(QObject):
        """Dark or light and the text size, from the desktop's portal: Qt follows neither by itself on GNOME."""
        PORTAL = ("org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop", "org.freedesktop.portal.Settings")
        WANTED = (("org.freedesktop.appearance", "color-scheme"), ("org.gnome.desktop.interface", "text-scaling-factor"))

        def __init__(self, qt, on_change):
            super().__init__(qt)
            self.qt, self.on_change = qt, lambda: None
            self.size = qt.font().pointSizeF()
            bus = QDBusConnection.sessionBus()
            portal = QDBusInterface(*self.PORTAL, bus, self)
            portal.setTimeout(1500)
            bus.connect(*self.PORTAL, "SettingChanged", self, "1changed(QString,QString,QDBusVariant)")
            for space, key in self.WANTED:
                answer = portal.call("ReadOne", space, key)
                if answer.type() == QDBusMessage.MessageType.ReplyMessage and answer.arguments():
                    self.changed(space, key, answer.arguments()[0])
            self.on_change = on_change

        @Slot(str, str, QDBusVariant)
        def changed(self, space, key, value):
            if (space, key) not in self.WANTED:
                return
            value = value.variant() if isinstance(value, QDBusVariant) else value
            if key == "color-scheme":
                self.qt.styleHints().setColorScheme(Qt.ColorScheme.Dark if value == 1 else Qt.ColorScheme.Light)
            elif value:
                font = self.qt.font()
                font.setPointSizeF(self.size * float(value))
                self.qt.setFont(font)
            self.on_change()

    class App(QObject):
        later = Signal(object)      # a function to be called by the thread that draws

        def __init__(self, qt):
            super().__init__(qt)
            self.qt = qt
            self.later.connect(self._call, Qt.ConnectionType.QueuedConnection)
            self.watch = DaemonWatch(args.config)
            self.last_status = None
            self.told_gone = self.stopped = False
            self.asked = {}         # job: (its last run, its title) when a run of it was asked for here
            self.window = None
            self.away_since = None
            self.menu_spec, self.sync_since = None, {}
            self.icons = {}
            self.notes = Notes(lambda job, token: self.later.emit(lambda: self.show_window(job, token)))
            self.window = Window(self)
            self.desk = Desk(qt, self.new_look)
            self.window.fit()
            self.tray = QSystemTrayIcon(self.icon(), self)
            self.tray.setToolTip("rclone bisync manager")
            self.tray.activated.connect(self._clicked)
            self.menu = QMenu()
            self.tray.setContextMenu(self.menu)
            self.has_icon = False
            self.refresh()

        @Slot(object)
        def _call(self, work):
            work()

        # -- keeping up with the daemon
        def icon(self):
            state = self.watch.state()
            if state not in self.icons:
                self.icons[state] = draw(state, args.icon_style, args.icon_thickness)
            return self.icons[state]

        def keep_looking(self):
            self.watch.look()
            if self.watch.status is None:
                self.start_daemon()         # as ever: starting this program starts the daemon
            while True:
                self.later.emit(self.refresh)
                time.sleep(1)
                self.watch.look()

        def refresh(self, afresh=False):
            has_icon = QSystemTrayIcon.isSystemTrayAvailable()
            if has_icon != self.has_icon:
                self.has_icon = has_icon
                self.tray.setVisible(has_icon)
            self._end_if_unreachable()
            status = self.watch.status
            if self.last_status and not status and not self.told_gone and not self.watch.starting:
                self.told_gone = True
                self.window.statusBar().clearMessage()      # what it was about to do
                if self.watch.silent:
                    self.say("The daemon does not answer", "Nothing new is shown until it does.", in_window=False)
                elif not self.stopped and not self.last_status.get(sp.SHUTTING_DOWN):
                    self.say("The daemon has stopped", "Nothing is synced until it is started again: open the window.", in_window=False)
            if status:
                self.told_gone = self.stopped = False
            self.last_status = status or self.last_status
            jobs = tray_text.jobs_of(status)
            self.notes.keep_true({j.key for j in jobs if j.state in tray_text.NEEDS_USER}, {j.key for j in jobs if j.state == "ok"})
            headline = tray_text.overall(status, jobs, self.watch.starting, self.watch.silent, fresh=self.watch.fresh())
            self.tray.setIcon(self.icon())
            self.tray.setToolTip(headline)
            spec = tray_text.menu(headline, jobs, bool((status or {}).get(sp.PAUSED)), bool(status),
                                  not status and not self.watch.starting and not self.watch.silent and not self.watch.fresh())
            if spec != self.menu_spec:
                # Someone may be reading the menu: where only words change, the lines stay and none is built anew.
                same = self.menu_spec is not None and menu_shape(spec) == menu_shape(self.menu_spec)
                self.menu_spec = spec
                if same:
                    for a, entry in zip(self.menu.actions(), spec):
                        if entry and not isinstance(entry[1], list):
                            a.setText(self._as_label(entry[0]))
                else:
                    self._fill(self.menu, spec)
                syncs = {e[2] for e in spec if e and e[1] == "run"}
                self.sync_since = {k: self.sync_since.get(k, time.monotonic()) for k in syncs}
            self.window.show_status(self.watch, jobs, has_icon, afresh)
            self._tell_outcome(status, jobs)

        @staticmethod
        def _last_run(status, key):
            job = ((status or {}).get(sp.SYNC_JOBS) or {}).get(key) or {}
            return job.get(sp.LAST_SYNC), (job.get(sp.JOB_ERROR) or {}).get("timestamp")

        def _tell_outcome(self, status, jobs):
            """Of the runs that were asked for here: a job that stands as it stood before would look as if nothing had happened."""
            views = {j.key: j for j in jobs}
            for key, (before, title) in list(self.asked.items()) if status else ():
                view = views.get(key)
                if view and (status.get(sp.CURRENTLY_SYNCING) == key or key in (status.get(sp.QUEUED_PATHS) or ()) or self._last_run(status, key) == before):
                    continue
                self.asked.pop(key, None)
                if not view or not self.window.isVisible():
                    continue
                self.window.statusBar().showMessage(f"{key} has run{', and nothing has changed' if view.title == title and view.state != 'ok' else ''}. {view.title}", 15000)
                if title is not None and view.state in tray_text.NEEDS_USER and self.window.tabs.currentIndex() == 0:
                    self.window.show_job(key)

        def new_look(self):
            """Dark, light or another text size: the window is built anew, since sizes and colours were computed."""
            was_open, tab = self.window.isVisible(), self.window.tabs.currentIndex()
            if self.window.question is not None:
                return self.refresh(True)
            old, self.window = self.window, Window(self)
            self.window.tabs.setCurrentIndex(tab)
            self.refresh()
            if was_open:
                self.window.show()
            old.hide()
            old.deleteLater()

        def _fill(self, menu, spec):
            menu.clear()
            for entry in spec:
                if entry is None:
                    menu.addSeparator()
                    continue
                text, action, job = entry
                if isinstance(action, list):
                    self._fill(menu.addMenu(text), action)
                    continue
                a = menu.addAction(self._as_label(text))
                a.setEnabled(action is not None)
                if job is not None and menu is self.menu:
                    a.triggered.connect(lambda _=False, k=job: self.job_chosen(k))
                elif action:
                    a.triggered.connect(lambda _=False, x=action, k=job: self.chosen(x, k))

        @staticmethod
        def _as_label(text):
            # Panels take one _ for the mark of a shortcut: by the rules all of them, GNOME's extension only the
            # first. And Qt turns the first & into one, doubled or not.
            gnome = "GNOME" in os.environ.get("XDG_CURRENT_DESKTOP", "").upper()
            return text.replace("_", "__", 1 if gnome else -1).replace("&", "\uff06")

        def job_chosen(self, key):
            """A line that has only just turned into "Sync ... now" was clicked for what it said before: that opens the window."""
            if time.monotonic() - self.sync_since.get(key, float("inf")) >= JUST_CHANGED:
                self.act(key, "run")
            else:
                self.show_window(key)

        def chosen(self, action, job):
            {"window": lambda: self.show_window(job), "pause": lambda: self.pause(job), "resume": self.resume, "all": self.sync_all, "start": lambda: self.start_daemon() if os.path.exists(self.config_file()) else self.show_window(),
             "quit": self.quit}[action]()

        def _clicked(self, reason):
            if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
                self.show_window()

        # -- the window
        def show_window(self, job=None, token=None):
            if token:
                os.environ["XDG_ACTIVATION_TOKEN"] = token      # Qt shows it to the desktop when it asks for the front
            self.refresh()
            w = self.window
            w.setWindowState(w.windowState() & ~Qt.WindowState.WindowMinimized)
            w.show()
            w.raise_()
            w.activateWindow()
            if job:
                w.show_job(job)
            else:
                w.show_notice()

        def window_closed(self):
            if self.has_icon:
                self.window.hide()
            else:
                self.quit()

        def _end_if_unreachable(self):
            """Nothing runs on that nobody can reach. A locked screen may take the icon away for a while."""
            if self.window.isVisible() or self.has_icon or self._locked():
                self.away_since = None
            elif self.away_since is None:
                self.away_since = time.monotonic()
            elif time.monotonic() - self.away_since > UNREACHABLE:
                log_message("No desktop shows the icon and the window is closed: ending.", level=logging.INFO)
                self.quit()

        def _locked(self):
            for name, path in (("org.gnome.ScreenSaver", "/org/gnome/ScreenSaver"),
                               ("org.freedesktop.ScreenSaver", "/org/freedesktop/ScreenSaver")):
                saver = QDBusInterface(name, path, name, QDBusConnection.sessionBus())
                saver.setTimeout(500)
                if saver.isValid() and saver.call("GetActive").arguments()[:1] == [True]:
                    return True
            return False

        def say(self, title, text="", in_window=True):
            """In the window where it is open, else as a notification. in_window: whether the window needs the text,
            or shows it anyway."""
            def show():
                if self.window.isVisible() and not self.window.isMinimized():
                    bar, line = self.window.statusBar(), " ".join(f"{title}. {text}".splitlines()) if text and in_window else title
                    if text and in_window and self.window.question is None and bar.fontMetrics().horizontalAdvance(line) > bar.width() - 30:
                        self.window.ask(tray_text.Question(title, text), None)      # the line at the foot would cut it off
                    else:
                        bar.showMessage(line, 15000)
                else:
                    threading.Thread(target=self.notes.show, args=(title, text), daemon=True).start()
            self.later.emit(show)

        def message(self, m):
            """From a second start or from the daemon; in a thread."""
            if "tell" in m:
                t = m["tell"]
                return self.notes.show(t.get("title"), t.get("body"), t.get("job"), urgent=True,
                                       label="Look at it" if t.get("job") else "Open Rclone Bisync Manager", id=t.get("id"))
            if "untell" in m:
                return self.notes.take_back(m["untell"])
            if "ping" in m:
                return True
            if "show" in m:
                self.later.emit(lambda: self.show_window(m["show"], m.get("token")))
                return True
            return False

        # -- wishes; the daemon may take its time to answer, so none of them waits here
        def background(self, work, *a):
            threading.Thread(target=work, args=a, daemon=True).start()

        def _ask_for(self, key, **request):
            title = next((j.title for j in tray_text.jobs_of(self.watch.status) if j.key == key), "")
            before = self._last_run(self.watch.status, key), title
            answer = request_run(key, **request)
            if answer.get(sp.STATUS) == "success":
                self.asked.pop(key, None)
                self.asked[key] = before
            good = answer.get(sp.STATUS) == "success"
            self.say(answer.get(sp.MESSAGE) if good else f"{key} was not started", "" if good else answer.get(sp.MESSAGE))
            self.watch.look()
            self.later.emit(self.refresh)

        def act(self, key, action):
            if action == "folder":
                return self.open(next((j.local for j in tray_text.jobs_of(self.watch.status) if j.key == key), None))
            if action == "back":
                told = ((self.watch.status or {}).get(sp.SYNC_JOBS) or {}).get(key, {}).get(sp.BROUGHT_BACK) or {}
                return self.window.show_log(key, told.get("at"))
            if action == "config":
                return self.open_config()
            if action == "run":
                self.background(self._ask_for, key)
                return
            if action == "stop_run":
                def stop():
                    answer = request_stop_run(key)
                    self.say(answer.get(sp.MESSAGE))
                self.window.ask(tray_text.stop_run_question(key), lambda: self.background(stop))
                return
            if action == "login":
                q = tray_text.login_question(key, self.watch.status)
                if not q:
                    return self.refresh()

                def login():
                    self.say(f"Log in to {q.request['remote']} in the browser", "It waits for ten minutes.")
                    good, said = relogin.login(q.request["conf"], q.request["remote"])
                    self.say(f"Logged in to {q.request['remote']}" if good else f"Not logged in to {q.request['remote']}", said)
                    if good:
                        self._ask_for(key)
                self.window.ask(q, lambda: self.background(login))
                return
            if action == "unlock":
                q = tray_text.unlock_question(key, self.watch.status)
                self.window.ask(q, lambda: self.background(lambda: self._ask_for(key, **q.request)))
                return
            self.window.statusBar().showMessage(f"Comparing both sides of {key}. A question follows; with very many files that takes minutes.")

            def work():
                found = request_preview(key, resync=action != "delete")

                def ask():
                    self.window.statusBar().clearMessage()
                    if found.get(sp.STATUS) != "success":
                        self.say(f"{key} cannot be looked at", found.get(sp.MESSAGE))
                        return
                    q = tray_text.deletion_question(key, found) if action == "delete" else \
                        tray_text.resync_question(key, found, action)
                    q = tray_text.dry_question(q, ((self.watch.status or {}).get(sp.SYNC_JOBS) or {}).get(key) or {})
                    self.window.ask(q, lambda: self.background(lambda: self._ask_for(key, **q.request)))
                self.later.emit(ask)
            self.background(work)

        def sync_all(self):
            def work():
                status = request_status() or self.watch.status          # as it is now, not as it was at the last look
                keys, out = tray_text.for_sync_all(status)
                before = {k: (self._last_run(status, k), None) for k in keys}
                answers = {k: request_run(k) for k in keys}
                self.asked = {k: b for k, b in before.items() if answers[k].get(sp.STATUS) == "success"}
                refused = [f"{k}: {a.get(sp.MESSAGE)}" for k, a in answers.items() if a.get(sp.STATUS) != "success"]
                if not out:
                    return self.say(f"{len(keys) - len(refused)} of {len(keys)} jobs run now, one after another", " ".join(refused))
                q = tray_text.left_out(len(keys) - len(refused), len(keys) + len(out), out)
                q.text = "\n\n".join([q.text, *refused])
                self.later.emit(lambda: self.window.ask(q, None) if self.window.isVisible() and not self.window.isMinimized() else self.say(q.title, q.text))
            self.background(work)

        def pause(self, choice):
            self.background(self._pause, lambda: request_pause(tray_text.pause_end(choice)), "Not paused")

        def resume(self):
            self.background(self._pause, request_resume, "Not resumed")

        def _pause(self, request, failed):
            answer = request()
            good = answer.get(sp.STATUS) == "success"
            self.say(answer.get(sp.MESSAGE) if good else failed, "" if good else answer.get(sp.MESSAGE))
            self.watch.look()
            self.later.emit(self.refresh)

        def start_daemon(self):
            if self.watch.starting or self.watch.status:
                return
            self.watch.starting = True

            def work():
                problem = self.watch.start()
                if problem and not self.watch.fresh():      # that the window says by itself
                    log_message(f"Daemon failed to start: {problem}", level=logging.ERROR)
                    self.say("The daemon could not start", problem[:300], in_window=False)
                self.later.emit(self.refresh)
            self.background(work)

        def stop_daemon(self):
            s = self.watch.status or {}
            self.window.ask(tray_text.stop_question(s.get(sp.CURRENTLY_SYNCING), s.get(sp.QUEUED_PATHS) or (), bool(s.get(sp.CONFIG_REFUSED))), lambda: self.background(self._stop))

        def _stop(self):
            self.stopped = True
            answer = request_stop(timeout=5, retries=2, retry_delay=0.3)
            good = isinstance(answer, dict) and answer.get(sp.STATUS) == "success"
            if not good:
                self.say("The daemon was not stopped", (answer or {}).get(sp.MESSAGE) or "It gave no answer.")

        def reload(self):
            on_jobs = self.window.tabs.currentIndex() == 0      # that page shows the reason anyway

            def work():
                answer = request_reload() or {sp.MESSAGE: "The daemon is not running."}
                good = answer.get(sp.STATUS) == "success"
                self.watch.look()
                warned = "\n\n".join((self.watch.status or {}).get(sp.CONFIG_WARNINGS) or ()) if good else ""
                self.say("The config file was read again" if good else "The config file was not taken over",
                         warned if good else answer.get(sp.MESSAGE), in_window=good or not on_jobs)
                self.later.emit(self.refresh)
                if not good:
                    self.later.emit(lambda: self.window.show_notice())
            self.background(work)

        def config_file(self):
            """What the daemon says, else what this program was started with: a broken config keeps it from starting."""
            return (self.watch.status or {}).get(sp.CONFIG_FILE_LOCATION) or os.path.abspath(os.path.expanduser(args.config))

        def create_config(self):
            def work():
                path = self.config_file()
                try:
                    starter.create(path)
                except OSError as e:
                    return self.say("No config file was written", str(e))
                self.say("The example was written", path)
                self.later.emit(self.start_daemon)
                open_path(path)
            self.background(work)

        def start_at_login(self, on):
            try:
                autostart.switch(on, own_command(), args.config if args.config != get_default_config_file() else None)
                self.say("Starts at login" if on else "Does not start at login any more")
            except OSError as e:
                self.say("That could not be saved", str(e))

        def end_silent(self):
            pid = self.watch.silent
            if not pid:
                return

            def work():
                for sign, wait in ((signal.SIGTERM, 8), (signal.SIGKILL, 8)):
                    if living_daemon() != pid:
                        break
                    os.kill(pid, sign)
                    end = time.monotonic() + wait
                    while living_daemon() == pid and time.monotonic() < end:
                        time.sleep(0.2)
                if living_daemon() == pid:
                    return self.say("The daemon could not be ended", "It waits for a drive or the network. Restart the computer.")
                self.watch.look()
                self.later.emit(self.start_daemon)
            self.window.ask(tray_text.end_question(pid), lambda: self.background(work))

        def restart(self):
            s = self.watch.status or {}
            running = s.get(sp.CURRENTLY_SYNCING)

            def work():
                self._stop()
                end = time.monotonic() + 60
                while living_daemon() and time.monotonic() < end:
                    time.sleep(0.3)
                if living_daemon():
                    return self.say("The daemon has not ended yet", "Try again in a moment.")
                self.later.emit(self._anew)
            if running:
                q = tray_text.stop_question(running, ())
                q.title, q.yes = "Restart while a sync is running?", "Restart"
                return self.window.ask(q, lambda: self.background(work))
            self.background(work)

        def _anew(self):
            """This program in its new version, in place of this one; it starts the daemon."""
            self.notes.close()
            self.tray.hide()
            command = own_command()
            os.execvp(command, [command, *[a for a in sys.argv[1:] if a != "--background"]])

        def open_config(self):
            path = self.config_file()

            def work():
                problem = open_path(path)
                if not problem:
                    return self.say("The config file is being opened. When you have saved it, press Reload config at the top of this window", "Its place is on the Program page.")
                if os.path.exists(path) and not open_path(os.path.dirname(path)):
                    return self.say("Your desktop has no program for this file, so its folder was opened", path)
                self.say(problem, "Open it in a text editor.")
            self.background(work)

        def open_versions(self, files, name):
            def work():
                self.say(f"Fetching {name} from the other side")
                problem = open_versions(files["local"], files["remote"], name, files.get("conf"))
                self.say(problem or f"Both versions of {name} are opened", "" if problem else "The one named \"other side\" is a copy.")
            self.background(work)

        def open(self, path):
            def work():
                problem = open_path(path)
                if problem:
                    self.say(problem)
            self.background(work)

        def open_folder(self, path):
            """Only a folder: what has taken its place under that name is not opened, which for a file could start it."""
            def work():     # also the look: a drive that hangs must not freeze the window
                problem = open_path(path) if os.path.isdir(path) else f"There is no folder {path} now."
                if problem:
                    self.say(problem)
            self.background(work)

        def quit(self):
            self.notes.close()
            self.tray.hide()
            self.qt.quit()

    qt = QApplication([sys.argv[0]])
    qt.setApplicationName(NAME)
    qt.setDesktopFileName(DESKTOP_FILE)
    qt.setQuitOnLastWindowClosed(False)
    clean_copies(qt.clipboard())
    qt.setWindowIcon(QIcon.fromTheme(NAME))
    app = App(qt)
    line = tray_link.Line(app.message)
    if not line.open():
        # Another one was faster by a blink.
        return 0 if tray_link.show_the_open_one(token=os.environ.get("XDG_ACTIVATION_TOKEN")) else 1
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, lambda *_: app.quit())         # seen at the next look at the daemon, within a second or so
    if not args.background:
        app.show_window()
    threading.Thread(target=app.keep_looking, daemon=True).start()
    try:
        return qt.exec()
    finally:
        app.notes.close()
        line.close()


def _missing_library(error):
    """The words for a library of the system that is not there, from the loader's own; else None."""
    m = re.match(r"((lib[\w.+-]*?)\.so(?:\.(\d+))?\S*): cannot open shared object file", str(error))
    if not m:
        return None
    name = m[2].lower() + ("-" if m[2][-1].isdigit() else "") + (m[3] or "")
    package = f" (on Debian and Ubuntu in the package {name})" if name.startswith(("libxcb", "libxkb", "libegl", "libgl1")) else ""
    return (f"The window cannot start: the library {m[1]} is missing{package}. The README names all packages under \"Installation\". "
            "The daemon works without them.")


def no_window(error):
    """Why PySide6 could not be loaded: it is not there, or a library of the system that it needs is not."""
    return _missing_library(error) or f"The window needs PySide6 ({error}). See \"Installation\" in the README. The daemon works without it."


def not_startable(plugin):
    """Under X11 Qt ends the process where a library is missing, and names libxcb-cursor0 whichever it is. So it is looked at before."""
    if os.environ.get("WAYLAND_DISPLAY") or os.environ.get("QT_QPA_PLATFORM", "xcb") != "xcb" or not plugin:
        return None
    import ctypes
    try:
        ctypes.CDLL(plugin)
    except OSError as e:
        return _missing_library(e)
    return None


def main():
    args = arguments()
    log_to_console(args.log_level)
    if tray_link.send({"show": None, "token": os.environ.get("XDG_ACTIVATION_TOKEN")} if not args.background else {"ping": 1}):
        return 0
    try:
        import PySide6.QtDBus, PySide6.QtSvg, PySide6.QtWidgets     # noqa: E401, F401
    except ImportError as e:
        sys.exit(no_window(e))
    if not any(os.environ.get(k) for k in ("DISPLAY", "WAYLAND_DISPLAY", "QT_QPA_PLATFORM")):
        sys.exit("There is no desktop to show a window on. The daemon works without: rclone-bisync-manager daemon start")
    from PySide6.QtCore import QLibraryInfo
    problem = not_startable(os.path.join(QLibraryInfo.path(QLibraryInfo.LibraryPath.PluginsPath), "platforms", "libqxcb.so"))
    if problem:
        sys.exit(problem)
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
