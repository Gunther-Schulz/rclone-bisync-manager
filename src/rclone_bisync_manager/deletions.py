"""Did a bisync delete more than usual? Read from rclone's own listings, before and after the run.

A deletion below --max-delete is carried out without a word. That is right for ordinary work and wrong
for a drive that is only partly there, and only the user can tell which of the two it was."""

import glob
import json
import os
import re
import unicodedata
from datetime import datetime

from rclone_bisync_manager.env_helpers import in_force

MANY = 50           # files; from here on a run is worth a notice in a job of any size
AT_LEAST = 3
DEFAULT_MAX_DELETE = 50     # per cent, rclone's own

_LINE = re.compile(r'^- +(-?\d+) (\S+) (\S+) (\S+) (".*")$')


def _plain(text):
    """A path as rclone writes it into the name of a listing (bilib.CanonicalPath): only these characters
    become _, everything else stays. A looser rule takes one job for another."""
    text = re.sub(r'\{[^}]*\}', '', unicodedata.normalize('NFC', text))      # rclone's mark for changed options
    return re.sub(r'[\s\\/:?*]', '_', text.strip('/\\'))


def listings_folder(options):
    cache = options.get('cache_dir') or os.environ.get('RCLONE_CACHE_DIR') or os.path.join(
        os.environ.get('XDG_CACHE_HOME') or os.path.expanduser('~/.cache'), 'rclone')
    return str(options.get('workdir') or os.environ.get('RCLONE_WORKDIR') or os.path.join(cache, 'bisync'))


def same_listing_name(path, other):
    """Does rclone write both paths the same way into the name of a listing?"""
    return _plain(path) == _plain(other)


def _listings(local_path, options, endings=('.path2.lst',)):
    """rclone's listings of all jobs with this local folder: {file: the remote's part of its name}."""
    local = _plain(os.path.abspath(local_path))
    # With an option for local folders (copy_links, one_file_system, local_...) rclone writes `local:/path`.
    ends = ('..' + local, '..local__' + local)
    return {f: name[:-len(end)] for ending in endings
            for f in glob.glob(os.path.join(glob.escape(listings_folder(options)), '*..*' + ending))
            for name in [_plain(os.path.basename(f)[:-len(ending)])] for end in ends if name.endswith(end)}


def listing_file(remote_path, local_path, options, endings=('.path2.lst',), exact_only=False):
    """The listing of a job's last run, or None, when it is not known what ran last. Another job can have the
    same local folder, so the remote's part must fit too: `remote:path` as in the config, or, since the
    remote can be an alias of something else, a name that at least ends with the path."""
    path = _plain(remote_path.partition(':')[2])
    found = _listings(local_path, options, endings)
    exact = [f for f, first in found.items() if first == _plain(remote_path)]
    similar = [] if exact_only else [f for f, first in found.items() if not path or f"_{first}".endswith(f"_{path}")]
    return max(exact or similar, key=os.path.getmtime, default=None)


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


def read_folders(path):
    """Names of the folders in a listing; rclone lists them only with create_empty_src_dirs."""
    folders = set()
    with open(path, encoding='utf-8', errors='replace') as f:
        for line in f:
            m = _LINE.match('-' + line.rstrip('\n')[1:]) if line.startswith('d') else None
            if m:
                try:
                    folders.add(json.loads(m[5]))
                except ValueError:
                    pass
    return folders


def coarse_times(remote_path, local_path, options):
    """"1s" or "1ms" where rclone's listing holds the times of the files here only as exactly as the remote keeps them, else None.
    So it is after a resync that took the remote's times. rclone then takes files that nobody touched for changed: it stops
    with "all files were changed", or a file deleted on the other side comes back. Told of it (--modify-window) it does neither."""
    if options.get('modify_window') or os.environ.get('RCLONE_MODIFY_WINDOW') or 'modtime' not in str(in_force(options, 'compare') or 'modtime'):
        return None
    path, found = listing_file(remote_path, local_path, options, ('.path2.lst', '.path2.lst-err')), []
    fine = False
    for name, (size, at) in (read_listing(path) if path else {}).items():
        if at[23:] != "000000+0000":        # finer than a thousandth: nothing was cut off
            fine = True
            continue
        try:
            s = os.stat(os.path.join(local_path, name))
            off = abs(s.st_mtime_ns - int(datetime.fromisoformat(at[:19] + "+00:00").timestamp()) * 10**9 - int(at[20:23]) * 10**6)
        except (OSError, ValueError):
            continue
        if off and str(s.st_size) == size:
            if at[20:23] == "000" and off < 10**9:
                found.append("1s")
            elif off < 10**6:
                found.append("1ms")
    if len(found) == 1 and fine:
        return None     # one file among others that are exact: changed within the second it had
    return max(found, key=len, default=None) and ("1s" if "1s" in found else "1ms")


def had_files(remote_path, local_path, options, exact_only=False):
    """Were there files at the job's last run, by rclone's listing? None when there is no listing."""
    # After an abort rclone keeps the last good listing under the second name.
    path = listing_file(remote_path, local_path, options, ('.path2.lst', '.path2.lst-err'), exact_only)
    return bool(read_listing(path)) if path else None


def has_files_now(local_path, options):
    """The same right after a run that worked: its listing is the newest one, whatever the remote is called."""
    path = max(_listings(local_path, options), key=os.path.getmtime, default=None)
    return bool(read_listing(path)) if path else None


def _stamp(path):
    s = os.stat(path)
    return s.st_ino, s.st_mtime_ns


class Watch:
    """Made before a bisync; `result()` after it. The listing the run has written anew is the job's own."""

    def __init__(self, local_path, options):
        self.local_path, self.options = local_path, options
        self.earlier = {p: (_stamp(p), read_listing(p)) for p in _listings(local_path, options)}
        self.gone_locally = {n for _, files in self.earlier.values() for n in files
                             if not os.path.lexists(os.path.join(local_path, n))}
        limit = options.get('max_delete')
        try:
            self.max_delete = min(int(limit), 100)
        except (TypeError, ValueError):
            self.max_delete = DEFAULT_MAX_DELETE
        # What rclone puts behind the name where both sides had changed a file and both versions are kept.
        self.suffixes = tuple(x.strip(" .") for x in str(options.get('conflict_suffix') or 'conflict').split(","))

    def result(self):
        """(names deleted on the remote, names deleted locally) if together they are many, else None.
        A renamed or moved file is not a deleted one: the same size and time turn up under another name."""
        written = [p for p in _listings(self.local_path, self.options)
                   if p in self.earlier and _stamp(p) != self.earlier[p][0]]
        if not written:
            return None
        path = max(written, key=os.path.getmtime)
        before, after = self.earlier[path][1], read_listing(path)
        new = {after[n] for n in after if n not in before}
        twice = {n[:m.start()] for n in after if n not in before for m in [re.search(r"\.+(%s)\d+$" % "|".join(map(re.escape, self.suffixes)), n)] if m}
        gone = sorted(n for n in before if n not in after and before[n] not in new and n not in twice)
        # Half of what max_delete lets pass is no ordinary day in a small job.
        if len(gone) < AT_LEAST or (len(gone) < MANY and len(gone) * 200 < self.max_delete * len(before)):
            return None
        return ([n for n in gone if n in self.gone_locally], [n for n in gone if n not in self.gone_locally])
