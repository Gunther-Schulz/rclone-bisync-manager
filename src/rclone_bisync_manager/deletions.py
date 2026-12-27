"""Did a bisync delete more than usual? Read from rclone's own listings, before and after the run.

A deletion below --max-delete is carried out without a word. That is right for ordinary work and wrong
for a drive that is only partly there, and only the user can tell which of the two it was."""

import glob
import hashlib
import json
import os
import re
import shutil

MANY = 50           # files; from here on a run is worth a notice in a job of any size
AT_LEAST = 3
DEFAULT_MAX_DELETE = 50     # per cent, rclone's own

_LINE = re.compile(r'^- +(-?\d+) (\S+) (\S+) (\S+) (".*")$')


LISTING_FILES = '.path[12].lst*'


def _shared_folder(options):
    """Where rclone keeps the listings of everything. (It takes no notice of --cache-dir here.)"""
    return str(options.get('workdir') or os.environ.get('RCLONE_WORKDIR') or os.path.join(
        os.environ.get('XDG_CACHE_HOME') or os.path.expanduser('~/.cache'), 'rclone', 'bisync'))


def listings_folder(local_path, remote_path, options):
    """rclone's --workdir for this pair of folders alone. In the shared folder the names of the listings would have to
    tell whose they are, and rclone writes some different names alike. It goes by the folders and not by the job's
    name, so that a renamed job finds its listing; and it lies in rclone's folder, so that the loss of the manager's
    own files leaves it."""
    pair = f"{os.path.abspath(local_path)}\n{remote_path.rstrip('/')}"
    name = hashlib.sha256(os.fsencode(pair)).hexdigest()[:24]
    return os.path.join(_shared_folder(options), 'rclone-bisync-manager', name)


def _copy_listings(files, folder):
    for f in sorted(files):     # .path2.lst after .path1.lst: by its time take_newer_listing sees whether all are there
        if not os.access(f, os.R_OK):
            continue            # another user's
        new = os.path.join(folder, 'copy.tmp')
        shutil.copy2(f, new)
        os.replace(new, os.path.join(folder, os.path.basename(f)))


def make_listings_folder(folder, options, take_over):
    """Make the folder when it is not there. `take_over`: the job was synced by a version that used the shared
    folder. All listings are copied then: rclone picks the job's own by its name, and tidy_listings drops the rest."""
    if os.path.isdir(folder):
        _take_newer_listing(folder, options)
        return
    new = folder + '.new'
    shutil.rmtree(new, ignore_errors=True)
    os.makedirs(new)
    if take_over:
        _copy_listings(glob.glob(os.path.join(glob.escape(_shared_folder(options)), '*' + LISTING_FILES)), new)
    os.rename(new, folder)


def _take_newer_listing(folder, options):
    """An older version of the manager, or rclone by hand, may have synced the folders since. Its listing lies in the
    shared folder under the same name. With the older one a file restored meanwhile would count as deleted."""
    own = max(_listings(folder, ('.path2.lst', '.path2.lst-err')), key=os.path.getmtime, default=None)
    if not own:
        return
    base = os.path.join(_shared_folder(options), os.path.basename(own).rpartition('.path2.lst')[0])
    theirs = base + '.path2.lst'
    if os.path.exists(theirs) and os.path.getmtime(theirs) > os.path.getmtime(own):
        _copy_listings([base + '.path1.lst', theirs], folder)


def _listings(folder, endings=('.path2.lst',)):
    return [f for ending in endings for f in glob.glob(os.path.join(glob.escape(folder), '*' + ending))]


def read_listing(path):
    """{name: (size, time)} of the files in a listing."""
    files = {}
    with open(path, encoding='utf-8', errors='replace') as f:
        for line in f:
            m = _LINE.match(line.rstrip('\n'))
            if m:
                try:
                    files[json.loads(m[5])] = (m[1], m[4])
                except ValueError:
                    pass    # a name with bytes JSON does not know; it is then missing before and after
    return files


def had_files(folder):
    """Were there files at the job's last run, by rclone's listing? None when there is no listing."""
    # After an abort rclone keeps the last good listing under the second name.
    found = _listings(folder, ('.path2.lst', '.path2.lst-err'))
    return any(read_listing(f) for f in found) if found else None


def tidy_listings(folder):
    """Right after a run that worked: keep only the listings it wrote, the newest. Others are from the shared folder,
    or from before the job got another folder or remote. Returns whether the job has files, None without a listing."""
    newest = max(_listings(folder), key=os.path.getmtime, default=None)
    if not newest:
        return None
    own = newest[:-len('.path2.lst')]
    for f in glob.glob(os.path.join(glob.escape(folder), '*' + LISTING_FILES)):
        if not f.startswith((own + '.path1.', own + '.path2.')):
            os.unlink(f)
    return bool(read_listing(newest))


def _stamp(path):
    s = os.stat(path)
    return s.st_ino, s.st_mtime_ns


class Watch:
    """Made before a bisync; `result()` after it. The listing the run has written anew is the job's own."""

    def __init__(self, folder, local_path, options):
        self.folder, self.local_path = folder, local_path
        self.earlier = {p: (_stamp(p), read_listing(p)) for p in _listings(self.folder)}
        self.gone_locally = {n for _, files in self.earlier.values() for n in files
                             if not os.path.lexists(os.path.join(local_path, n))}
        limit = options.get('max_delete')
        try:
            self.max_delete = min(int(limit), 100)
        except (TypeError, ValueError):
            self.max_delete = DEFAULT_MAX_DELETE

    def result(self):
        """(names deleted on the remote, names deleted locally) if together they are many, else None.
        A renamed or moved file is not a deleted one: the same size and time turn up under another name."""
        written = [p for p in _listings(self.folder)
                   if p in self.earlier and _stamp(p) != self.earlier[p][0]]
        if not written:
            return None
        path = max(written, key=os.path.getmtime)
        before, after = self.earlier[path][1], read_listing(path)
        new = {after[n] for n in after if n not in before}
        gone = sorted(n for n in before if n not in after and before[n] not in new)
        # Half of what max_delete lets pass is no ordinary day in a small job.
        if len(gone) < AT_LEAST or (len(gone) < MANY and len(gone) * 200 < self.max_delete * len(before)):
            return None
        return ([n for n in gone if n in self.gone_locally], [n for n in gone if n not in self.gone_locally])
