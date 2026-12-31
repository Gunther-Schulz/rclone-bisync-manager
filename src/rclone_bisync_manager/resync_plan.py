"""What a resync would do, file by file, asked of rclone itself (a dry run with a folder of its own for the listings), so
that the user can be told before the yes. Nothing in here has a say in a resync."""

import json
import os
import re
import tempfile
from datetime import datetime

from rclone_bisync_manager.exceptions import SyncError
from rclone_bisync_manager.reasons import cause, first_error, plain
from rclone_bisync_manager.resync_backup import list_entries, option_args, printable, without_filters, _for_copy, _same_name

NAMES = 1000        # so many names at most go to the window; the numbers are always the whole
SIDES = {"1": "remote", "2": "local"}
WINNERS = ("newer", "older", "larger", "smaller", "path1", "path2")
_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_TO = re.compile(r"- Path[12]\s+Resync is copying files to\s+- Path([12])\s*$")
_COPY = re.compile(r"(?:NOTICE|INFO)\s*: (.*): Skipped copy as --dry-run is set")
# How much rclone says is set here, so that its answer can be read; and nothing is to be sent anywhere. Without check_access:
# where the file of it is missing, rclone would name no file at all.
_NOT_HERE = {"check_access", "dry_run", "force", "workdir", "log_level", "quiet", "verbose", "use_json_log", "resync", "resync_mode", "color",
             "stats", "progress", "interactive", "syslog", "syslog_facility", "log_systemd", "log_format", "log_file", "stats_one_line", "backup_dir1", "backup_dir2"}


def make(remote, local, options, here, there, run, default_mode):
    """`here`, `there`: the names on this computer and on the other side. Raises SyncError."""
    if not here or not there:       # nothing can differ; and rclone breaks off at a folder that is not there
        local, remote = sorted(map(printable, there)), sorted(map(printable, here))
        return {"mode": str(options.get("resync_mode") or default_mode), "by": None, "no_date": None, "differ": [], "differ_count": 0,
                "to_local": local[:NAMES], "to_local_count": len(local), "to_remote": remote[:NAMES], "to_remote_count": len(remote)}
    wanted = str(options.get("resync_mode") or default_mode)
    asked = wanted if wanted not in ("path1", "path2", "none") else default_mode
    with tempfile.TemporaryDirectory(prefix="rclone-bisync-look-") as folder:
        result = run(["rclone", "bisync", remote, local, "--resync", "--dry-run", "--workdir", folder, "--resync-mode", asked,
                      "--log-level", "INFO", "--color", "NEVER", "--stats", "0", "--check-access=false",     # also against RCLONE_CHECK_ACCESS
                      *option_args({k: v for k, v in options.items() if k not in _NOT_HERE})])
    said = _ANSI.sub("", (result.stderr or "") + (result.stdout or ""))
    if result.returncode not in (0, 9):
        raise SyncError(f"rclone could not say what it would do. {plain(cause(said) or first_error(said))}")
    if "Resync is copying files to" not in said:
        raise SyncError("rclone did not say what it would do")
    copies = read(said)
    ignored = re.search(r"ignoring --resync-mode \S+ as (.*)", said)
    # Where rclone cannot go by the date it takes Path1, whatever was asked for.
    why_no_date = None if not ignored else "times" if "support" in ignored[1] else "compare"
    has = {"local": {_same_name(n) for n in here}, "remote": {_same_name(n) for n in there}}
    alone = {side: [n for n in names if _same_name(n) not in has[side]] for side, names in copies.items()}
    loses = {n: side for side, names in copies.items() for n in names if _same_name(n) in has[side]}
    mode = "path1" if why_no_date and wanted == asked else wanted
    decided = {"path1": "local", "path2": "remote"}.get(mode)
    names = sorted(loses)
    times = _versions(remote, local, names[:NAMES], options, run)
    return {"mode": mode, "by": None if why_no_date else asked, "no_date": why_no_date,
            "to_local": sorted(map(printable, alone["local"]))[:NAMES], "to_local_count": len(alone["local"]),
            "to_remote": sorted(map(printable, alone["remote"]))[:NAMES], "to_remote_count": len(alone["remote"]),
            "differ": [{"name": printable(n), "loses": decided or loses[n], "loses_by": loses[n], **times.get(n, {})}
                       for n in names[:NAMES]],
            "differ_count": len(names)}


def keeps_dates(remote, options, run):
    """False if this remote keeps no file times (rclone calls that a precision of 100 years), None if rclone cannot say."""
    result = run(["rclone", "backend", "features", remote, *option_args(_for_copy(without_filters(options)))])
    try:
        return json.loads(result.stdout)["Precision"] < 100 * 365 * 24 * 3600 * 10 ** 9
    except (ValueError, KeyError, TypeError):
        return None


def read(said):
    """{side: names of the files that would be copied to it}"""
    found, side = {"local": [], "remote": []}, None
    for line in said.splitlines():
        to = _TO.search(line)
        if to:
            side = SIDES[to[1]]
        elif side:
            copy = _COPY.search(line)
            if copy:
                found[side].append(copy[1])
    return found


def _versions(remote, local, names, options, run):
    """{name: {"local": [size, time], "remote": [size, time]}}, as far as it can be told."""
    if not names:
        return {}
    found = {}
    for n in names:
        try:
            s = os.stat(os.path.join(local, n))
            found[n] = {"local": [s.st_size, datetime.fromtimestamp(s.st_mtime).isoformat(timespec="seconds")]}
        except (OSError, ValueError):
            found[n] = {}
    if any("\n" in n or "\r" in n for n in names):
        return found
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", errors="replace", suffix=".txt") as f:
        f.write("\n".join(names) + "\n")
        f.flush()
        try:
            entries = list_entries(remote, {k: v for k, v in options.items() if k in ("modify_window", "metadata")}, run,
                                 more=["--files-from-raw", f.name])
        except SyncError:
            return found
    by_name = {_same_name(e["Path"]): e for e in entries}
    for n in names:
        e = by_name.get(_same_name(n))
        if e:
            try:
                at = datetime.fromisoformat(re.sub(r"\.\d+", "", e["ModTime"]).replace("Z", "+00:00"))
                found[n]["remote"] = [e["Size"], at.astimezone().replace(tzinfo=None).isoformat(timespec="seconds")]
            except (KeyError, ValueError):
                pass
    return found
