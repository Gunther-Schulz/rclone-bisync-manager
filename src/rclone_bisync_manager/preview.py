"""What a run would delete, looked up before the user says yes to it, and once more before it happens."""

import math
import os
import subprocess
import uuid

from rclone_bisync_manager.config import options_for
from rclone_bisync_manager.deletions import listing_file, read_folders, read_listing
from rclone_bisync_manager.exceptions import SyncError
from rclone_bisync_manager.resync_backup import list_files, missing_from

NAMES = 1000        # so many names at most go to the tray; the numbers are always the whole


class Missing:
    """The files of a job's last run that are gone now, here (on this computer) and there (the other side)."""

    def __init__(self, key, remote, local, options, run):
        path = listing_file(remote, local, options, ('.path2.lst', '.path2.lst-err'))
        if not path:
            raise SyncError(f"rclone has no record of the last run of {key}, so what is missing cannot be told")
        self.id = uuid.uuid4().hex
        before = list(read_listing(path))
        now_here, now_there = list_files(local, options, run), list_files(remote, options, run)
        self.total = len(before)
        self.here, self.there = missing_from(before, now_here), missing_from(before, now_there)
        self.folders = read_folders(path)
        self._share = max(self._part(self.here, now_here), self._part(self.there, now_there))

    def _part(self, gone, now):
        # With create_empty_src_dirs rclone counts folders too. One that lost all its files is taken for gone.
        def parents(names):
            return {name[:i] for name in names for i, c in enumerate(name) if c == "/"}
        folders = len(self.folders & (parents(gone) - parents(now)))
        return (len(gone) + folders) / max(1, self.total + len(self.folders))

    def percent(self):
        """The smallest max_delete that lets these deletions pass."""
        return min(100, math.ceil(round(self._share * 100, 6)))

    def beyond(self, shown):
        """Files that are gone now and were not when the user was asked."""
        return missing_from(self.here, shown.here) + missing_from(self.there, shown.there)


def run_quietly(args):
    # Not execute_rclone_command: that one keeps track of the sync's own rclone, for the shutdown.
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=600)
    except subprocess.TimeoutExpired:
        raise SyncError("rclone did not answer within 10 minutes")


def look(key, config):
    """Missing for a job of the loaded config."""
    job = config.sync_jobs[key]
    return Missing(key, f"{job.rclone_remote}:{job.remote}", os.path.join(config.local_base_path, job.local),
                   options_for('bisync', config, job), run_quietly)


def missing_drive(path, fstab="/etc/fstab"):
    """The mount point above `path` that has no drive mounted, as far as this computer can tell: one in
    fstab, or a place where desktops mount drives. None when nothing says that a drive belongs there."""
    path = os.path.normpath(path)
    above = [path]
    while above[-1] != os.path.dirname(above[-1]):
        above.append(os.path.dirname(above[-1]))
    try:
        with open(fstab, encoding="utf-8", errors="replace") as f:
            lines = [line.split() for line in f if not line.lstrip().startswith("#")]
        points = {os.path.normpath(p[1].replace("\\040", " ")) for p in lines if len(p) > 1 and p[1].startswith("/")}
    except OSError:
        points = set()
    for folder in above[:-1]:
        if os.path.ismount(folder):
            return None
        if folder in points:
            return folder
    for place, depth in (("/run/media", 2), ("/media", 1)):
        inside = [f for f in above if f.startswith(place + "/")]
        if inside:
            return inside[max(0, len(inside) - depth)]
    return None


def mounted_at(path):
    """The mount point whose drive `path` lies on (or would lie on)."""
    path = os.path.realpath(path)
    while not os.path.ismount(path):
        path = os.path.dirname(path)
    return path
