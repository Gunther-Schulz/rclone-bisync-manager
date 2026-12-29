"""A run in which nothing moves. rclone does not fail when the connection is gone, it waits, and the other jobs with it. So the run
is watched whether a window is open or not; where nothing has moved for a while, the other side is asked by an rclone of its own.
Only one that gives no answer is told: a slow line, a huge file or a server at work look the same from here. The sync is never touched."""

import logging
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import uuid

from rclone_bisync_manager import tray_link
from rclone_bisync_manager.logging_utils import log_error, log_message
from rclone_bisync_manager.reasons import NO_NETWORK
from rclone_bisync_manager.resync_backup import _for_copy, option_args, without_filters

STILL = 120         # seconds without a movement after which the other side is asked
TOLD = 300          # and after which it is told that it does not answer
LOOK = 10
AGAIN = 60          # after a question without an answer; two of them, and it is told
LATER = 300         # after one with an answer
WAIT = 60           # an answer may take so long: the line can be full of the run's own files


def answers(remote, options, wait=WAIT):
    """Does the other side answer? Whatever it says is an answer, "no such folder" and "no" too."""
    options = {k: v for k, v in _for_copy(without_filters(options)).items()
               if not k.startswith(("log", "stats", "use_json_log", "verbose", "quiet", "retries", "low_level", "timeout", "contimeout"))}
    command = ["rclone", "lsjson", "--stat", remote, *option_args(options), "--retries=1", "--low-level-retries=1", "--contimeout=20s",
               "--timeout=40s", "--ask-password=false", "--log-file="]
    with tempfile.TemporaryFile("w+", errors="replace") as said:
        p = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=said, start_new_session=True)
        try:
            code = p.wait(wait)
        except subprocess.TimeoutExpired:
            p.kill()        # not waited for: on a network drive that is away it may hang even then
            return False
        said.seek(0)
        return code == 0 or not re.search(NO_NETWORK, said.read(), re.IGNORECASE)


class Notice:
    """The one notification, which can be taken back: by the window that shows it, or by the notify-send that waits with it."""

    def __init__(self, key, remote, since):
        self.id, self.sender = uuid.uuid4().hex, None
        title = f"{key}: the other side does not answer"
        body = (f"Nothing has moved since {since[11:16]}. The run waits, and goes on by itself once {remote} can be reached. The other jobs wait "
                f"meanwhile. This message then goes away.")
        log_message(f"NOTIFY: {title} -- {body}", logging.WARNING)
        if tray_link.send({"tell": {"title": title, "body": body, "job": key, "id": self.id}}) or not shutil.which("notify-send"):
            return
        command = ["notify-send", "--app-name=rclone-bisync-manager", "--urgency=critical"]
        for more in (["--wait"], []):       # an old one does not know it: then the message stays until it is clicked away
            self.sender = subprocess.Popen([*command, *more, title, body], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                           stderr=subprocess.DEVNULL, start_new_session=True)
            try:
                if self.sender.wait(1) == 0:
                    return
            except subprocess.TimeoutExpired:
                return

    def take_back(self):
        if self.sender is None:
            tray_link.send({"untell": self.id})
        elif self.sender.poll() is None:
            self.sender.send_signal(signal.SIGINT)
            try:
                self.sender.wait(2)
            except subprocess.TimeoutExpired:
                self.sender.kill()


def tell(key, remote, since):
    return Notice(key, remote, since)


class Watch:
    """Of one run, from its recorder. Its errors never reach the sync."""

    def __init__(self, recorder, remote, options):
        self.recorder, self.remote, self.options = recorder, remote, options
        self.over, self.misses, self.next, self.note = threading.Event(), 0, 0.0, None
        self.lock = threading.Lock()

    def start(self):
        threading.Thread(target=self._go, name="standstill", daemon=True).start()
        return self

    def _go(self):
        while not self.over.wait(LOOK):
            try:
                self.look()
            except Exception as e:
                log_error(f"The run of {self.recorder.key} is not watched any more: {e}")
                return

    def look(self):
        r = self.recorder
        p = r.progress()
        if p["still"] < STILL and not self.misses:      # once a question had no answer, it is asked on: rclone's own next try looks like a movement
            r.answers = None
            return
        if time.monotonic() < self.next:
            return
        up = answers(self.remote, self.options)
        with self.lock:
            if self.over.is_set():
                return
            self.next = time.monotonic() + (LATER if up else AGAIN)
            if up:
                if self.note:
                    log_message(f"{r.key}: {self.remote} answers again.")
                self.misses = 0
                r.away, r.answers = None, True
                self._take_back()
                return
            self.misses += 1
            if self.misses == 1:
                self.since, self.at = p["since"], time.monotonic() - p["still"]
            elif not self.note:
                r.away = self.since
                if time.monotonic() - self.at >= TOLD:
                    self.note = tell(r.key, self.remote, r.away)

    def _take_back(self):
        note, self.note = self.note, None
        if note:
            note.take_back()

    def end(self):
        """The run is over; what became of it is told by others."""
        self.over.set()
        with self.lock:
            self._take_back()


def watch(recorder, remote, options):
    try:
        return Watch(recorder, remote, options).start() if recorder is not None else None
    except Exception as e:
        log_error(f"The run of {recorder.key} is not watched: {e}")
