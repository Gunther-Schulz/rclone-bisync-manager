"""What the window knows about the daemon, and how it starts and stops it. No toolkit in here."""

import os
import subprocess
import sys
import tempfile
import time

from rclone_bisync_manager import status_protocol as sp
from rclone_bisync_manager.daemon_client import request_status
from rclone_bisync_manager.runtime_paths import read_crash_log
from rclone_bisync_manager.status_protocol import DaemonState, status_to_display_state

MISSES = 3              # so many looks without an answer, and the daemon counts as not running
START_TIMEOUT = 60
# What systemd told this window, or the desktop session it was started from, about themselves. Not true for the daemon.
OF_SYSTEMD = ("INVOCATION_ID", "SYSTEMD_EXEC_PID", "JOURNAL_STREAM", "NOTIFY_SOCKET", "LISTEN_PID", "LISTEN_FDS", "LISTEN_FDNAMES",
              "WATCHDOG_PID", "WATCHDOG_USEC", "MAINPID")
SHOW_SYNC = 2.0         # seconds that the icon shows a sync at least, however short it was


def version():
    try:
        from importlib.metadata import version as installed
        return installed("rclone-bisync-manager")
    except Exception:
        return "unknown"


class DaemonWatch:
    def __init__(self, config=None):
        self.config = config
        self.status = None          # the last good answer; None: not running
        self.start_error = None     # why it is not running, where that is known
        self.starting = False
        self.known = False          # whether anything is known yet
        self._misses = 0
        self._ends = {}
        self._sync_until = 0.0

    def look(self):
        try:
            self.take(request_status(timeout=8, retries=2, retry_delay=0.3))
        except Exception as e:
            self.take({sp.MESSAGE: str(e)})

    def take(self, status):
        """A good status is the truth, whatever went wrong before it; an error reply ("Server busy") counts like
        no reply and is forgotten with the next good one."""
        if isinstance(status, dict) and sp.RUNNING in status:
            self._misses, self.start_error, self.status, self.known = 0, None, status, True
            ends = {k: j.get(sp.LAST_SYNC) for k, j in (status.get(sp.SYNC_JOBS) or {}).items()}
            if status.get(sp.CURRENTLY_SYNCING) or any(self._ends.get(k) not in (None, t) for k, t in ends.items()):
                self._sync_until = time.monotonic() + SHOW_SYNC
            self._ends = ends
            return
        self._misses += 1
        if self._misses < MISSES and (self.known or status is not None):
            return
        self.known = True
        self.status = None
        if not self.starting:
            problem = status.get(sp.MESSAGE) if isinstance(status, dict) else read_crash_log()
            if problem and str(problem).strip():
                self.start_error = str(problem).strip()

    def state(self):
        if not self.known:
            return DaemonState.INITIAL
        if self.starting and not self.status:
            return DaemonState.STARTING
        state = status_to_display_state(self.status, None if self.status else self.start_error)
        if state == DaemonState.RUNNING and time.monotonic() < self._sync_until:
            return DaemonState.SYNCING
        return state

    def start(self):
        """Start the daemon; returns why it did not work, or None. The command ends as soon as the daemon is in
        the background, or has failed. It is never killed: where it does not end, it may be the daemon itself."""
        self.starting = True
        problem = None
        try:
            command = [daemon_command(), "daemon", "start"] + (["--config", self.config] if self.config else [])
            # A file, not a pipe: the daemon keeps it as its output for good, also after the window has gone.
            with tempfile.TemporaryFile("w+", errors="replace") as said:
                process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=said, stderr=said, start_new_session=True,
                                           env={k: v for k, v in os.environ.items() if k not in OF_SYSTEMD})
                code = self._wait(process)
                if code is None:
                    problem = f"No result within {START_TIMEOUT} seconds. The start goes on; the window shows it when the daemon answers."
                elif code != 0:
                    said.seek(0)
                    lines = list(dict.fromkeys(line for line in said.read().splitlines() if line.strip()))
                    problem = "\n".join(lines[-30:]) or f"Exit code {code}"
        except Exception as e:
            problem = str(e)
        self.look()
        self.starting = False
        if problem and self.status is None:
            self.start_error, self.known = problem, True
        return problem

    def _wait(self, process):
        """The exit code of the start command; 0 also when the daemon answers already; None when the time is up."""
        end = time.monotonic() + START_TIMEOUT
        while time.monotonic() < end:
            try:
                return process.wait(timeout=min(3, START_TIMEOUT))
            except subprocess.TimeoutExpired:
                self.look()
                if self.status:
                    return 0
        return None


def daemon_command():
    """The command that belongs to this window (a venv need not be on PATH), else the one on PATH."""
    name = "rclone-bisync-manager"
    beside = os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])), name)
    return beside if os.access(beside, os.X_OK) else name


def open_path(path):
    """Open a file or folder with the desktop's program for it. Returns what went wrong, or None."""
    if not path or not os.path.exists(path):
        return f"There is no {path}."
    try:
        code = subprocess.run(["xdg-open", path], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=30).returncode
        return f"No program could be opened for {path}." if code else None
    except subprocess.TimeoutExpired:
        return None         # it runs in the foreground, so it did open
    except OSError as e:
        return f"{path} could not be opened: {e}"
