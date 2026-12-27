"""What a resync replaces is kept first.

For every file that differs a resync keeps one side's version and overwrites the other. rclone moves
the replaced LOCAL files into --backup-dir2. For the remote side its --backup-dir1 would need a remote
that can copy or move on the server, a place outside the job's folder (a job at the remote's root has
none) and the right to write there. So the remote's versions are copied down before the resync
instead, which every remote can do: only files that exist on both sides and differ.
"""

import filecmp
import json
import os
import re
import shutil
import tempfile
import unicodedata

from rclone_bisync_manager.config import crossing_filters
from rclone_bisync_manager.exceptions import SyncError

# Options that mean something else, or nothing, to `rclone copy` and `rclone lsjson`. What is left
# (backend options, bandwidth, retries ...) is passed on, so the remote is seen as bisync sees it.
NOT_FOR_COPY = {
    # known to bisync only
    'check-access', 'check-filename', 'check-sync', 'compare', 'conflict-loser', 'conflict-resolve',
    'conflict-suffix', 'create-empty-src-dirs', 'download-hash', 'force', 'ignore-listing-checksum',
    'max-delete-renames-aware', 'max-lock', 'no-cleanup', 'no-slow-hash', 'recover', 'remove-empty-dirs',
    'resilient', 'resync', 'resync-mode', 'slow-hash-sync-only', 'workdir', 'backup-dir1', 'backup-dir2',
    # would change what is copied, where to, or what the exit code says
    'backup-dir', 'suffix', 'suffix-keep-extension', 'compare-dest', 'copy-dest', 'dry-run', 'interactive',
    'ignore-existing', 'ignore-times', 'ignore-size', 'ignore-checksum', 'size-only', 'checksum', 'update',
    'max-delete', 'max-delete-size', 'delete-before', 'delete-during', 'delete-after', 'track-renames',
    'track-renames-strategy', 'max-transfer', 'max-duration', 'cutoff-mode', 'error-on-no-transfer',
    'no-update-dir-modtime', 'name-transform', 'no-check-dest', 'no-traverse', 'immutable', 'progress',
}
FILTERS = ('exclude', 'include', 'filter', 'files-from', 'min-size', 'max-size', 'min-age', 'max-age',
           'hash-filter', 'metadata-exclude', 'metadata-include', 'metadata-filter')
OK_CODES = (0, 9)
BAD_BYTE = "\ufffd"


def _name(key):
    return str(key).replace('_', '-')


def _is_filter(key):
    return _name(key).startswith(FILTERS) or _name(key) in ('ignore-case', 'max-depth')


def option_args(options):
    """rclone's command line for an option dict of the config (None = bare flag, list = repeated)."""
    args = []
    for key, value in options.items():
        flag = f"--{_name(key)}"
        if value is None or value is True:
            args.append(flag)
        elif value is False:
            continue
        elif isinstance(value, list):
            for item in value:
                args.extend([flag, str(item)])
        else:
            args.extend([flag, str(value)])
    return args


def list_files(path, options, filters_file, run):
    """Names of the files bisync would see under path. A folder that does not exist has none."""
    args = ['rclone', 'lsjson', path, '--recursive', '--files-only', '--no-modtime', '--no-mimetype']
    for key, value in options.items():
        if _name(key) == 'filters-file':
            # bisync's own name for it. It uses the last one: the global file, else the last spelling here.
            filters_file = filters_file or [v for k, v in options.items() if _name(k) == 'filters-file'][-1]
        elif _name(key) not in NOT_FOR_COPY:
            args += option_args({key: value})
    if filters_file:
        args += ['--filter-from', str(filters_file)]
    result = run(args)
    if result.returncode == 3:      # directory not found
        return []
    if result.returncode not in OK_CODES:
        raise SyncError(f"could not list {path} (rclone exit {result.returncode})")
    try:
        return [entry['Path'] for entry in json.loads(result.stdout or "[]")]
    except ValueError as e:
        raise SyncError(f"could not read rclone's list of {path} ({e})")


def hides_one_side(options):
    """Is there a filter that can hide a file on one side and show it on the other?"""
    return bool(crossing_filters(options))


def without_filters(options):
    return {k: v for k, v in options.items() if not _is_filter(k)}


def missing_from(names, others):
    others = {_same_name(n) for n in others}
    return [n for n in names if _same_name(n) not in others]


def save_hidden_local(names, local_path, folder):
    """Copy local files that a filter hides from rclone while the remote's file of that name is visible.
    A resync takes them for missing and writes over them, without its own backup."""
    saved = []
    for name in names:
        local, copy = os.path.join(local_path, name), os.path.join(folder, name)
        if os.path.isfile(local) and not os.path.islink(local):
            os.makedirs(os.path.dirname(copy), exist_ok=True)
            shutil.copy2(local, copy)
            saved.append(name)
    return saved


def drop_unneeded(names, local_path, folder):
    """Remove the copies of save_hidden_local whose file is still in place."""
    for name in names:
        local, copy = os.path.join(local_path, name), os.path.join(folder, name)
        if os.path.isfile(local) and filecmp.cmp(local, copy, shallow=False):
            os.unlink(copy)


def _same_name(name):
    # Some storages change the spelling of a name (accents, capitals) and rclone still pairs the files.
    return unicodedata.normalize('NFC', name).casefold()


def on_both_sides(remote_files, local_files):
    local = {_same_name(n) for n in local_files}
    return [n for n in remote_files if _same_name(n) in local]


def copy_down(remote_path, local_path, names, options, folder, earlier, run):
    """Copy the remote's version of each named file that differs from the local one into `folder`.

    `folder` outlives a failed resync: that may already have replaced some of the remote's files, and
    then it holds their only copy. The next attempt adds to it; what it would overwrite goes to `earlier`.
    """
    if not names:
        return
    if any("\n" in n or "\r" in n for n in names):
        raise SyncError("a file name contains a line break")
    kept = {k: v for k, v in without_filters(options).items() if _name(k) not in NOT_FOR_COPY}
    # A name in an old encoding comes out of the listing with a mark in place of the odd byte. rclone finds
    # no file of that name and says nothing, so such files are asked for by pattern.
    odd = [n for n in names if BAD_BYTE in n]
    plain = [n for n in names if BAD_BYTE not in n]
    for flag, lines in (('--files-from-raw', plain), ('--include-from', [_pattern(n) for n in odd])):
        if lines:
            _copy(flag, lines, remote_path, local_path, options, kept, folder, earlier, run)


def _pattern(name):
    """An rclone filter for just this name, with ? for what the listing could not show."""
    escaped = re.sub(r'([*?\[\]{}\\])', r'\\\1', name)
    return '/' + escaped.replace(BAD_BYTE, '?').replace(' ', '?')


def printable(name):
    return os.fsencode(name).decode('utf-8', 'replace')


def _copy(flag, lines, remote_path, local_path, options, kept, folder, earlier, run):
    with tempfile.NamedTemporaryFile('w', encoding='utf-8', suffix='.txt') as f:
        f.write("\n".join(lines) + "\n")
        f.flush()
        # Without --no-update-dir-modtime rclone wants to set the time of every subfolder, also of those it
        # did not make because nothing in them differs, and fails.
        args = ['rclone', 'copy', remote_path, folder, flag, f.name, '--no-update-dir-modtime',
                '--compare-dest', local_path, '--backup-dir', earlier] + option_args(kept)
        # Equal size and time count as equal here. Where the job compares checksums, a resync also
        # replaces files that differ in nothing else.
        compare = str({_name(k): v for k, v in options.items()}.get('compare') or '')
        by_checksum = 'checksum' in compare or any(_name(k) == 'checksum' for k in options)
        for extra in ([], ['--checksum']) if by_checksum else ([],):
            result = run(args + extra)
            if result.returncode not in OK_CODES:
                raise SyncError(f"the remote's versions could not be copied to {folder} "
                                f"(rclone exit {result.returncode})")


def files_in(folder):
    return sorted(os.path.relpath(os.path.join(root, name), folder)
                  for root, _dirs, names in os.walk(folder) for name in names)


def settle(folder, final, local_path):
    """After a resync that worked: drop the copies whose version won, move the others to `final`.
    Returns the names of the remote files that were replaced."""
    for name in files_in(folder):
        copy, local = os.path.join(folder, name), os.path.join(local_path, name)
        if os.path.isfile(local) and filecmp.cmp(copy, local, shallow=False):
            os.unlink(copy)
    for root, _dirs, _names in os.walk(folder, topdown=False):
        if not os.listdir(root):
            os.rmdir(root)
    if not os.path.isdir(folder):
        return []
    os.rename(folder, final)
    return files_in(final)
