"""What the tray says: the daemon's status turned into words, symbols and buttons. No toolkit in here."""

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from rclone_bisync_manager import status_protocol as sp
from rclone_bisync_manager.back_folders import maybe_group, rows, shown
from rclone_bisync_manager.reasons import BY_HAND, PASSING, gone, plain

# A state is told by symbol, icon and word; colour only comes on top.
SYMBOLS = {"bad": "✖", "wait": "⚠", "run": "⟳", "queue": "…", "new": "○", "ok": "✓"}
AT_LEAST = 3        # files deleted by one run, from which on the headline says so
STILL = 300         # seconds without a file moving after which the window says so
NEEDS_USER = ("bad", "wait")

_KINDS = {      # kind: (state, title in the window, short title in the menu)
    "deletions": ("bad", "Stopped: many files are gone", "many files are gone"),
    "lock": ("bad", "Stopped: an earlier run may still be at work", "locked"),
    "base": ("wait", "Waiting: the base folder is away", "base folder is away"),
    "marker": ("wait", "Waiting: the check file is missing", "check file is missing"),
    "rules": ("wait", "Waiting: the exclusion file is missing", "exclusion file missing"),
    "old_rclone": ("bad", "Stopped: rclone is too old", "rclone is too old"),
    "choice": ("wait", "Waiting: choose which version stays", "waits for your choice"),
    "same_date": ("wait", "Waiting: choose which version stays", "waits for your choice"),
    "stopped": ("wait", "Stopped by you", "stopped by you"),
    "all_changed": ("bad", "Stopped: every file was changed", "every file was changed"),
    "record": ("bad", "Stopped: rclone's record is damaged", "needs a resync"),
    "no_remote": ("bad", "Stopped: its cloud is not set up", "its cloud is not set up"),
    "full": ("bad", "Failed: a disk is full", "a disk is full"),
    "login": ("bad", "Failed: the login is refused", "login refused"),
    "password": ("bad", "Failed: rclone's config is encrypted", "rclone's config is encrypted"),
    "network": ("bad", "Failed: the other side cannot be reached", "not reachable"),
    "server": ("bad", "Failed: the other side has a problem", "the other side has a problem"),
    "other": ("bad", "Failed", "failed"),
}


@dataclass
class Job:
    key: str
    state: str
    title: str                  # in the window
    short: str                  # in the menu, after the name
    text: str = ""
    when: str = ""
    actions: list = field(default_factory=list)     # (action, label), most fitting first
    local: str = ""
    backups: str = ""
    remote: str = ""
    good: str = ""              # end of the last good run
    held: bool = False          # not synced now, goes on by itself
    place: int = 0          # in the config file
    twice: int = 0              # files there in two versions
    deleted: int = 0            # by a run of the last day
    missed: str = ""
    dry: bool = False           # dry_run: nothing is really synced


def shorten(name, most=40):
    """Long names keep their beginning and their end."""
    return name if len(name) <= most else f"{name[:most * 2 // 3]}…{name[-(most // 3 - 1):]}"


def breakable(text):
    """Lets a line break inside long paths and names. For showing only: main takes the marks out of a copy."""
    return " ".join(re.sub(r"([/_.,-])|(.{25})", "\\g<0>\u200b", word) if len(word) > 25 else word
                    for word in text.split(" "))


def when(iso, now=None):
    """22:05, yesterday 22:05, tomorrow 06:00, 3 Dec 22:05"""
    try:
        t = datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return ""
    now = now or datetime.now()
    clock = t.strftime("%H:%M")
    days = (t.date() - now.date()).days
    if days in (-1, 0, 1):
        return {-1: "yesterday ", 0: "", 1: "tomorrow "}[days] + clock
    return f"{t.day} {t.strftime('%b')}{'' if t.year == now.year else f' {t.year}'} {clock}"


def _since(iso, now):
    try:
        s = max(0, int((now - datetime.fromisoformat(iso)).total_seconds()))
    except (TypeError, ValueError):
        return ""
    return "" if s < 60 else f" for {s // 60} min" if s < 3600 else f" for {s // 3600} h {s % 3600 // 60} min"


def _said(error):
    """In our words. rclone's own are in the log, and stand here only where there are no others."""
    message = (error or {}).get("message") or ""
    text = re.sub(r"^(?:stopped\. |Sync failed for job '.*?': |Not started, nothing was changed: )+", "", plain(message))
    if (error or {}).get("kind", "other") != "other":
        text = re.sub(r"^\S+ could not be looked at\. | The next run tries again\.$", "", text)
    return text


def job_view(key, job, status, now=None):
    """What goes on now decides. What the last run left behind (a failure, a missed run, files deleted) is said only while the job
    rests: it may be over in a moment."""
    now = now or datetime.now()
    if status.get(sp.CURRENTLY_SYNCING) == key:
        view = _syncing(key, job, status, now)
    elif key in (status.get(sp.QUEUED_PATHS) or []):
        view = _queued(key, job, status, now)
    else:
        view = _dry(key, job, status, now) if job.get(sp.DRY_RUN) else _at_rest(key, job, status, now)
    if status.get(sp.SHUTTING_DOWN):        # it takes no wishes any more, and plans nothing
        view.actions, view.when = [], ""
    return view


def _dry(key, job, status, now):
    """Whatever an earlier run left behind: "In sync" would be untrue as long as nothing is carried over."""
    rest = _at_rest(key, {**job, sp.JOB_ERROR: job.get(sp.JOB_ERROR) if (job.get(sp.JOB_ERROR) or {}).get("live") else None, sp.RESYNC_REASON: None,
                          sp.SYNC_STATUS: "COMPLETED", sp.RESYNC_STATUS: "COMPLETED", sp.CUT_OFF: None, sp.HASH_WARNINGS: None, sp.MOVED: None,
                          sp.KEPT_TWICE: [], sp.DELETED: None, sp.BROUGHT_BACK: None}, status, now)
    if rest.state != "ok":
        return rest
    view = _fresh(key, job, now)
    view.state, view.title, view.short, view.dry = "new", "Dry run: nothing is really synced", "dry run", True
    view.text = ("dry_run is set in the config. A run changes no file; the Log page has what rclone would have done. To sync for real, take dry_run out of the "
                 "config and reload it.")
    view.when, view.actions = rest.when, [("run", "Try it (dry run)")]
    return view


def dry_question(q, job):
    """Before the yes to something that this job would only try."""
    if job.get(sp.DRY_RUN) and q.yes:
        q.text = f"This job is a dry run (dry_run in the config): your yes changes no file, rclone only writes down what it would do.\n\n{q.text}"
    return q


def _fresh(key, job, now):
    good = "" if job.get(sp.MOVED) else when(job.get(sp.LAST_GOOD), now)
    return Job(key, "", "", "", "", f"last good run {good}" if good else "", [], job.get(sp.LOCAL) or "", job.get(sp.BACKUPS) or "",
               job.get(sp.REMOTE) or "", job.get(sp.LAST_GOOD) or "")


AWAY = "waits for the other side"


def _syncing(key, job, status, now):
    from rclone_bisync_manager.tray_runs import progress
    view = _fresh(key, job, now)
    view.state, view.title, view.short = "run", "Syncing" + _since(status.get(sp.SYNC_STARTED), now), "syncing"
    doing = progress(status.get(sp.PROGRESS))
    view.text = doing[:1].upper() + doing[1:]
    p = status.get(sp.PROGRESS) or {}
    there, answers = job.get(sp.REMOTE), p.get("answers")
    since = f"since {when(p['since'], now)}" if p.get("since") else f"for {(p.get('still') or 0) // 60} min"      # an older daemon
    if answers is False:
        view.title, view.short = f"Waiting for the other side{_since(p.get('since'), now)}", AWAY
        view.text += (f". Nothing has moved {since}: {there} does not answer. rclone goes on trying to reach it. "
                      f"The other jobs wait meanwhile")
    elif (p.get("still") or 0) >= STILL:
        why = (f", but {there} can be reached: a very large file, a slow line, or the other side is at work" if answers else
               f": a very large file, or {there} does not answer")
        view.text += (f". rclone has reported nothing {since}, so it cannot be told whether files move" + (f"; {there} can be reached" if answers else "")
                      if p.get("silent") else f". Nothing has moved {since}{why}") + ". The other jobs wait meanwhile"
    if answers is False or (p.get("still") or 0) >= STILL:
        view.actions = [("stop_run", "Stop this run…")]
    if key in (status.get(sp.QUEUED_PATHS) or []):
        view.text = f"{view.text}. Runs once more afterwards.".lstrip(". ")
    return view


def _queued(key, job, status, now):
    view, turn = _fresh(key, job, now), status[sp.QUEUED_PATHS].index(key)
    view.state, view.short = "queue", "waiting its turn"
    view.title = "Runs next" if turn == 0 else f"Waiting its turn, {turn} before it"
    return view


def _at_rest(key, job, status, now):
    good, tried, following = (when(job.get(k), now) for k in (sp.LAST_GOOD, sp.LAST_SYNC, sp.NEXT_RUN))
    pause = status.get(sp.PAUSED)
    if pause and following and (not pause.get("until") or job.get(sp.NEXT_RUN) <= pause["until"]):
        following = "after the pause" if pause.get("until") else f"{following}, not before you resume"
    plan = f"next {following}" if following else "no schedule"
    error = job.get(sp.JOB_ERROR)
    failed = "FAILED" in (job.get(sp.SYNC_STATUS), job.get(sp.RESYNC_STATUS))
    # It was so at the end of the last run. What was changed since, nobody has looked at.
    view = Job(key, "ok", f"In sync as of {good}" if good else "In sync", good or "in sync", "", plan,
               [("run", "Sync now")], job.get(sp.LOCAL) or "", job.get(sp.BACKUPS) or "",
               job.get(sp.REMOTE) or "", job.get(sp.LAST_GOOD) or "")
    why, twice = job.get(sp.RESYNC_REASON), job.get(sp.KEPT_TWICE) or []
    if why and (not error or (error.get("kind", "other") in PASSING and error.get("type") != "Resync")):
        view.state, view.title, view.short = "wait", "Needs a resync", "needs a resync"
        cause = f"{_said(error)}\n" if error and (error.get("kind", "other") != "other" or why == "broken") else ""
        view.text = (f"{cause}{WHY[why]} The next run{f' ({following})' if following else ''} does the resync by itself, "
                     f"without asking: deleted files come back, and where a file differs one version replaces the other (it is kept in "
                     f"a backup; if no dates tell which one is newer, the job waits for you). Look at it before, and choose:")
        view.when = ", ".join(x for x in (f"last good run {good}" if good else "", plan) if x)
        view.actions = [("resync", "Show what it does…")]
        if job.get(sp.MOVED) and why == "record":
            view.text = (f"The config names other folders for this job than at its last run: {view.local} and {view.remote}. If one of them is not written right, correct "
                         f"it in the config file and reload. If they are right, a resync is needed: {'the next run (' + following + ') does it by itself' if following else 'the next run does it by itself'}. What is only on one "
                         f"side is copied to the other, and where a file differs one version replaces the other (it is kept in a backup).")
            view.actions.append(("config", "Open config file"))
    elif failed and not error and not job.get(sp.MOVED):
        view.state, view.title, view.short = "bad", "The last run failed", "failed"
        view.text = ("The reason is not known here any more: the folders in the config were changed since, or this program was started anew. Try again runs the "
                     "job with the settings as they are now. The Log page has that run.")
        view.when = ", ".join(x for x in (f"failed {tried}" if tried else "", f"last good run {good}" if good else "", plan) if x)
        view.actions = [("run", "Try again")]
    elif error:
        kind, message = (error or {}).get("kind", "other"), (error or {}).get("message", "")
        view.text = _said(error) or "The log says more."
        waits = sp.is_back(job)
        word = "failed" if kind != "empty" and _KINDS.get(kind, _KINDS["other"])[1].startswith("Failed") else "stopped"
        view.when = ", ".join(x for x in (f"{word} {when((error or {}).get('timestamp'), now) or tried}",
                                          f"last good run {good}" if good else
                                          "no good run yet" if job.get(sp.RESYNC_STATUS, "NONE") == "NONE" else "", "" if job.get(sp.RETRY_AT) else plan) if x)
        if error and error.get("live"):         # not of a run: seen in the config
            view.when = ", ".join(x for x in (f"last good run {good}" if good else "", plan) if x)
        view.actions = [("run", "Try again")]
        if kind == "empty":
            here = error.get("side") == "local"
            place = view.local if here else job.get(sp.REMOTE)
            view.state = "wait"
            if error.get("back"):
                return _is_back(view, plan, waits)
            view.title = f"Waiting: the {'folder' if here else 'other side'} is empty or away"
            view.short = "folder is away" if here else "other side is away"
            comes_back = (" The next run is a resync then: files that were deleted on one side since the last sync come back from the other."
                          if why else "")
            drive = error.get("missing_drive")
            again = "Once it is back, press Try again" + (
                f", or wait for the next run ({following})." if following else ".")
            if drive:
                view.text = f"No drive is mounted at {drive}. Nothing was changed. {again}{comes_back}"
            else:
                other = str(job.get(sp.REMOTE)) if here else str(view.local)
                view.text = (f"The config names other folders for this job than at its last run, and {place} is empty or does not exist. Is it written right? "
                             f"Nothing was changed. If it is not, correct it in the config file and reload. If it is, choose Fill it."
                             if job.get(sp.MOVED) else
                             f"{place} is empty or missing, but had files before. Is a drive not mounted? Nothing was "
                             f"changed. {again}{comes_back}\n{by_hand(other)}")
                if job.get(sp.MOVED):
                    view.actions.insert(0, ("config", "Open config file"))
                source = str(job.get(sp.REMOTE)) if here else "this computer"
                view.actions.append(("fill", f"Fill it from {source if len(source) < 30 else source.split(':')[0]}…"))
        else:
            view.state, view.title, view.short = _KINDS.get(kind, _KINDS["other"])
            if kind == "base" and error.get("back"):
                return _is_back(view, plan, waits)
            if why and kind in PASSING and kind not in BY_HAND:
                view.text = f"{'The resync you asked for' if why == 'asked' else 'A resync is needed. It'} was tried and did not come through. {view.text}"
            again = when(job.get(sp.RETRY_AT), now)
            if again and pause and job[sp.RETRY_AT] > (pause.get("until") or ""):         # no try before the pause ends
                again = again if pause.get("until") else "when you resume" if job[sp.RETRY_AT] <= now.isoformat() else f"{again}, not before you resume"
            elif again and pause:
                again = "after the pause"
            if again:
                view.state, view.short, view.held = "queue", f"next try {again}", True
                view.text = f"It is tried again {again if again.startswith(('after', 'when')) else 'at ' + again}. {view.text}"
            if kind in ("all_changed", "record"):
                view.actions.insert(0, ("resync", "Show what a resync would do…"))
                if kind == "all_changed":
                    side = "in " + view.local if "changed on this computer" in message else f"on {view.remote}" if "changed on the remote" in message else "on one side"
                    view.text = (f"Every file {side} was changed since the last sync, or got another date. Was that you, or a tool or the "
                                 f"server? rclone stops then, in case a wrong folder is there. Nothing was changed. A resync takes the new "
                                 f"versions over: look at it first, and choose which version stays.")
            elif why and kind in PASSING and kind not in BY_HAND:
                view.actions.append(("resync", "Show what the resync does…"))
            if kind == "no_remote":
                view.actions.insert(0, ("config", "Open config file"))
            if kind == "login" and error.get("account"):
                view.actions.insert(0, ("login", "Log in again…"))
            if kind == "same_date":
                view.actions = [("resync", "Show the choice…")]
            if kind == "choice":
                view.text = (f"{WHY[why] + ' ' if why else ''}Files differ on the two sides, and {job.get(sp.REMOTE)} keeps no dates of "
                             f"files, so nobody can tell which version is newer. Nothing was changed, and this job is not synced until "
                             f"you choose.")
                view.when = ", ".join(x for x in (f"last good run {good}" if good else "", plan) if x)
                view.actions = [("resync", "Show the files and choose…")]
            if kind == "marker":
                view.text = (f"The config asks for a check before each run (check_access): a certain file has to lie on both sides, so that a "
                             f"drive that is away is noticed. It is missing on one of them, or that side cannot be read. Nothing was changed.\n"
                             f"If both folders are the right ones, put an empty file of that name there; or take check_access out of the "
                             f"config.\n{_said(error)}")
            if kind == "lock":
                _lock_card(view, error.get("lock") or {}, pause, now)
            if kind == "deletions":
                number = gone(message)
                local_side = number and number[2] == "local"
                view.text = _said(error) if "Nothing was deleted: " in message else (
                    f"{number[0]} of {files(number[1])} are gone "
                    + (f"from {view.local}. They are still on {job.get(sp.REMOTE)}. " if local_side else
                       f"from {job.get(sp.REMOTE)}. They are still in {view.local}. " if number[2] else "from one side. ")
                    if number else "Many files are gone from one side. ") + (
                    "Was that you? Nothing is deleted on the other side, and nothing synced, until you decide. Both "
                    "buttons show the names first and ask. If you have put the files back, press Try again.")
                view.actions = [("restore", "Bring the files back…"),
                                ("delete", "Delete them on this computer too…" if number and number[2] == "remote" else "Delete them on the other side too…"), ("run", "Try again")]
                if number and number[0] == number[1] and "Nothing was deleted: " not in message:       # rclone refuses that, also after a yes
                    view.text = (f"None of the {files(number[1])} of the last run is left "
                                 + (f"in {view.local}. " if local_side else f"on {job.get(sp.REMOTE)}. " if number[2] else "on one side. ")
                                 + "A drive that is away looks the same, so nothing is deleted on the other side. If you have put the files back, press "
                                 f"Try again.\n{by_hand(str(job.get(sp.REMOTE)) if local_side else str(view.local))}")
                    del view.actions[1]
    elif job.get(sp.MOVED):
        view.state, view.title, view.short, view.when = "new", "Not synced yet with these folders", "other folders, not synced yet", plan
        view.text = "The config names other folders for this job than at its last run. Nothing is known yet about what is in them."
    elif job.get(sp.CUT_OFF):
        view.state, view.held = "queue", True
        view.title, view.short = "Not finished: the last run was cut off", "last run was cut off"
        goes_on = "in a moment" if not pause else "after the pause" if pause.get("until") else "when you resume"
        view.text = (f"The run that began {when(job[sp.CUT_OFF], now)} did not come to its end, because this program was stopped or the computer "
                     f"went off. Files may still be missing on one side. The job goes on by itself {goes_on}.")
        view.when = ", ".join(x for x in (f"last good run {good}" if good else "no good run yet", plan) if x)
    elif job.get(sp.HASH_WARNINGS):
        view.state, view.title, view.short = "wait", "In sync, with a warning", "checksum warning"
        view.text = str(job[sp.HASH_WARNINGS])
    elif job.get(sp.RESYNC_STATUS, "NONE") in ("NONE", "IN_PROGRESS"):
        view.state, view.title, view.short, view.when = "new", "Not synced yet", "not synced yet", plan
        if job.get(sp.RESYNC_STATUS) == "IN_PROGRESS":
            view.title = view.short = "Its first sync or a resync was cut off"
            view.text = "The next run does it again."
    if twice and view.state == "ok":
        n = len(twice)
        view.twice = n
        view.title += f". {files(n)} {'is' if n == 1 else 'are'} there in two versions"
        both, one = [x for x in twice if len(x) > 1], [x[0] for x in twice if len(x) == 1]
        some = lambda names: ", ".join(names[:4]) + (" …" if len(names) > 4 else "")
        view.text = f"Both sides had changed {'it' if n == 1 else 'them'}, so both versions were kept. "
        if both:
            view.text += (f"{some([' and '.join(x) for x in both])}: give the one you want its old name back and delete the other. ")
        if one:
            view.text += (f"One version kept the name, the other lies beside it: {some(one)}. Delete "
                          f"{'that' if len(one) == 1 else 'those'} once you have looked. ")
        view.text += ("Until then the icon is amber; if you do it on the other side, until the next run. "
                      "The Log page says which one is from where.")
        view.actions.append(("folder", "Open folder"))
    if view.state == "ok":
        _what_else(view, job, now)
    return view


def _what_else(view, job, now):
    """True beside "In sync", and the user may want to know."""
    gone_too, more = job.get(sp.DELETED), []
    for side, place, other in (("remote", view.remote, "here"), ("local", view.local, f"on {view.remote}")):
        n = (gone_too or {}).get(side) or 0
        if n:
            view.deleted += n
            only = not gone_too.get("local" if side == "remote" else "remote")
            names = ", ".join(gone_too["names"]) + (" …" if n > len(gone_too["names"]) else "") if only else ""
            more.append(f"{files(n)} {'was' if n == 1 else 'were'} deleted {'on' if side == 'remote' else 'in'} {place} at {when(gone_too['at'], now)}, because "
                        f"{'it was' if n == 1 else 'they were'} gone {other}{': ' if names else '.'}{names}{'. ' if names else ' '}A renamed file is told so too, under its old name.")
    if job.get(sp.BROUGHT_BACK):
        told = job[sp.BROUGHT_BACK]
        more.append(f"A resync ran at {when(told['at'], now)}. " + " ".join(came_back(told["back"], view.remote, now=now)))
        if told["back"].get("count") or told["back"].get("maybe_count"):
            view.actions.append(("back", "Show what came back"))
    if job.get(sp.MISSED):
        view.missed = when(job[sp.MISSED], now)
        more.append(f"The run planned for {view.missed} did not take place: this program or the computer was off.")
    if job.get(sp.NO_TIMES):
        more.append(f"{view.remote.partition(':')[0]} keeps no times of files, so a change that leaves the size of a file as it was is not seen and not synced. "
                    "What helps: two lines in rclone_options of the config file, \"compare: size,checksum\" and \"download_hash: null\". Every file is then "
                    "downloaded at every run to compare it. Where files differ already, the job then asks once which side stays.")
    view.text = "\n".join(x for x in (*more, view.text) if x)


def _back_name(entry, side, remote):
    name, changed, renamed = entry
    more = ([f"now also there as {renamed}"] if renamed else []) + ([f"changed since {f'on {remote}' if side == 'local' else 'on this computer'}"] if changed else [])
    return name + (f" ({', '.join(more)})" if more else "")


def _back_items(group, side, remote, some):
    """"12 files in photos, a.txt": the lines of a group (back_folders.shown) in one sentence."""
    found, covered = shown(group, some)
    said = []
    for item in found:
        if item[0] == "file":
            said.append(_back_name(item[1], side, remote))
        else:
            _, folder, n, changed = item
            where = f"on {remote}" if side == "local" else "on this computer"
            said.append(f"{files(n)} in {folder}" + (f" ({'' if n == 1 else f'{changed:,} of them '}changed since {where})" if changed else ""))
    return ", ".join(said) + (" …" if covered < group["count"] else ".")


def came_back(back, remote, some=5, now=None, kept=True):
    """Sentences on the files a resync brought back (came_back.Look.result), with `some` lines of each kind: a folder
    with the number of its files, or one file. Not `kept`: they are not written down, so this is where they are told."""
    some = some if kept else 4 * some
    if back["record"] == "error":
        return ["Which of them had been missing since the last sync could not be looked up; the program's log says why."]
    said, unsure = [], False
    for g in back.get("groups") or ():
        n, side = g["count"], g["side"]
        at = when(g["since"], now)
        said.append(f"{files(n)} that had been missing {'on this computer' if side == 'local' else f'on {remote}'} since the sync of {at} "
                    f"{'is' if n == 1 else 'are'} back: {_back_items(g, side, remote, some)}")
        unsure = unsure or g.get("unsure", any(changed is None for _, changed, _ in g["names"]))
    if said:
        said.append("Whether deleted, renamed, or on a drive that was away, nobody can tell. " + (
            "The Log page names them." if kept else "They could not be written down, so the Log page may not name them."))
        if unsure:
            groups = back["groups"]
            total = sum(g["count"] for g in groups)
            unknown = sum(g.get("unsure", sum(e[1] is None for e in g["names"])) for g in groups)
            changed = any(r[2] for g in groups for r in rows(g))
            if back.get("dates") is not None and back.get("dates") is not False:     # compared: that side's file is listed under another name
                said.append(("Whether they were changed meanwhile cannot be told: " if unknown == total else
                             "Of some of them it cannot be told whether they were changed meanwhile: ")
                            + "the other side lists no file of exactly that name (it may spell it in another way).")
            else:
                said.append(f"Whether {'the others' if changed else 'they'} were changed meanwhile cannot be told: " + (
                    "this job does not compare file times, or a side keeps none." if back.get("dates") is False else "whether the other side keeps file times could not be asked."))
    n = back.get("maybe_count")
    if n:
        said.append(f"{files(n)} may have come back in a resync that was cut off: {_back_items(maybe_group(back), 'local', remote, some)}")
    if back["record"] in ("gone", "other"):
        said.append(f"Nobody can tell whether {'another deleted file is among them' if said else 'a deleted file is among the files the resync copied'}: rclone's record of the last sync "
                    + ("is gone." if back["record"] == "gone" else "cannot be matched to this job."))
    elif back["record"] == "ok" and not back.get("sure", True):
        said.append(f"Whether {'another' if said else 'one'} of them had been missing since the sync of {when(back['since'], now)} cannot be told for certain.")
    elif back["record"] == "ok" and not said and not back.get("groups"):
        said.append(f"By rclone's record of the sync of {when(back['since'], now)}, none of them had been missing since.")
    return said


def _is_back(view, plan, waits):
    if waits:
        view.state, view.held = "queue", True       # nobody is needed
    again = plan.removeprefix("next ")
    view.title, view.short = "The folder is back", "folder is back"
    view.text = f"It was empty or away at the last run, and is not now. The job goes on at its next run ({again}), or now:" if waits else "It was empty or away at the last run, and is not now. Sync now goes on with it."
    view.actions = [("run", "Sync now")]
    return view


def _pause_too(pause):
    return "" if not pause else " and the pause is over" if pause.get("until") else " and you have resumed"


def _lock_card(view, lock, pause, now):
    """What is true about rclone's lock now, not when the run was refused."""
    state = lock.get("state", "unknown")
    view.held = state != "unknown"
    if state == "running":
        view.state, view.title, view.short = "queue", "An earlier run is still working", "an earlier run works"
        view.text = (f"Its rclone (process {lock.get('pid')}) was started before, for example by a daemon that has ended since. It is left "
                     f"alone. This job runs by itself when it has ended{_pause_too(pause)}.")
        view.actions = []
    elif state != "unknown":
        view.state, view.title, view.short = "queue", "The earlier run has ended", "the earlier run has ended"
        view.text = f"The job runs {'after the pause' if pause.get('until') else 'when you resume'}; Try again runs it now." if pause else "The job runs by itself in a moment."
    else:
        until = when(lock.get("until"), now)
        view.text = ("rclone left a lock: an earlier run was cut off, or it still works somewhere, for example on another computer. It "
                     "cannot be told from here which. Nothing was changed."
                     + (f" The lock runs out by itself at {until}; then the job goes on." if until else ""))
        view.actions = [("run", "Try again")]
        if lock.get("id"):
            view.actions.insert(0, ("unlock", "Clear the lock and run…"))


def end_question(pid):
    return Question("End the daemon and start it anew?", f"Process {pid} is ended, by force if it does not listen. A sync that is running is cut "
                    "off; no file is lost by that, and the job goes on at its next run. If the computer is only busy, waiting helps too.",
                    "End it and start anew")


def login_question(key, status):
    """None: there is no login to renew any more. request: conf and remote."""
    at = ((status.get(sp.SYNC_JOBS) or {}).get(key, {}).get(sp.JOB_ERROR) or {}).get("account")
    return at and Question(f"Log in to {at['remote']} again?", f"rclone opens your browser; log in there with the same account as before. The new login is "
                           f"then written into rclone's config file, {at['conf']}. Nothing else in it changes, and a copy of the file as it is "
                           f"now is kept beside it. After that {key} runs again.", "Open the browser", request=at)


def stop_run_question(key):
    return Question(f"Stop this run of {key}?", "rclone is told to end; the other jobs then go on. No file is lost: what was copied stays, and "
                    "the job goes on at its next run. If rclone was cut off at a bad moment, that run is a resync, which brings back files that "
                    "were deleted since the last sync.", "Stop this run")


def unlock_question(key, status):
    """Before the lock of an earlier run is cleared."""
    job = ((status or {}).get(sp.SYNC_JOBS) or {}).get(key) or {}
    lock = (job.get(sp.JOB_ERROR) or {}).get("lock") or {}
    if lock.get("state") != "unknown" or not lock.get("id"):
        return Question(f"{key}: the lock needs no clearing any more", "The window shows what happens now.")
    return Question(
        f"Clear the lock of {key} and run it?",
        f"The lock keeps two runs from working on the same files at once. Clear it only if you are sure that no other sync of these two "
        f"folders is going on:\n\n{job.get(sp.LOCAL)}\n{job.get(sp.REMOTE)}\n\n"
        f"- not on another computer that syncs the same folders with the same settings,\n"
        f"- not in a container or started by hand in a terminal.\n\n"
        f"On this computer none was found. A crash or a power cut in the middle of a run leaves such a lock too. "
        + ((f"The job then does the resync {'you asked for' if job[sp.RESYNC_REASON] == 'asked' else 'it still needs'}, not an ordinary sync: "
            f"files that were deleted since the last sync come back.") if job.get(sp.RESYNC_REASON) else
           "The job then runs as usual: what the earlier run had done already is recognised."),
        "Clear the lock and run", request={"unlock": lock["id"]})


def jobs_of(status, now=None):
    """What needs the user on top, else in the order of the config file."""
    jobs = (status or {}).get(sp.SYNC_JOBS) or {}
    views = [job_view(key, job, status, now) for key, job in jobs.items()]
    for place, view in enumerate(views):
        view.place = place
    return sorted(views, key=lambda j: (j.state not in NEEDS_USER, not j.held))


def details(status, start_error, version, config_file, system):
    """For a question to somebody else. No names of jobs, folders or files but the path of the config file."""
    s = status or {}
    states = ["held" if j.state == "queue" and j.held else j.state for j in jobs_of(status)]
    lines = [("Window", version), ("Daemon", s.get(sp.VERSION, "not running")), ("Process", s.get(sp.PID)),
             ("System", system), ("Config file", config_file),
             ("Config", None if not s else "has an error" if s.get(sp.CONFIG_INVALID) else
              "changed, not read yet" if s.get(sp.CONFIG_CHANGED_ON_DISK) else "valid"),
             ("Log file", s.get(sp.LOG_FILE_LOCATION)), ("Jobs", ", ".join(
                 f"{states.count(x)} {word}" for x, word in (("ok", "in sync"), ("bad", "stopped"), ("wait", "waiting for something"),
                                                            ("run", "running"), ("queue", "in the queue"), ("held", "waiting for the next try"), ("new", "never synced"))
                 if x in states)), ("Error", s.get(sp.CONFIG_ERROR_MESSAGE) or start_error)]
    return "\n".join(f"{k}: {v}" for k, v in lines if v)


def paused(status):
    pause = (status or {}).get(sp.PAUSED)
    return "" if not pause else f"Paused until {when(pause['until'])}" if pause.get("until") else "Paused until you resume"


def pause_text(status):
    until = when(status[sp.PAUSED].get("until"))
    return (f"No job starts by itself until {until or 'you resume'}. " + ("Then each job" if until else "After that each job")
            + " that was due meanwhile runs once. \"Sync now\" works all the time.")


PAUSE_ALL = "Pause all until…"        # with what stands below it, one sentence
PAUSES = (("hour", "1 hour from now"), ("tomorrow", "Tomorrow 06:00"), ("open", "I resume it"))


def pause_end(choice, now=None):
    """For daemon_client.request_pause."""
    now = now or datetime.now()
    end = {"hour": now + timedelta(hours=1), "open": None,
           "tomorrow": (now + timedelta(days=1)).replace(hour=6, minute=0, second=0, microsecond=0)}[choice]
    return end.isoformat(timespec="seconds") if end else None


def headline(status, jobs, starting=False, silent=None, now=None, fresh=False):
    """The heading of the window: all there is to say; it wraps there."""
    if fresh and not starting:
        return NOT_SET_UP
    parts = _parts(status, jobs, starting, silent, now)
    return ", ".join([parts[0], *(p[0].lower() + p[1:] if p.startswith(("Paused", "All ", "The config")) else p for p in parts[1:])])


NOT_SET_UP = "Welcome. Nothing is set up yet"


def overall(status, jobs, starting=False, silent=None, now=None, fresh=False):
    """The first line of the icon's menu, which gets as wide as its longest line: the state of the whole, never a job's name. What there is
    to say of a job stands in its own line."""
    if status and any(j.state == "run" for j in jobs) and not (status.get(sp.PAUSED) or status.get(sp.CONFIG_REFUSED)) \
            and not any(j.state in NEEDS_USER for j in jobs) and not status.get(sp.SHUTTING_DOWN):
        return "Waiting for the other side" if any(j.short == AWAY for j in jobs) else "Syncing"
    if fresh and not starting:
        return "Nothing is set up yet"
    held = sum(j.state == "queue" and j.held for j in jobs)
    first = _parts(status, jobs, starting, silent, now)[0]
    twice = sum(j.twice for j in jobs)
    if twice and first.startswith("All synced"):        # why the icon is amber
        return f"{first}, {files(twice)} in two versions"
    return ("1 job goes on by itself" if held == 1 else f"{held} jobs go on by themselves") if held and ": " in first else first


def _parts(status, jobs, starting=False, silent=None, now=None):
    if not status and starting:
        return ["The daemon is starting"]
    if not status and silent:
        return ["The daemon does not answer"]
    if not status:
        return ["The daemon is not running"]
    if status.get(sp.SHUTTING_DOWN):
        return ["The daemon is stopping"]
    if status.get(sp.CONFIG_INVALID) or status.get(sp.IN_LIMBO):
        return ["The config file has an error" if status.get(sp.CONFIG_ERROR_MESSAGE) else "The daemon is starting"]
    count = sum(j.state in NEEDS_USER for j in jobs)
    pause = paused(status)
    running = next((j for j in jobs if j.state == "run"), None)
    parts = []
    if status.get(sp.CONFIG_REFUSED):
        parts.append("The changed config has an error")
    if count:
        parts.append("1 job needs you" if count == 1 else f"{count} jobs need you")
    if pause:
        parts.append(pause)
    if status.get(sp.CONFIG_CHANGED_ON_DISK) and not status.get(sp.CONFIG_REFUSED):
        parts.append("The config file was changed")
    if running:
        parts.append(f"{shorten(running.key)} {AWAY if running.short == AWAY else 'is syncing'}")
    held = [j for j in jobs if j.state == "queue" and j.held]
    if held:
        parts.append(f"{shorten(held[0].key)}: {held[0].short}" if len(held) == 1 else f"{len(held)} jobs wait and go on by themselves")
    waiting = len(status.get(sp.QUEUED_PATHS) or ())
    if waiting:
        parts.append(f"{waiting} waiting")
    if not jobs:
        return ["No active job in the config"]
    if not count and not running and not held and not waiting and not pause:
        fresh = sum(j.state == "new" and not j.dry for j in jobs)
        since = when(min((j.good for j in jobs if j.good), default=""), now)       # of the job that ran the longest ago
        text = f"{fresh} of {len(jobs)} jobs not synced yet" if fresh else f"All in sync as of {since}" if since else "All in sync"
        if all(j.dry for j in jobs):
            text = "Dry run: nothing is really synced"
        elif any(j.dry for j in jobs) and not fresh:
            n = sum(j.dry for j in jobs)
            text = f"{'1 job is' if n == 1 else f'{n} jobs are'} only a dry run, the others in sync"
        elif any(j.twice for j in jobs) and not fresh:      # not "in sync" where two versions wait for a decision
            text = f"All synced at {since}" if since else "All synced"
        parts.append(text)
    for some, one, more in () if count else (([j for j in jobs if j.missed], "a run was missed", "jobs missed a run"),
                            ([j for j in jobs if j.deleted >= AT_LEAST], "files were deleted", "jobs deleted files"),
                            ([j for j in jobs if j.twice], "a file in two versions", "jobs have files in two versions")):
        if some:
            parts.append(f"{shorten(some[0].key)}: {one}" if len(some) == 1 else f"{len(some)} {more}")
    return parts


def notice(status, start_error=None, starting=False, silent=None, outdated=False):
    """What stands above the jobs where something is wrong with the whole: (text, buttons)."""
    if status and outdated and not status.get(sp.SHUTTING_DOWN):
        text, offered = notice(status, start_error, starting)
        return "\n\n".join(x for x in ("The program was updated. What runs is still the version from before.", text) if x), ("restart", *offered)
    if not status:
        if starting:
            return "", ()
        if silent:
            return (f"It runs (process {silent}), but gives no answer. Perhaps the computer is very busy, or a drive hangs. This window goes "
                    f"on asking."), ("end",)
        if "Configuration file not found" in (start_error or ""):
            return ("There is no config file yet. It says which folders are synced with which cloud or server. An example can be "
                    "written for you to change; nothing is synced by it."), ("create",)
        return start_error or "Nothing is synced until it runs. Your jobs are in the config file as before; they are shown here again then.", ("start", "config") if start_error else ("start",)
    if status.get(sp.SHUTTING_DOWN):
        return "A sync that is running gets 20 seconds to finish; then rclone is stopped, which can take half a minute more.", ()
    if status.get(sp.CONFIG_ERROR_MESSAGE) and (status.get(sp.CONFIG_INVALID) or status.get(sp.IN_LIMBO)):
        return f"{status[sp.CONFIG_ERROR_MESSAGE]}\n\nNothing is synced until this is repaired.", ("config", "reload")
    refused = status.get(sp.CONFIG_REFUSED)
    if refused:
        changes = "\n".join(f"    {c}" for c in refused.get("changes") or ()) or "    what was changed in the file"
        text = (f"The changed config file has an error, so the settings from before still run. Not in force:\n{changes}\n\n{refused.get('error')}")
        return text + (f"\n\n{pause_text(status)}" if status.get(sp.PAUSED) else ""), ("config", "reload", *(["resume"] if status.get(sp.PAUSED) else []))
    if status.get(sp.CONFIG_CHANGED_ON_DISK):
        said, offered = "The config file was changed. The daemon still works with what it read before.", ("reload",)
        return (f"{said}\n\n{pause_text(status)}", (*offered, "resume")) if status.get(sp.PAUSED) else (said, offered)
    if sp.SYNC_JOBS in status and not status[sp.SYNC_JOBS]:
        return "Open the config file, fill in a job and switch it on, then press Reload config.", ("config", "reload")
    return (pause_text(status), ("resume",)) if status.get(sp.PAUSED) else ("", ())


MENU_JOBS = 12


def _beside(job):
    """True beside "in sync", in few words, for the job's line in the menu."""
    return [x for x in (f"missed {job.missed}" if job.missed else "", f"{files(job.deleted)} deleted" if job.deleted >= AT_LEAST else "",
                        f"{files(job.twice)} in two versions" if job.twice else "") if x]


def menu(head, jobs, is_paused=False, running=True, can_start=False):
    """The icon's menu: (text, action or None, job), None for a line; a list in place of the action is a menu below it. Nothing is only here, all is in the window."""
    # In the order of the config file, so that no line moves away under the mouse; what needs the user is among them.
    entries = [(f"{SYMBOLS[j.state]}  Sync {shorten(j.key)} now ({'last ' if j.state == 'ok' else ''}{', '.join((j.short, *_beside(j)))})", "run", j.key)
               if j.state in ("ok", "new") and any(a[0] == "run" for a in j.actions) else
               (f"{SYMBOLS[j.state]}  {shorten(j.key)}: {j.short}…", "window", j.key)
               for j in sorted(jobs[:MENU_JOBS], key=lambda j: j.place)]
    if len(jobs) > MENU_JOBS:       # a menu longer than the screen hides its end
        entries.append((f"… {len(jobs) - MENU_JOBS} more in the window", "window", None))
    return [(head, None, None), None, *entries, *([None] if entries else []), ("Open Rclone Bisync Manager", "window", None),
            *([("Start the daemon", "start", None)] if can_start else []),
            *([("Sync all now", "all", None)] if jobs else []),
            *([("Resume now", "resume", None)] if is_paused else
              [(PAUSE_ALL, [(text, "pause", choice) for choice, text in PAUSES], None)] if jobs else []),
            None, ("Quit window and icon" + ("" if not running else " (the pause goes on)" if is_paused else " (syncing goes on)"), "quit", None)]


def name_lines(names):
    return [line for heading, some, count in names if count for line in
            [f"{heading}: {files(count)}", *(f"    {n}" for n in some),
             *([f"    … and {count - _shown(some)} more"] if count > _shown(some) else [])]]


def _shown(lines):
    """Lines set in further belong to the name above them."""
    return sum(not n.startswith("    ") for n in lines)


def files(n):
    return "1 file" if n == 1 else f"{n:,} files"


WHY = {      # why a resync is owed: sync.resync_reason, utils._mark_changed_filters
    "record": "rclone's record of the last sync is gone: its cache was emptied, or a folder of this job was changed in the "
              "config. Without it, nobody can tell what was changed, deleted or renamed since.",
    "filters": "The filters of this job were changed. Without a resync, files that are left out from now on would be taken "
               "for deleted ones.",
    "empty": "This job was empty on both sides at its last sync, so rclone has no record to go by.",
    "broken": "rclone broke off in the middle of an earlier run, so its record of the last sync cannot be trusted any more.",
    "asked": "The resync you asked for did not come to its end.",
}
NO_HELP = {"lock": "an earlier run has left a lock", "network": "the other side cannot be reached", "server": "the other side has a problem", "login": "the login is refused"}
_BY = {"newer": "the newer version", "older": "the older version", "larger": "the larger version", "smaller": "the smaller version"}


@dataclass
class Question:
    title: str
    text: str
    yes: str = ""               # empty: nothing to say yes to
    destructive: bool = False
    names: list = field(default_factory=list)       # (heading, names, number of all)
    request: dict = field(default_factory=dict)     # for daemon_client.request_run
    choices: list = field(default_factory=list)     # (mode, label, names): which version wins; none chosen if `chosen` is None
    chosen: str = None
    ask: str = ""               # above the choices
    compare: dict = None        # {local, remote, conf, names}: files of which both versions can be opened


def for_sync_all(status):
    """(jobs to run, jobs left out). One that owes a resync would get back what was deleted: with one press for all, unseen."""
    jobs = (status or {}).get(sp.SYNC_JOBS) or {}
    keys = [j.key for j in jobs_of(status)]
    out = [k for k in keys if jobs[k].get(sp.RESYNC_REASON) and not jobs[k].get(sp.DRY_RUN)]
    return [k for k in keys if k not in out], out


def left_out(runs, of, out):
    """What *Sync all now* did not do, and what to do about it."""
    one = len(out) == 1
    return Question(f"{runs} of {of} jobs run now. {'One was' if one else f'{len(out)} were'} left out",
                    f"{', '.join(out)} {'needs' if one else 'need'} a resync first. That brings back files deleted since the last sync, so it is not done along with "
                    f"the others. Press \"Show what it does…\" at {'the job' if one else 'each of these jobs'} to see the files, and then Resync.\n\n"
                    f"The next planned run does it by itself.")


def _place(p):
    return "the system disk" if p.get("mounted_at") == "/" else f"the drive mounted at {p.get('mounted_at')}"


def _names(p):
    return [(f"Missing in {p['local']}", p.get("here") or [], p.get("here_count") or 0),
            (f"Missing on {p['remote']}", p.get("there") or [], p.get("there_count") or 0)]


def _size(n):
    return f"{n} bytes" if n < 1000 else f"{n / 1000:,.0f} kB" if n < 1e6 else f"{n / 1e6:,.1f} MB"


def _version(v, with_date=True, seconds=False):
    if not v:
        return ""
    return (f"changed {when(v[1])}{str(v[1])[16:19] if seconds else ''}, " if with_date else "") + _size(v[0])


def _differing(p, plan, mode):
    """Each file that differs, with both versions; the winner first once it is known."""
    lines = []
    for d in plan["differ"]:
        loses = {"path1": "local", "path2": "remote"}.get(mode) or (d["loses_by"] if mode else None)
        order = ("local", "remote") if loses != "local" else ("remote", "local")
        lines.append(d["name"])
        a, b = d.get("local"), d.get("remote")
        same_minute = bool(a and b) and when(a[1]) == when(b[1])
        for side in order:
            word = "" if not loses else "replaced:  " if side == loses else "stays:       "
            # A side that keeps no dates gives the time of the upload.
            about = _version(d.get(side), side == "local" or plan["no_date"] != "times", same_minute)
            lines.append(f"    {word}{'this computer' if side == 'local' else p['remote']}" + (f", {about}" if about else ""))
    return lines


def _plan_names(p, plan, mode):
    record = not p.get("problem")
    deleted = set(p.get("here") or ()), set(p.get("there") or ())
    blocks = [("Differs on the two sides", _differing(p, plan, mode), plan["differ_count"])]
    for side, place, gone in (("to_local", "this computer", deleted[0]), ("to_remote", p["remote"], deleted[1])):
        names, count = plan[side], plan[side + "_count"]
        if record:
            back = [n for n in names if n in gone]
            blocks += [(f"Comes back to {place}, deleted or renamed there since the last sync", back, len(back)),
                       (f"New, copied to {place}", [n for n in names if n not in gone], count - len(back))]
        else:
            blocks.append((f"Copied to {place}, which does not have it", names, count))
    return [b for b in blocks if b[2]]


def _comes_back(p, plan):
    """Is a file that is copied one that was deleted or renamed? Where not all names are known: perhaps."""
    here, there = p.get("here") or [], p.get("there") or []
    if len(here) < (p.get("here_count") or 0) or len(there) < (p.get("there_count") or 0) or len(plan["to_local"]) < plan["to_local_count"] \
            or len(plan["to_remote"]) < plan["to_remote_count"]:
        return bool(p.get("here_count") or p.get("there_count"))
    return bool(set(here) & set(plan["to_local"]) or set(there) & set(plan["to_remote"]))


def _count_lines(p, plan):
    lines = []
    for side, place, other in (("to_local", "this computer", p["remote"]), ("to_remote", p["remote"], "this computer")):
        n = plan[side + "_count"]
        if n:
            lines.append(f"•  {files(n)} {'is' if n == 1 else 'are'} only on {other} and will be copied to {place}.")
    n = plan["differ_count"]
    if n:
        lines.append(f"•  {files(n)} {'differs' if n == 1 else 'differ'}. One version stays, and the one it replaces is kept in {p['backup']}.")
    return lines or ["•  Both sides are the same. No file is changed."]


def _no_plan(p):
    """rclone could not be asked: only the rule can be told."""
    mode = str(p.get("resync_mode"))
    winner = _BY.get(mode) or {"path1": f"the version on {p['remote']}", "path2": "the version on this computer"}.get(
        mode, f"what rclone's resync_mode {mode} chooses")
    by_date = f" Where a side keeps no dates of files, the version on {p['remote']} stays instead." if mode in ("newer", "older") else ""
    back = [f"{files(n)} to {place}" for n, place in ((p.get("here_count"), "this computer"), (p.get("there_count"), p["remote"])) if n]
    return [f"What is only on one side is copied to the other{'. That brings back ' + ' and '.join(back) if back else ''}. "
            f"Where a file differs, {winner} stays.{by_date}",
            f"The names of these files could not be looked up: {p.get('plan_problem') or p.get('problem') or 'no reason given'}."]


def resync_question(key, p, purpose="resync"):
    """purpose: resync, restore (bring files back) or fill (one side is empty). `p` is the daemon's preview."""
    if p.get("missing_drive"):
        return Question(f"The drive of {key} is not mounted",
                        f"No drive is mounted at {p['missing_drive']}. A resync now would write the files onto the disk "
                        f"below it. Mount the drive, then try again.")
    if not p.get("backup"):
        return Question(f"{key} cannot be resynced yet",
                        "A resync keeps the old version of each file it replaces, and there is no place for them: every "
                        "folder for that lies inside a synced folder or cannot be written to. Set backup_dir1 (on the "
                        "other side) and backup_dir2 (on this computer) in the resync_options of the job, both outside "
                        "the synced folders.")
    local, remote, plan = p["local"], p["remote"], p.get("plan")
    if purpose == "resync" and p.get("kind") == "same_date":
        return _same_date_question(key, p)
    lines = []
    if purpose == "resync" and p.get("kind") == "empty":
        lines.append("One side is empty or away. This resync would fill it.")
    if purpose == "fill" or purpose == "resync" and p.get("kind") == "empty":
        lines.append(f"{local} lies on {_place(p)}. If another drive or share belongs to one of the two places and is "
                     f"away, cancel: the files would be written to the wrong disk.")
    elif purpose == "resync" and p.get("kind") in NO_HELP and not p.get("reason"):
        lines.append(f"A resync does not help here: {NO_HELP[p['kind']]}, and it would stop at that as well.")
    elif purpose == "resync" and p.get("kind") == "all_changed" and not p.get("reason"):
        lines.append("Why: every file on one side was changed since the last sync, and an ordinary sync stops at that, in case a wrong folder is "
                     "there. If the changes are right, this resync takes them over. It does not know what was deleted, and brings it back.")
    elif purpose == "resync" and p.get("kind") == "record" and not p.get("reason"):
        lines.append("Why: rclone's record of the last sync is damaged, so nobody can tell what was changed or deleted since. Without a resync the job "
                     "stays as it is. It does not know what was deleted, and brings it back.")
    elif purpose == "resync":
        lines.append(f"Why: {WHY[p['reason']]}" if p.get("reason") else
                     {"new": "This job has not been synced yet. Its first run does the same as this resync.",
                      "well": "Not needed: this job is well. An ordinary sync (Sync now) carries over what was changed, deleted or "
                              "renamed. A resync does not know what was deleted, and brings it back.",
                      }.get(p.get("state"), "The last run of this job did not end well, but rclone has not asked for a resync. It helps "
                                            "where a job keeps failing. It does not know what was deleted, and brings it back."))
    title, yes = {"fill": (f"Fill the empty side of {key}?", "Fill it"),
                  "restore": (f"Bring the missing files of {key} back?", "Bring them back"),
                  }.get(purpose, (f"Resync {key}?", "Resync"))
    request = {"resync": True, "looked": p.get("look")}
    if not plan:
        lines += [*_no_plan(p), f"Nothing is deleted. A version that is replaced is kept in {p['backup']}."]
        q = Question(title, "", yes, names=_names(p), request=request)
        # Which files differ is not known, so nothing says that a choice is needless.
        mode, wins = str(p.get("resync_mode")), f"the version on {remote}"
        q.choices = [(m, text, q.names) for m, text in ([(mode, _BY[mode])] if mode in _BY and not p.get("no_dates") else [])
                     + [("path2", "the version on this computer"), ("path1", wins)]]
        q.ask = "Where a file differs, keep:"
        q.chosen = p.get("chosen") or (None if p.get("no_dates") and mode in ("newer", "older") else mode)
        if q.chosen not in [m for m, _, _ in q.choices]:
            q.chosen = None
        q.text = "\n\n".join(lines)
        return q
    lines.append("What it does: it compares both sides as they are now. Nothing is deleted.\n" + "\n".join(_count_lines(p, plan)))
    if plan["to_local_count"] or plan["to_remote_count"]:
        if p.get("problem"):
            lines.append("What you had deleted comes back, and a renamed file is there twice, under both names. Which of the names "
                         "below are such files, and which are new, cannot be told apart now. Delete afterwards what you do not want.")
        elif purpose != "fill" and _comes_back(p, plan):
            lines.append("What you deleted since the last sync comes back, and a renamed file is there twice, under both names."
                         if purpose == "resync" else "A file you had renamed is there twice then, under both names.")
    q = Question(title, "", yes, names=_plan_names({**p, "problem": "x"} if purpose == "fill" else p, plan, plan["mode"]), request=request)
    if plan["differ_count"]:
        q.compare = {"local": local, "remote": remote, "conf": p.get("conf"), "names": [d["name"] for d in plan["differ"]]}
        sides = [("path2", "the version on this computer"), ("path1", f"the version on {remote}")]
        by = [(plan["by"], _BY[plan["by"]] + (" (by the date of the file)" if plan["by"] in ("newer", "older") else ""))] \
            if plan["by"] in _BY else []
        q.choices = [(m, text, _plan_names(p, plan, m)) for m, text in by + sides]
        q.ask = "Where a file differs, keep:"
        q.chosen = plan["mode"]
        undecided = plan["no_date"] and plan["mode"] == "path1" and str(p.get("resync_mode")) != "path1"
        earlier = p.get("chosen") if p.get("chosen") in dict((m, t) for m, t in by + sides) else None
        if plan["no_date"]:
            lines.append(("One of the two sides keeps no dates of files" if plan["no_date"] == "times" else
                          "The settings of this job leave the dates of files out")
                         + ", so nobody can tell which version is newer" + (": you have to choose." if undecided else "."))
            if undecided:
                q.chosen, q.names = None, _plan_names(p, plan, None)
        elif plan["by"] == "newer":
            lines.append("The newer one is told by the date of the file, so a wrong clock lets the wrong one win. If a date below "
                         "looks odd, choose a side.")
        if earlier:
            q.chosen, q.names = earlier, _plan_names(p, plan, earlier)
            lines.append(f"You chose {dict(by + sides)[earlier]} before, and that resync did not come to its end. The next run goes on "
                         f"with that choice unless you make another here.")
        elif undecided and plan["no_date"] == "times":
            lines.append("A resync does not start by itself here: it waits for your choice.")
        else:
            lines.append(f"Where the program has to do a resync without asking, it keeps {dict(by + sides).get(plan['mode'], 'the version the config chooses')}.")
    q.text = "\n\n".join(lines)
    return q


def _same_date_question(key, p):
    """rclone's dry run sees no difference between such files, so the choice is offered by what the last run said."""
    plan, remote = p.get("plan"), p["remote"]
    lines = [p.get("said", "").removeprefix("stopped. ").replace(" Choose in the window which version stays.", "")]
    if plan:
        lines += [x for x in _count_lines(p, plan) if "Both sides are the same" not in x]
    lines.append(f"Nothing is deleted. The side you choose wins for every file that differs, and each replaced version is kept in {p['backup']}.")
    sides = [("path2", "the version on this computer"), ("path1", f"the version on {remote}")]
    q = Question(f"Resync {key}?", "\n\n".join(lines), "Resync", names=_names(p), request={"resync": True, "looked": p.get("look")})
    q.choices = [(m, text, q.names) for m, text in sides]
    q.ask = "Where a file differs, keep:"
    q.chosen = p.get("chosen") if p.get("chosen") in ("path1", "path2") else None
    return q


def by_hand(other):
    return (f"If you emptied it on purpose: delete the files in {other} yourself too. When the first new file is in the folder, choose More, "
            f"Resync once; the job goes on from there. If you do not need the job any more, set active: false in the config file.")


def deletion_question(key, p):
    if p.get("problem"):
        return Question(f"The deletions of {key} cannot be shown", f"{p['problem']}.\n\nSo they cannot be approved here.")
    here, there = p["here_count"], p["there_count"]
    if not here and not there:
        return Question(f"Nothing is missing in {key} any more", "The files are back on both sides. An ordinary sync is "
                        "enough.", "Sync now")
    if p.get("all_gone"):
        place, other = (p["local"], p["remote"]) if here else (p["remote"], p["local"])
        return Question(f"All files of {key} are gone", f"None of the {files(p['total'])} of the last run is left in {place}. rclone does not carry that over "
                        f"to the other side, since a drive that is away looks the same. So it cannot be done here.\n\n{by_hand(other)}")
    lines = [f"{files(n)} of {p['total']} {'is' if n == 1 else 'are'} missing {at}, and will be deleted {other} too."
             for n, at, other in ((here, f"in {p['local']}", f"on {p['remote']}"),
                                  (there, f"on {p['remote']}", f"in {p['local']}")) if n]
    lines.append("No copy is kept by this program. A renamed or moved file counts as missing under its old name.")
    lines.append("If more files are missing when the run starts, nothing is deleted and you are asked again.")
    n = here + there
    return Question(f"Delete {files(n)} of {key} on the other side too?", "\n\n".join(lines),
                    f"Delete {files(n)}", True, _names(p), {"approved": p["id"]})


def stop_question(running, waiting=(), refused=False):
    dropped = (f" What waits now runs after the next start: {', '.join(waiting)}. A resync or a deletion you said yes to has to be asked for again."
               if waiting else "")
    if refused:
        dropped += " The changed config file has an error: the daemon cannot start again before that is repaired."
    if not running:
        return Question("Stop the daemon?", f"No job is synced until it runs again: when you start it here, when this program is opened the next time, or at the "
                        f"next login if you have set that up. To hold the jobs for longer, use Pause all.{dropped}", "Stop", True)
    return Question("Stop while a sync is running?",
                    f"{running} is syncing. It gets 20 seconds to finish, then rclone is stopped, which can take half a minute more. No file is lost by that; "
                    f"the job goes on by itself when the daemon runs again. Until then no job is synced.{dropped}",
                    "Stop", True)


def tail(path, limit=300_000):
    """The end of a log file, whole lines only."""
    try:
        with open(path, "rb") as f:
            size = f.seek(0, 2)
            f.seek(max(0, size - limit))
            text = f.read().decode("utf-8", errors="replace")
    except (OSError, TypeError):
        return ""
    text = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", text)       # rclone's colours
    return text.partition("\n")[2] if size > limit else text
