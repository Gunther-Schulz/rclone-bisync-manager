"""A run in which nothing moves. rclone does not fail when the connection is gone, it waits, and the other jobs with it. So the run
is watched whether a window is open or not; where nothing has moved for a while, the addresses it was connected to are tried.
Only if none can be reached is it told: a slow line, a huge file or a server at work look the same from here. The sync is never touched."""

import logging
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import uuid

from rclone_bisync_manager import tray_link
from rclone_bisync_manager.logging_utils import log_error, log_message
from rclone_bisync_manager.subprocess_executor import current_pid

STILL = 120         # seconds without a movement after which the other side is asked
TOLD = 300          # and after which it is told that it does not answer
LOOK = 10
AGAIN = 60          # after a question without an answer; two of them, and it is told
LATER = 300         # after one with an answer
WAIT = 10           # for each address; the line can be full of the run's own files
KNOWN = 5           # addresses, the last ones used


def peers(pid):
    """[(family, address, port)] that a process is connected to, or tries to be, by the kernel's lists. No answer: []."""
    found, own = [], set()
    try:
        for n in os.listdir(f"/proc/{pid}/fd"):
            try:
                own.add(os.readlink(f"/proc/{pid}/fd/{n}"))
            except OSError:
                pass        # just closed
        for name, family in (("tcp", socket.AF_INET), ("tcp6", socket.AF_INET6)):
            with open(f"/proc/{pid}/net/{name}") as f:
                for line in f.readlines()[1:]:
                    x = line.split()
                    host, port = x[2].split(":")
                    if f"socket:[{x[9]}]" in own and int(port, 16):
                        raw = b"".join(int(host[i:i + 8], 16).to_bytes(4, sys.byteorder) for i in range(0, len(host), 8))
                        found.append((family, socket.inet_ntop(family, raw), int(port, 16)))
    except (OSError, ValueError, IndexError):       # it has ended
        pass
    return found


def answers(known):
    """Can one of these addresses be connected to? Only that: no login and no listing, which could disturb the running rclone."""
    for family, host, port in known:
        try:
            with socket.socket(family, socket.SOCK_STREAM) as s:
                s.settimeout(WAIT)
                s.connect((host, port))
                return True
        except OSError:
            pass
    return False


class Notice:
    """The one notification, which can be taken back: by the window that shows it, or by the notify-send that waits with it."""

    def __init__(self, key, remote, since):
        self.id, self.sender = uuid.uuid4().hex, None
        title = f"{key}: the other side does not answer"
        body = (f"Nothing has moved since {since[11:16]}. rclone goes on trying to reach {remote}. The other jobs wait meanwhile.")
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

    def __init__(self, recorder, remote):
        self.recorder, self.remote, self.known = recorder, remote, []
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
        pid = current_pid()
        for peer in peers(pid) if pid else ():
            self.known = [peer, *(k for k in self.known if k != peer)][:KNOWN]
        p = r.progress()
        if p["still"] < STILL and not self.misses:      # once a question had no answer, it is asked on: rclone's own next try looks like a movement
            r.answers = None
            return
        if time.monotonic() < self.next or not self.known:      # an ssh of its own, a network drive: it cannot be told
            return
        up = answers(self.known)
        with self.lock:
            if self.over.is_set():
                return
            self.next = time.monotonic() + (LATER if up else AGAIN)
            if up:
                if self.note:
                    log_message(f"{r.key}: {self.remote} can be reached again.")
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


def watch(recorder, remote):
    try:
        return Watch(recorder, remote).start() if recorder is not None else None
    except Exception as e:
        log_error(f"The run of {recorder.key} is not watched: {e}")
