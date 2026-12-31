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
from collections import Counter

from rclone_bisync_manager.config import is_filter
from rclone_bisync_manager.env_helpers import in_force
from rclone_bisync_manager.exceptions import SyncError
from rclone_bisync_manager.reasons import cause, first_error

# Options that mean something else, or nothing, to `rclone copy` and `rclone lsjson`. What is left
# (backend options, bandwidth, retries ...) is passed on, so the remote is seen as bisync sees it.
NOT_FOR_COPY = {
    # known to bisync only
    'check_access', 'check_filename', 'check_sync', 'compare', 'conflict_loser', 'conflict_resolve',
    'conflict_suffix', 'create_empty_src_dirs', 'download_hash', 'force', 'ignore_listing_checksum',
    'max_delete_renames_aware', 'max_lock', 'no_cleanup', 'no_slow_hash', 'recover', 'remove_empty_dirs',
    'resilient', 'resync', 'resync_mode', 'slow_hash_sync_only', 'workdir', 'filters_file',
    'backup_dir1', 'backup_dir2',
    # would change what is copied, where to, or what the exit code says
    'backup_dir', 'suffix', 'suffix_keep_extension', 'compare_dest', 'copy_dest', 'dry_run', 'interactive',
    'ignore_existing', 'ignore_times', 'ignore_size', 'ignore_checksum', 'size_only', 'checksum', 'update',
    'max_delete', 'max_delete_size', 'delete_before', 'delete_during', 'delete_after', 'track_renames',
    'track_renames_strategy', 'max_transfer', 'max_duration', 'cutoff_mode', 'error_on_no_transfer',
    'no_update_dir_modtime', 'name_transform', 'no_check_dest', 'no_traverse', 'immutable', 'progress',
}
OK_CODES = (0, 9)
BAD_BYTE = "\ufffd"


def option_args(options):
    """rclone's command line for an option dict of the config (None = bare flag, list = repeated)."""
    args = []
    for key, value in options.items():
        flag = "--" + key.replace('_', '-')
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


def _not_listed(path, result):
    said = getattr(result, "stderr", "") or ""
    return f"{path} could not be looked at. {cause(said) or first_error(said)}"


def list_entries(path, options, run, more=()):
    """What `rclone lsjson` says about files, with their size and time."""
    result = run(['rclone', 'lsjson', path, '--recursive', '--files-only', '--no-mimetype', *more,
                  *option_args(_for_copy(options))])
    if result.returncode not in OK_CODES:
        raise SyncError(_not_listed(path, result))
    try:
        return json.loads(result.stdout or "[]")
    except ValueError as e:
        raise SyncError(f"could not read rclone's list of {path} ({e})")


def list_files(path, options, run):
    """Names of the files bisync would see under path. A folder that does not exist has none."""
    args = ['rclone', 'lsjson', path, '--recursive', '--files-only', '--no-modtime', '--no-mimetype']
    args += option_args(_for_copy(options))
    if options.get('filters_file'):     # bisync's own name for it
        args += ['--filter-from', str(options['filters_file'])]
    result = run(args)
    if result.returncode == 3:      # directory not found
        return []
    if result.returncode not in OK_CODES:
        raise SyncError(_not_listed(path, result))
    try:
        return [entry['Path'] for entry in json.loads(result.stdout or "[]")]
    except ValueError as e:
        raise SyncError(f"could not read rclone's list of {path} ({e})")


def _for_copy(options):
    return {k: v for k, v in options.items() if k not in NOT_FOR_COPY}


def without_filters(options):
    return {k: v for k, v in options.items() if not is_filter(k)}


def missing_from(names, others):
    others = {_same_name(n) for n in others}
    return [n for n in names if _same_name(n) not in others]


def hidden_here(remote_files, local_files, local_path):
    """Names of files of the remote whose file here a filter may hide from rclone."""
    names, seen = [], {}
    for n in dict.fromkeys(missing_from(remote_files, local_files)):
        names += _real_names(local_path, n, seen) if BAD_BYTE in n else [n]
    # A mark can stand for several names: one that rclone shows here, and another one that is hidden behind it.
    shown = Counter(n for n in local_files if BAD_BYTE in n)
    for n in {n for n in remote_files if n in shown}:
        real = _real_names(local_path, n, seen)
        if len(real) > shown[n]:
            names += real
    return list(dict.fromkeys(names))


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


def as_listed(name):
    """A name as rclone's JSON shows it: a mark in place of every byte that is no UTF-8."""
    out, rest = "", os.fsencode(name)
    while rest:
        try:
            return out + rest.decode()
        except UnicodeDecodeError as e:
            out, rest = out + rest[:e.start].decode() + BAD_BYTE, rest[e.start + 1:]
    return out


def _real_names(local_path, listed, seen):
    """The files here that `listed`, a name with marks in it, can stand for: more than one where only odd bytes differ.
    `seen` keeps the folders that were read."""
    found = [""]
    for part in listed.split("/"):
        step = []
        for folder in found:
            here = os.path.join(local_path, folder)
            if here not in seen:
                seen[here] = {}
                if os.path.isdir(here):         # one that cannot be read raises: nothing is replaced unseen
                    for n in os.listdir(here):
                        seen[here].setdefault(as_listed(n), []).append(n)
            step += [os.path.join(folder, n) for n in seen[here].get(part, ())]
        found = step
    return found


def drop_unneeded(names, local_path, folder):
    """Remove the copies of save_hidden_local whose file is still in place."""
    for name in names:
        local, copy = os.path.join(local_path, name), os.path.join(folder, name)
        if os.path.isfile(local) and os.path.isfile(copy) and filecmp.cmp(local, copy, shallow=False):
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
    kept = _for_copy(without_filters(options))
    # A name in an old encoding comes out of the listing with a mark in place of the odd byte. rclone finds
    # no file of that name and says nothing, so such files are asked for by pattern.
    if in_force(options, 'download_hash') or in_force(options, 'ignore_times'):
        # Such a resync replaces files that neither size, date nor a checksum of the remote tells apart. So they are
        # compared by their content, as the resync does, and all that is not proven equal is kept.
        equal = _equal(remote_path, local_path, [n for n in names if BAD_BYTE not in n], kept, run)
        names = [n for n in names if n not in equal]
        local_path = None
    odd = [n for n in names if BAD_BYTE in n]
    plain = [n for n in names if BAD_BYTE not in n]
    for flag, lines in (('--files-from-raw', plain), ('--include-from', [_pattern(n) for n in odd])):
        if lines:
            _copy(flag, lines, remote_path, local_path, options, kept, folder, earlier, run)


def _equal(remote_path, local_path, names, kept, run):
    with tempfile.TemporaryDirectory(prefix='rclone-bisync-equal-') as d:
        asked, same = os.path.join(d, 'names'), os.path.join(d, 'same')
        with open(asked, 'w', encoding='utf-8') as f:
            f.write("\n".join(names) + "\n")
        run(['rclone', 'check', remote_path, local_path, '--download', '--files-from-raw', asked, '--match', same] + option_args(kept))
        try:
            with open(same, encoding='utf-8', errors='replace') as f:
                return set(f.read().split("\n"))
        except FileNotFoundError:
            return set()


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
                '--backup-dir', earlier] + option_args(kept)
        args += ['--compare-dest', local_path] if local_path else ['--ignore-times']
        # A variable that makes this copy leave out more than the resync does is switched off for it: one copy too many
        # costs nothing, settle drops it.
        args += [f"--{name.replace('_', '-')}=false" for name in ('size_only', 'checksum', 'ignore_size', 'ignore_existing', 'update')
                 if name not in kept and in_force({}, name)]
        # Equal size and time count as equal here. Where the job compares checksums, a resync also
        # replaces files that differ in nothing else.
        compare = str(in_force(options, 'compare') or '')
        by_checksum = local_path and ('checksum' in compare or in_force(options, 'checksum'))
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
