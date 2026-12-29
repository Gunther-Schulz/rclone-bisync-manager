"""rclone's lock file of a bisync. rclone leaves it behind when it is killed, and then refuses every later run; the file names a
process, but not the computer. So the manager writes down which rclone it starts, and where. Only a lock of such a process,
proven to have ended, is cleared without asking."""

import glob
import json
import os
import re
import socket
from dataclasses import dataclass
from datetime import datetime

from rclone_bisync_manager import runs
from rclone_bisync_manager.logging_utils import log_error, log_message

GONE, RUNNING, DEAD, EXPIRED, UNKNOWN = "gone", "running", "dead", "expired", "unknown"
ENDED = (GONE, DEAD, EXPIRED)            # the job can go on
NOTES = 200         # kept for each job; a job that is refused every few minutes must not push out the one that counts
SLACK = 300         # seconds from the start of rclone to its lock


@dataclass
class Lock:
    state: str
    pid: int = 0
    until: str = None           # it runs out by itself then
    id: str = ""                # tells this lock from a later one at the same place


def _read(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def here():
    """This start of this computer, and this container of it: a process id means something only within these."""
    try:
        machine = _read("/etc/machine-id").strip()
    except OSError:
        machine = ""
    return {"boot": _read("/proc/sys/kernel/random/boot_id").strip(), "space": os.readlink("/proc/self/ns/pid"),
            "machine": f"{machine} {socket.gethostname()}" if machine else ""}


def note(key, pid, args):
    """rclone was started. Errors never reach the sync: without the note its lock is left to the user."""
    try:
        place = runs.folder(key)
        os.makedirs(place, mode=0o700, exist_ok=True)
        path = os.path.join(place, f"rclone-{pid}.json")
        with open(path + ".part", "w", encoding="utf-8") as f:
            json.dump({"pid": pid, "since": runs._since_boot(pid), "at": datetime.now().timestamp(),
                       "in_place": "--inplace" in args or bool(os.environ.get("RCLONE_INPLACE")), **here()}, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(path + ".part", path)
        # Not only the last one: the rclone that a lock refuses is noted too.
        for old in sorted(glob.glob(os.path.join(glob.escape(place), "rclone-*.json")), key=os.path.getmtime)[:-NOTES]:
            os.unlink(old)
    except (OSError, IndexError, ValueError) as e:
        log_error(f"Which rclone runs for {key} could not be written down: {e}")


def _noted(pid):
    for path in glob.glob(os.path.join(glob.escape(runs.folder()), "*", f"rclone-{pid}.json")):
        try:
            found = json.loads(_read(path))
            if found["pid"] == pid:
                yield found
        except (OSError, ValueError, KeyError, TypeError):
            pass


def _alive(pid, since=None):
    try:
        stat = _read(f"/proc/{pid}/stat").rsplit(")", 1)[1].split()
        return stat[0] not in "ZX" and since in (None, stat[19])
    except (OSError, IndexError):
        return False


def _is_bisync(pid):
    try:
        words = _read(f"/proc/{pid}/cmdline").split("\0")
        return os.path.basename(words[0]).startswith("rclone") and "bisync" in words[1:] and _alive(pid)
    except OSError:
        return False


def _time(text):
    # Six digits and no "Z": Python 3.10 reads nothing else.
    text = re.sub(r"\.(\d+)", lambda m: "." + m[1][:6].ljust(6, "0"), text)
    return datetime.fromisoformat(re.sub("Z$", "+00:00", text)).timestamp()


def _at_work(folders):
    """An rclone bisync of these two folders on this computer, whatever the lock says."""
    for pid in filter(str.isdigit, os.listdir("/proc")):
        if _is_bisync(pid) and all(f in _read(f"/proc/{pid}/cmdline").split("\0") for f in folders):
            return int(pid)
    return 0


def _look(path):
    try:
        text = _read(path)
    except FileNotFoundError:
        return Lock(GONE)
    except OSError:
        return Lock(UNKNOWN, id="unreadable")
    lock = Lock(UNKNOWN, id=text.strip())
    try:
        said = json.loads(text)
        lock.pid, renewed, expires = int(said["PID"]), _time(said["TimeRenewed"]), _time(said["TimeExpires"])
    except (ValueError, KeyError, TypeError):       # being written, or cut off by a power cut
        return lock
    now = datetime.now().timestamp()
    limited = expires - now < 366 * 86400           # without max_lock rclone writes 200 years
    if limited:
        lock.until = datetime.fromtimestamp(expires).isoformat(timespec="seconds")
    if _is_bisync(lock.pid):
        lock.state = RUNNING
    elif not path.endswith(".lck") or os.path.islink(path) or said.get("Session") != path[:-4]:
        pass
    elif any(_ended(n, renewed, limited) for n in _noted(lock.pid)):
        lock.state = DEAD
    elif limited and expires < now:
        lock.state = EXPIRED            # rclone takes it over by itself
    return lock


def look(path, folders=()):
    """What is true about this lock file now. `folders`: the remote and the local one, as rclone is given them."""
    lock = _look(path)
    try:
        working = _at_work(folders) if folders and lock.state != RUNNING else 0
    except OSError:
        working = 0
    if working:
        lock.state, lock.pid = RUNNING, working
    return lock


def _ended(noted, renewed, limited):
    """Whether the lock is of this process, and the process has ended for certain."""
    try:
        if noted["in_place"] or renewed < noted["at"] - 5 or not limited and renewed > noted["at"] + SLACK:
            return False        # with `inplace` a file cut off in the middle has its real name
        now = here()
        if noted["boot"] == now["boot"]:
            return noted["space"] == now["space"] and not _alive(noted["pid"], noted["since"])
        return bool(now["machine"]) and noted["machine"] == now["machine"]      # the computer was started anew
    except (OSError, KeyError, TypeError):
        return False


def clear(path, seen):
    """Remove the lock that was `seen` (its id), and no other. Returns whether it is gone."""
    aside = f"{path}.cleared"
    try:
        os.rename(path, aside)      # at once, so that no other rclone's lock is taken away between a look and the removal
        if _read(aside).strip() != seen:
            os.link(aside, path)    # another run's: put back, unless there is a newer one already
            os.unlink(aside)
            return False
        os.unlink(aside)
        return True
    except FileNotFoundError:
        return not os.path.exists(path)
    except OSError as e:
        log_error(f"The lock {path} could not be cleared: {e}")
        return False


def named_in(text):
    """The lock file that rclone's words, or the manager's, name."""
    found = re.search(r'rclone deletefile "([^"\n]+\.lck)"|(?:The lock file is|delete the lock file) (.+?\.lck)\.(?:\s|$)', text or "")
    return (found[1] or found[2]) if found else None


def clear_if_ended(key, output, folders=()):
    """After rclone refused because of a lock: whether the run may be tried again at once."""
    path = named_in(output)
    if not path:
        return False
    lock = look(path, folders)
    if lock.state == GONE:
        log_message(f"The earlier run of {key} has just ended; its lock is gone. Starting again.")
        return True
    if lock.state == DEAD and clear(path, lock.id):
        log_message(f"An earlier run of {key} was cut off: its rclone (process {lock.pid}) has ended for certain. "
                    f"Its lock was cleared ({path}), and the job runs now.")
        return True
    return False
