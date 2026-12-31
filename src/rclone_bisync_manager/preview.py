"""What a run would delete, looked up before the user says yes to it, and once more before it happens."""

import math
import os
import subprocess
import uuid

from rclone_bisync_manager.config import options_for
from rclone_bisync_manager.deletions import listing_file, read_folders, read_listing
from rclone_bisync_manager.exceptions import SyncError
from rclone_bisync_manager.resync_backup import list_files

NAMES = 1000        # so many names at most go to the tray; the numbers are always the whole


class Missing:
    """The files of a job's last run that are gone now, here (on this computer) and there (the other side). Each
    side is held against its own list of then, letter by letter: Readme and readme can be two files."""

    def __init__(self, key, remote, local, options, now_here, now_there):
        path = listing_file(remote, local, options, ('.path2.lst', '.path2.lst-err'))
        if not path:
            raise SyncError(f"rclone has no record of the last run of {key}, so what is missing cannot be told")
        self.id, self.local = uuid.uuid4().hex, local
        try:
            here, there = list(read_listing(path)), list(read_listing(path.replace(".path2.lst", ".path1.lst")))
        except OSError as e:
            raise SyncError(f"rclone's record of the last run of {key} cannot be read ({e})")
        self.total = len(here)
        self.here, self.there = _gone(here, now_here), _gone(there, now_there)
        self.folders = read_folders(path)
        self._share = max(self._part(self.here, now_here), self._part(self.there, now_there))

    def _part(self, gone, now):
        # With create_empty_src_dirs rclone counts folders too. One that lost all its files is taken for gone.
        def parents(names):
            return {name[:i] for name in names for i, c in enumerate(name) if c == "/"}
        folders = len(self.folders & (parents(gone) - parents(now)))
        return (len(gone) + folders) / max(1, self.total + len(self.folders))

    def all_gone(self):
        """No file of the last run is left on a side: rclone refuses that run, whatever was approved."""
        return self.total > 0 and (len(self.there) == self.total or len(self.here) == self.total and not any(
            os.path.isdir(os.path.join(self.local, f)) for f in self.folders))      # folders that are left count for rclone

    def percent(self):
        """The smallest max_delete that lets these deletions pass."""
        return min(100, math.ceil(round(self._share * 100, 6)))

    def beyond(self, shown):
        """Files that are gone now and were not when the user was asked."""
        return _gone(self.here, shown.here) + _gone(self.there, shown.there)


def _gone(names, now):
    now = set(now)
    return [n for n in names if n not in now]


def both_sides(remote, local, options, run):
    """The names of the files here and there."""
    return list_files(local, options, run), list_files(remote, options, run)


def run_quietly(args, minutes=10):
    # Not execute_rclone_command: that one keeps track of the sync's own rclone, for the shutdown.
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=minutes * 60)
    except subprocess.TimeoutExpired:
        raise SyncError(f"rclone did not answer within {minutes} minutes")


def look(key, config, plan=None):
    """(which sides are empty, Missing or the reason why there is none) for a job of the loaded config. `plan` is
    given both lists of names."""
    job = config.sync_jobs[key]
    remote, local = f"{job.rclone_remote}:{job.remote}", os.path.join(config.local_base_path, job.local)
    options = options_for('bisync', config, job)
    here, there = both_sides(remote, local, options, run_quietly)
    if plan:
        plan(here, there)
    empty = {side for side, files in (("local", here), ("remote", there)) if not files}
    try:
        return empty, Missing(key, remote, local, options, here, there)
    except SyncError as e:
        return empty, str(e)


def missing_drive(path, fstab="/etc/fstab"):
    """The mount point above `path` that has no drive mounted, as far as this computer can tell: one in
    fstab, or a place where desktops mount drives. None when nothing says that a drive belongs there."""
    path = os.path.realpath(path)       # a link may lead to the drive
    above = [path]
    while above[-1] != os.path.dirname(above[-1]):
        above.append(os.path.dirname(above[-1]))
    try:
        with open(fstab, encoding="utf-8", errors="replace") as f:
            lines = [line.split() for line in f if not line.lstrip().startswith("#")]
        points = {os.path.realpath(p[1].replace("\\040", " ")) for p in lines if len(p) > 1 and p[1].startswith("/")}
    except OSError:
        points = set()
    drive = None        # the folder a drive would be mounted at by a desktop
    for place, depth in (("/run/media", 2), ("/media", 1)):
        inside = [f for f in above if f.startswith(place + "/")]
        if inside:
            drive = inside[max(0, len(inside) - depth)]
            break
    hidden = False      # /run, say, is a mount of its own on most systems: that says nothing about a drive below it
    for folder in above[:-1]:
        if os.path.ismount(folder):
            if not (drive and drive.startswith(folder + "/")):
                return None
            hidden = True
            break
        if folder in points:
            return folder
    # Seen only past such a mount, a folder with files in it is one that somebody uses as it is, not the empty place
    # of a drive: a desktop takes the folder away with the drive.
    if drive and hidden and _holds_something(drive):
        return None
    return drive


def _holds_something(folder):
    try:
        with os.scandir(folder) as entries:
            return any(e.name != "lost+found" for e in entries)
    except OSError:
        return False


def mounted_at(path):
    """The mount point whose drive `path` lies on (or would lie on)."""
    path = os.path.realpath(path)
    while not os.path.ismount(path):
        path = os.path.dirname(path)
    return path
