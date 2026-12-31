"""What the Log page says about the kept runs (runs.py): the list, one run in words, the search for a file, and the
text for somebody else."""

import os
import re
import unicodedata
from dataclasses import dataclass, field

from rclone_bisync_manager import runs, tray_text
from rclone_bisync_manager.back_folders import folder_of, maybe_group, rows
from rclone_bisync_manager.resync_backup import BAD_BYTE
from rclone_bisync_manager import status_protocol as sp

HITS = 300


@dataclass
class Row:
    state: str          # as in tray_text: ok, bad, wait, run; "" for what is only counted
    text: str
    path: str = ""      # the kept run, or the folder of a running one
    name: str = ""      # the file that was looked for
    when: str = ""      # to sort by


class Kept:
    """The kept runs on disk. A file does not change under its name but where runs are only counted, so what was
    read once is not read again."""

    def __init__(self):
        self.seen = {}

    def of(self, keys):
        """[(path, run)] of these jobs, the newest first."""
        found = {}
        for key in keys:
            for path in runs.files(runs.folder(key)):
                try:
                    stamp = os.stat(path).st_mtime_ns
                except OSError:
                    continue
                run = self.seen[path][1] if path in self.seen and self.seen[path][0] == stamp else runs.read(path)
                if run:
                    found[path] = (stamp, run)
        self.seen.update(found)
        return sorted(((p, r) for p, (_, r) in found.items()), key=lambda x: x[1].get("ended") or "", reverse=True)


def progress(p):
    """What a running sync is doing, as far as rclone has said so."""
    if not p:
        return ""
    if p.get("copied") or p.get("queued"):
        return f"copying {min(p['copied'] + 1, p['queued'])} of {p['queued']}" if p.get("queued") else \
            f"copied {tray_text.files(p['copied'])} so far"
    if p.get("copying"):        # rclone names a file when it is over
        return "copying"
    return f"comparing, {p['listed']:,} files and folders looked at" if p.get("listed") else "comparing both sides"


def _pairs(run):
    """The files that were changed on both sides: [[(name, side), ...]], both versions of a file together. rclone
    tells them apart by the number at the end of the name; where one version won, only the other is renamed."""
    found = {}
    for what, side, name in run.get("changes") or ():
        if what == "conflict":
            found.setdefault(re.sub(r"\d+$", "", name), []).append((name, side))
    return list(found.values())


def _numbers(run):
    """{(what, side): how many}, also of those whose names were not kept."""
    if run.get("counts"):
        found = {tuple(k.split()): n for k, n in run["counts"].items()}
    else:
        found = {}
        for what, side, _ in run.get("changes") or ():
            found[what, side] = found.get((what, side), 0) + 1
    twice = _kept_twice(run)
    for what, side, name in run.get("changes") or ():
        if what == "new" and name in twice:     # told as a conflict already
            found[what, side] -= 1
    return {k: n for k, n in found.items() if n > 0}


def _kept_twice(run):
    return {name for what, _, name in run.get("changes") or () if what == "conflict"}


def _done(run):
    """3 copied, 1 deleted"""
    counts = {"new": 0, "replaced": 0, "deleted": 0, "conflict": 0}
    for (what, _), n in _numbers(run).items():
        counts[what] += n
    if counts["conflict"] and run.get("count", 0) <= len(run.get("changes") or ()):
        counts["conflict"] = len(_pairs(run))
    words = [f"{counts[w]:,} {t}" for w, t in (("new", "copied"), ("replaced", "updated"), ("deleted", "deleted"),
                                             ("conflict", "changed on both sides, both versions kept")) if counts[w]]
    return ", ".join(words) or "nothing to do"


def trouble(run):
    """(title, text) of a failed run, in the words of the Jobs page."""
    job = {sp.SYNC_STATUS: "FAILED", sp.JOB_ERROR: run.get("error"), sp.LOCAL: run.get("local"), sp.REMOTE: run.get("remote")}
    view = tray_text.job_view(run["job"], job, {})
    view.text = view.text.replace("Both buttons show the names first and ask.", "The buttons for that are on the Jobs page.")
    return view.title, view.text if run.get("error") else "The reason was not written down. rclone's words below may tell."


def row(path, run, now=None, with_job=True):
    at = tray_text.when(run.get("ended"), now)
    name = f"{tray_text.shorten(run['job'])}: " if with_job else ""
    if run["result"] == "quiet":
        n, since = run.get("times", 1), tray_text.when(run.get("started"), now)
        if run.get("dry"):
            return Row("", f"{at}  {name}" + ("Dry run" if n == 1 else f"{n} dry runs since {since}") + ", nothing was changed", path, when=run.get("ended") or "")
        return Row("", f"{at}  {name}" + ("1 run, nothing to do" if n == 1 else f"{n} runs since {since}, nothing to do"),
                   path, when=run.get("ended") or "")
    if run["result"] == "failed":
        text = trouble(run)[0] + (f" ({run['times']} times since {tray_text.when(run['first'], now)})" if run.get("times", 1) > 1 else "")
    elif run.get("unwritten"):
        text = "Resync: not written down when it ran; the files that came back are kept"
    elif run["result"] == "cut":
        text = "Cut off: the program ended in the middle of it"
    elif run["result"] == "stopped":
        text = "Stopped together with the daemon"
    else:
        text = ("Dry run, nothing was changed" if run.get("dry") else
                ("Resync: " if run.get("kind") == "resync" else "") + _done(run))
    state = {"failed": "bad", "cut": "wait", "stopped": "wait"}.get(run["result"], "ok")
    return Row(state, f"{at}  {name}{text}", path, when=run.get("ended") or "")


def place(run, side):
    return "this computer" if side == "local" else str(run.get("remote"))


def said(run, what, side, name):
    """One change in words. The side is where it happened."""
    here, other = place(run, side), place(run, "remote" if side == "local" else "local")
    return {"new": f"copied to {here}", "replaced": f"updated on {here} with the version of {other}",
            "deleted": f"deleted on {here}, because it was gone on {other}",
            "conflict": f"changed on both sides; the version of {here} was kept under this name"}[what]


def changes(run):
    """The changes in blocks, one per kind and side."""
    names, twice = {}, _kept_twice(run)
    for what, side, name in run.get("changes") or ():
        if what != "new" or name not in twice:
            names.setdefault((what, side), []).append(name)
    order = ("conflict", "deleted", "replaced", "new")
    lines = []
    pairs = _pairs(run)
    if pairs:
        lines += [f"{tray_text.files(len(pairs))} changed on both sides since the last sync. Both versions are kept, on "
                  f"both sides:",
                  *(f"    {name}   (the version of {place(run, side)}{'; the other one kept the old name' if len(pair) == 1 else ''})" for pair in pairs for name, side in sorted(pair)), ""]
    for (what, side), n in sorted(_numbers(run).items(), key=lambda x: order.index(x[0][0])):
        if what == "conflict" and pairs:
            continue
        some = names.get((what, side), [])
        lines += [f"{tray_text.files(n)} {said(run, what, side, '').replace('it was gone', 'it was gone' if n == 1 else 'they were gone')}:", *(f"    {x}" for x in some),
                  *([f"    … and {n - len(some):,} more, whose names are not kept"] if n > len(some) else []), ""]
    return lines


def links_left_out(run):
    links = run.get("links") or []
    n = "1 link" if len(links) == 1 else f"{len(links)} links" if len(links) < 100 else "100 links or more"
    return [f"Left out: {n} ({', '.join(links[:5])}{' …' if len(links) > 5 else ''}). rclone does not copy links to files or folders. With copy_links: true "
            f"in the rclone_options it copies what they lead to."] if links else []


def is_error(line):
    return bool(re.search(r"\b(ERROR|CRITICAL)\s*:|Failed to bisync", line))


def words(text):
    return [("✖ " if is_error(line) else "   ") + line for line in text.splitlines()]


def describe(run, now=None, names=True):
    """One run, the reason first. `names`: each file that came back, or only its folder's line."""
    since, until = tray_text.when(run.get("started"), now), tray_text.when(run.get("ended"), now)
    if run["result"] == "quiet":
        n = run.get("times", 1)
        if run.get("dry"):
            return f"{run['job']}: {'one dry run' if n == 1 else f'{n} dry runs'} from {since} to {until}. Nothing was changed."
        return (f"{run['job']}: {'one run' if n == 1 else f'{n} runs'} from {since} to {until}. Both sides were the "
                f"same, so nothing was copied or deleted." + "".join(f"\n\n{x}" for x in links_left_out(run))
                + ("" if run.get("named", True) else f"\n\n{_UNNAMED}"))
    lines = [f"{run['job']}, {'resync' if run.get('kind') == 'resync' else 'sync'} from {since} to {until}",
             f"{run.get('local')}  ↔  {run.get('remote')}", ""]
    if run["result"] == "failed":
        title, text = trouble(run)
        lines += [title.upper(), text, ""]
        if run.get("times", 1) > 1:
            lines += [f"The same happened {run['times']} times since {tray_text.when(run['first'], now)}.", ""]
    elif run.get("unwritten"):
        lines += ["NOT WRITTEN DOWN WHOLE", "This resync was not written down when it ran: the program was ended, or the state folder could not be "
                  "written. Only the files that came back are known.", ""]
    elif run["result"] == "cut":
        lines += ["CUT OFF", "The program or the computer ended in the middle of this run. No file is lost by that. "
                  "The next run goes on, if need be with a resync.", ""]
    elif run["result"] == "stopped":
        lines += ["STOPPED", "The daemon was stopped during this run. The job goes on at its next run.", ""]
    elif run.get("dry"):
        lines += ["Dry run: nothing was changed. rclone's words below say what it would have done.", ""]
    about = run.get("resync")
    if about and run["result"] != "failed":
        lines += [*_resync_lines(run, about), ""]
    if (about or {}).get("back"):
        lines += _back_lines(run, about["back"], names)
    found = changes(run)
    if found:
        lines += (["What was done before it ended:", ""] if run["result"] != "ok" else []) + found
    elif not run.get("named", True):
        lines += [_UNNAMED, ""]
    elif run["result"] == "ok" and not run.get("dry"):
        lines += ["Nothing had to be copied or deleted.", ""]
    lines += [x for line in links_left_out(run) for x in (line, "")]
    if run.get("words"):
        lines += ["— What rclone said (errors are marked with ✖) —",
                  f"(Path1 is {run.get('remote')}, Path2 is this computer. Not needed where the words above are enough.)", "", *words(run["words"])]
    return "\n".join(lines)


def _resync_lines(run, about):
    why, mode = about.get("why"), str(about.get("mode"))
    if why == "first":
        return []
    winner = tray_text._BY.get(mode) or {"path1": f"the version on {run.get('remote')}", "path2": "the version on this computer"}.get(mode, mode)
    date = f" (where a side keeps no dates: the version on {run.get('remote')})" if mode in ("newer", "older") else ""
    return ["Why a resync: " + ("you asked for it." if why == "asked" else tray_text.WHY.get(why, "it was owed.")),
            f"Where a file differed, {winner} stayed{date}. A file that was on one side only was copied to the other, also one that "
            f"had been deleted or renamed.",
            *(f"The replaced versions are in {p}" for p in about.get("kept") or ())]


def _by_folder(group):
    """[(folder, count, changed, its entries)], the job's own folder ("") first; and how many of the group are in no line."""
    lines = rows(group)
    names = {r[0]: [] for r in lines}
    for e in group["names"]:
        names.get(folder_of(e[0], names), []).append(e)
    return [(folder, n, changed, names[folder]) for folder, n, changed in lines], group["count"] - sum(r[1] for r in lines)


def _line(folder, n):
    return f"{tray_text.files(n)} in {folder}" if folder else f"{tray_text.files(n)} directly in the job's folder"


def _back_heading(run, group):
    n = group["count"]
    return (f"{tray_text.files(n)} had been missing on {place(run, group['side'])} since the sync of {tray_text.when(group['since'])}, and "
            f"{'is' if n == 1 else 'are'} back")


def _back_groups(run, back):
    """(heading, group, side) of each list of names that came back, or may have."""
    found = [(_back_heading(run, g), g, g["side"]) for g in back.get("groups") or ()]
    n = back.get("maybe_count")
    if n:
        found.append((f"{tray_text.files(n)} may have come back in a resync that was cut off", maybe_group(back), "local"))
    return found


def back_tree(run):
    """What the Log page shows above a resync's words: [(heading, [(line, folder to open or None, [names])])]."""
    back = (run.get("resync") or {}).get("back") or {}
    found = []
    for heading, group, side in _back_groups(run, back):
        folders, rest = _by_folder(group)
        lines = []
        for folder, n, changed, entries in folders:
            path = run.get("local") and (os.path.join(run["local"], folder) if folder else run["local"])
            text = _line(folder, n) + (f" ({changed:,} changed since on {place(run, 'remote' if side == 'local' else 'local')})" if changed else "")
            if BAD_BYTE in folder:      # the name on the disk is another one than this
                path, text = None, text + " (this folder's name is not text, so it cannot be opened from here)"
            names = [tray_text._back_name(e, side, run.get("remote"))[len(folder) + 1 if folder else 0:] for e in entries]
            if n > len(entries):
                names.append(f"… and {n - len(entries):,} more, whose names are not kept")
            lines.append((text, path, names))
        if rest:
            lines.append((f"… and {tray_text.files(rest)} more, whose folders are not kept", None, []))
        found.append((heading, lines))
    return found


def _back_lines(run, back, names=True):
    """Each file that came back, also of a run that failed after its resync, under its folder. Without `names` only the
    folders, for the page that lists the names above."""
    lines, remote = [], run.get("remote")
    groups = _back_groups(run, back)
    for heading, group, side in groups:
        lines.append(f"{heading}:")
        folders, _ = _by_folder(group)
        for folder, n, _changed, entries in folders:
            if folder or not names:
                lines.append(f"  {_line(folder, n)}" + (":" if names else ""))
            if names:
                lines += [f"    {tray_text._back_name(e, side, remote)}" for e in entries]
        kept = len(group["names"])
        if names and group["count"] > kept:
            lines.append(f"    … and {group['count'] - kept:,} more, whose names are not kept")
        lines.append("")
    if groups and not names:
        lines += ["The list above has the names, and opens each folder.", ""]
    rest = tray_text.came_back({**back, "groups": [], "maybe_count": 0}, remote) if not (groups and back["record"] == "ok") else []
    if groups and back["record"] == "ok" and not back.get("sure", True):
        rest = [f"Whether another of them had been missing since the sync of {tray_text.when(back['since'])} cannot be told for certain."]
    return lines + [x for line in rest for x in (line, "")]


_UNNAMED = ("rclone did not name the files: log_level, quiet or use_json_log in the config file keeps it from that. "
            "Without them, or with log_level: INFO, each file is listed here.")


def live(key, now_running, progress_text, tail):
    head = f"{key} is syncing" + (f": {progress_text}" if progress_text else "") + "."
    if not now_running.get("alive", True):
        head = f"{key}: this run was cut off, the program or the computer ended in the middle of it."
    return "\n".join([head, "", *words(tail)]) if tail else head + "\n\nrclone has said nothing yet."


def _same(text):
    return unicodedata.normalize("NFC", text).casefold()


def search(kept, word, now=None, job=None):
    """Rows for each file whose name holds `word`, the newest run first; and a sentence on how far that reaches."""
    word, rows, more = _same(word.strip()), [], 0
    for path, run in kept:
        for what, side, name in run.get("changes") or ():
            if word in _same(name):
                if len(rows) >= HITS:
                    more += 1
                    continue
                state = {"deleted": "", "conflict": "wait"}.get(what, "ok")
                rows.append(Row(state, f"{tray_text.when(run.get('ended'), now)}  {tray_text.shorten(run['job'])}: {name}\n"
                                       f"{said(run, what, side, name)}", path, name, run.get("ended") or ""))
    oldest = min((r.get("first") or r.get("started") or "" for _, r in kept), default="")
    whose = f"of {job} only, " if job else "of each job "
    reach = (f"Looked through the runs kept since {tray_text.when(oldest, now)}: {whose}the last {runs.KEEP} in which "
             f"something happened." if kept else "No run is kept yet. They are written down from the next sync on.")
    if any(r.get("count", 0) > len(r.get("changes") or ()) for _, r in kept):
        reach += f" Of runs with more than {runs.NAMES:,} changes only the first {runs.NAMES:,} are listed."
    if any(not r.get("named", True) for _, r in kept):
        reach += " In some runs rclone did not name the files."
    if more:
        reach += f" {more} more hits are not shown."
    return rows, reach


def copy(run, version, system):
    """A run for somebody who is asked for help: versions, the settings that matter, and the run with all names."""
    options = ", ".join(f"{k}: {'(on)' if v is None else v}" for k, v in (run.get("options") or {}).items())
    more = ", ".join(run.get("more_options") or ())
    return "\n".join(x for x in (
        f"rclone-bisync-manager {version}, {system}", f"rclone: {run.get('rclone')}" if run.get("rclone") else "",
        f"Settings: {options or 'none of those that matter here'}",
        f"Other settings (values left out): {more}" if more else "", "", describe(run)) if x or x == "") + "\n"
