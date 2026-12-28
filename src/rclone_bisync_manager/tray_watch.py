"""What the window knows about the daemon, and how it starts and stops it. No toolkit in here."""

import os
import shutil
import subprocess
import sys
import tempfile
import time

from rclone_bisync_manager import status_protocol as sp
from rclone_bisync_manager.daemon_client import request_status
from rclone_bisync_manager.env_helpers import RUNNING_CODE, installed_code
from rclone_bisync_manager.runtime_paths import get_lock_file_path, read_crash_log
from rclone_bisync_manager.reasons import cause, first_error, plain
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
        self.silent = None          # the process of a daemon that lives, but does not answer
        self.outdated = False       # the running daemon, or this window, is not the installed version
        self._misses = 0
        self._ends = {}
        self._sync_until = 0.0
        self._code = None

    def look(self):
        try:
            self.take(request_status(timeout=8, retries=2, retry_delay=0.3))
        except Exception as e:
            self.take({sp.MESSAGE: str(e)})

    def take(self, status):
        """A good status is the truth, whatever went wrong before it; an error reply ("Server busy") counts like
        no reply and is forgotten with the next good one."""
        if isinstance(status, dict) and sp.RUNNING in status:
            self._misses, self.start_error, self.status, self.known, self.silent = 0, None, status, True, None
            now = installed_code()
            self.outdated = now == self._code and RUNNING_CODE != now or status.get(sp.CODE) != now and now == self._code
            self._code = now        # the same at two looks: not in the middle of an update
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
        self.silent = None if self.starting else living_daemon()
        if not self.starting:
            problem = status.get(sp.MESSAGE) if isinstance(status, dict) else read_crash_log()
            if problem and str(problem).strip():
                self.start_error = str(problem).strip()

    def fresh(self):
        """Nothing is set up yet: no fault."""
        return not self.status and "Configuration file not found" in (self.start_error or "")

    def state(self):
        if not self.known:
            return DaemonState.INITIAL
        if self.starting and not self.status:
            return DaemonState.STARTING
        state = status_to_display_state(self.status, None if self.status or self.fresh() else self.start_error)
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
                    problem = start_problem(said.read()) or f"Exit code {code}"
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


def start_problem(said):
    """What the user needs of what the start command printed: its last error, without the steps before it."""
    lines = [line for line in said.splitlines() if line.strip()]
    for start in ("Error starting daemon: ", "Error loading configuration: ", "Configuration error: "):
        at = next((i for i, line in enumerate(lines) if line.startswith(start)), None)
        if at is not None:
            lines[at] = lines[at][len(start):].removeprefix("Error: ")
            end = next((i for i, line in enumerate(lines) if i > at and line.startswith(("Full traceback", "Traceback", "Error "))), None)
            return "\n".join(list(dict.fromkeys(lines[at:end]))[:15])       # all of them: the log lines before say the same
    return "\n".join(list(dict.fromkeys(lines))[-15:])


def living_daemon():
    """The process id of a daemon that holds the lock file, whether it answers or not."""
    try:
        with open(get_lock_file_path()) as f:
            pid = int(f.read().strip())
        with open(f"/proc/{pid}/cmdline", errors="replace") as f:
            return pid if "rclone-bisync-manager" in f.read() else None
    except (OSError, ValueError):
        return None


def daemon_command():
    """The command that belongs to this window (a venv need not be on PATH), else the one on PATH."""
    name = "rclone-bisync-manager"
    beside = os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])), name)
    return beside if os.access(beside, os.X_OK) else name


def open_versions(local, remote, name, conf=None):
    """Open a file as it is here, and a copy of it as it is on the other side. Returns what went wrong, or None."""
    place = os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "rclone-bisync-manager", "other-side")
    shutil.rmtree(place, ignore_errors=True)
    copy = os.path.join(place, "other side - " + os.path.basename(name))
    try:
        os.makedirs(place, mode=0o700)
        said = subprocess.run(["rclone", "--ask-password=false", *(["--config", conf] if conf else []), "copyto", f"{remote.rstrip('/')}/{name}" if not remote.endswith(":") else
                               remote + name, copy], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=600)
        if said.returncode:
            return f"The version on the other side could not be fetched. {plain(cause(said.stderr) or first_error(said.stderr))}"
        os.chmod(copy, 0o400)       # what is written into it would be lost
    except (OSError, subprocess.SubprocessError) as e:
        return f"The version on the other side could not be fetched: {e}"
    return open_path(os.path.join(local, name)) or open_path(copy)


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
