"""Did a bisync delete more than usual? Read from rclone's own listings, before and after the run.

A deletion below --max-delete is carried out without a word. That is right for ordinary work and wrong
for a drive that is only partly there, and only the user can tell which of the two it was."""

import glob
import json
import os
import re

MANY = 50           # files; from here on a run is worth a notice in a job of any size
AT_LEAST = 3
DEFAULT_MAX_DELETE = 50     # per cent, rclone's own

_LINE = re.compile(r'^- +(-?\d+) (\S+) (\S+) (\S+) (".*")$')


def _plain(text):
    return re.sub(r'[^A-Za-z0-9]+', '_', text).strip('_')


def listing_file(remote_path, local_path, options, endings=('.path2.lst',)):
    """rclone's listing of the job's last run, or None. It is named after both paths. Two jobs can share a
    local folder, so the remote's part must fit too: `remote:path` as in the config, or, where the remote is
    an alias of something else, a name that at least ends with the path."""
    options = {str(k).replace('_', '-'): v for k, v in options.items()}
    cache = options.get('cache-dir') or os.environ.get('RCLONE_CACHE_DIR') or os.path.join(
        os.environ.get('XDG_CACHE_HOME') or os.path.expanduser('~/.cache'), 'rclone')
    folder = options.get('workdir') or os.path.join(cache, 'bisync')
    remote, _, path = remote_path.partition(':')
    found, exact = [], []
    for f in [f for ending in endings for f in glob.glob(os.path.join(glob.escape(str(folder)), '*..*' + ending))
             if _plain(os.path.basename(f)[:-len(ending)].split('..', 1)[1]) == _plain(os.path.abspath(local_path))]:
        first = _plain(re.sub(r'\{[^}]*\}', '', os.path.basename(f).split('..', 1)[0]))
        if first == _plain(remote_path):
            exact.append(f)
        elif not f"{first}_".startswith(_plain(remote) + '_') and f"_{first}".endswith(f"_{_plain(path)}"):
            found.append(f)
    return max(exact or found, key=os.path.getmtime, default=None)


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


def had_files(remote_path, local_path, options):
    """Were there files at the job's last run, by rclone's listing? None when there is no listing."""
    # After an abort rclone keeps the last good listing under the second name.
    path = listing_file(remote_path, local_path, options, ('.path2.lst', '.path2.lst-err'))
    return bool(read_listing(path)) if path else None


class Watch:
    """Made before a bisync; `result()` after it."""

    def __init__(self, remote_path, local_path, options):
        self.path = listing_file(remote_path, local_path, options)
        self.before = read_listing(self.path) if self.path else {}
        self.gone_locally = {n for n in self.before if not os.path.lexists(os.path.join(local_path, n))}
        limit = {str(k).replace('_', '-'): v for k, v in options.items()}.get('max-delete')
        try:
            self.max_delete = min(int(limit), 100)
        except (TypeError, ValueError):
            self.max_delete = DEFAULT_MAX_DELETE

    def result(self):
        """(names deleted on the remote, names deleted locally) if together they are many, else None.
        A renamed or moved file is not a deleted one: the same size and time turn up under another name."""
        if not self.path or not os.path.exists(self.path):
            return None
        after = read_listing(self.path)
        new = {after[n] for n in after if n not in self.before}
        gone = sorted(n for n in self.before if n not in after and self.before[n] not in new)
        # Half of what max_delete lets pass is no ordinary day in a small job.
        if len(gone) < AT_LEAST or (len(gone) < MANY and len(gone) * 200 < self.max_delete * len(self.before)):
            return None
        return ([n for n in gone if n in self.gone_locally], [n for n in gone if n not in self.gone_locally])
