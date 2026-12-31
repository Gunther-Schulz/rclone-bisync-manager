"""The last runs of each job: what was copied, replaced or deleted where, and what rclone said. The sync writes
them, the window reads them. All of it is taken from rclone's own words; nothing here has a say in a sync, and
what cannot be written is left out."""

import gzip
import hashlib
import json
import logging
import os
import re
import threading
import time
from datetime import datetime, timedelta

from rclone_bisync_manager.back_folders import maybe_group, trimmed
from rclone_bisync_manager import subprocess_executor
from rclone_bisync_manager.config import get_state_dir, options_for
from rclone_bisync_manager.logging_utils import log_error, log_message

KEEP = 20               # runs per job in which something happened
KEEP_TWICE = 100        # and older ones up to so many, while a file of theirs still lies there in two versions
NAMES = 5000            # changes listed per run; their number is always the whole
SILENT = 150            # seconds; rclone reports once a minute, unless the config keeps it from that
WORDS = 200_000         # characters of rclone's words per run
# What matters for a question about a run. Other options are named without their value: it may be a password.
TELLING = ("compare", "conflict_resolve", "conflict_loser", "conflict_suffix", "max_delete", "resync_mode", "resilient",
           "recover", "max_lock", "check_access", "create_empty_src_dirs", "ignore_listing_checksum", "checksum",
           "size_only", "log_level", "dry_run", "max_size", "min_size", "max_age", "min_age", "transfers", "checkers")

_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_LINE = re.compile(r"^(?:\d{4}/\d\d/\d\d \d\d:\d\d:\d\d )?(?:INFO|NOTICE|ERROR|DEBUG|WARNING|CRITICAL)\s*: (.*)$")
_SIDES = re.compile(r'^Synching Path1 "(.*)" with Path2 "(.*)"$')
_ON = re.compile(r"^- Path([12])\s+(Do queued copies to|Resync is copying files to|Queue copy to Path([12])|Renaming Path[12] copy)"
                 r"\s+- (.*)$")
_BOTH = re.compile(r"^- WARNING\s+New or changed in both paths\s+- (.*)$")
_COPIED = re.compile(r"^(.*): (?:Multi-thread )?Copied \(([^()]*(?:\([^()]*\))?[^()]*)\)(?: to: .*)?$")
_LINK = re.compile(r"^(.*): Can't follow symlink without")
_MOVED = re.compile(r"^(.*): Moved \(server-side\)(?: to: .*)?$|^(.*): Moved into backup dir$")
_DELETED = re.compile(r"^(.*): Deleted$")
_LISTED = re.compile(r"^Checks:.*\bListed (\d+)")
_CHECKED = re.compile(r"^Checks:\s+(\d+) /")
_SENT = re.compile(r"^Transferred:\s+([\d.]+ \S*B) / .*?, ([\d.]+) (\S*)B/s")
SIDE = {"1": "remote", "2": "local"}


class Words:
    """Reads rclone's lines as they come. `changes`: [what, side, name] with what = new, replaced, deleted (the
    side it happened on) or conflict (the side whose version got the name)."""

    def __init__(self):
        self.changes, self.count, self.counts = [], 0, {}      # counts: of each kind and side, "new local"
        self.queued = self.copied = self.listed = 0
        self.sent, self.checked, self.fast, self.speed = None, 0, False, 0     # of rclone's report, once a minute unless the config says otherwise
        self.reported = None
        self.started = self.failed_lines = False
        self.links = []         # left out by rclone
        self._side, self._roots, self._moved, self._seen = None, {}, set(), set()

    def _name(self, path):
        for root in self._roots.values():
            if path.startswith(root):
                return path[len(root):]
        return path

    def _add(self, what, side, name):
        if (what, side, name) in self._seen:
            return
        self.count += 1
        self.counts[f"{what} {side}"] = self.counts.get(f"{what} {side}", 0) + 1
        if len(self.changes) < NAMES:
            self._seen.add((what, side, name))
            self.changes.append([what, side, name])

    def hear(self, line):
        line = _ANSI.sub("", line).rstrip("\r\n")
        m = _LISTED.match(line)
        if m:
            self.listed = max(self.listed, int(m[1]))
        m = _CHECKED.match(line)
        if m:
            self.checked = int(m[1])
        m = _SENT.match(line)
        if m:       # a large number moves in large steps, so the speed counts too, but not while it only fades away
            speed = float(m[2]) * 1024 ** " kMGTP".replace("k", "K").find(m[3][:1].upper() or " ")
            self.fast, self.speed = speed >= max(1024, self.speed), speed
            self.sent, self.reported = m[1], time.monotonic()
        m = _LINE.match(line)
        if not m:
            return
        said = m[1]
        on = _ON.match(said)
        if on:
            if on[2].startswith(("Do queued", "Resync is")):
                self._side, self._moved = SIDE.get(on[4].strip()[-1:]), set()
            elif on[2].startswith("Queue copy"):
                self.queued += 1
            else:
                self._add("conflict", SIDE[on[1]], self._name(on[4]))
            return
        sides = _SIDES.match(said)
        if sides:
            self.started = True
            self._roots = {"remote": sides[1], "local": sides[2]}
            return
        m = _LINK.match(said)
        if m:
            if m[1] not in self.links and len(self.links) < 100:
                self.links.append(m[1])
            return
        if self._side is None:
            return
        m = _COPIED.match(said)
        if m:
            self.copied += 1
            old = "replaced" in m[2] or m[1] in self._moved
            return self._add("replaced" if old else "new", self._side, m[1])
        m = _DELETED.match(said)
        if m:
            return self._add("deleted", self._side, m[1])
        m = _MOVED.match(said)
        if m:       # with a backup folder: the old version, before the new one is copied, or before a deletion
            name = m[1] or m[2]
            self._moved.add(name)
            if m[2]:
                self._add("deleted", self._side, name)


# -- on disk
def folder(key=None):
    """All runs, or those of one job. A name can be too long for a folder or hold a slash."""
    base = os.path.join(get_state_dir(), "runs")
    if key is None:
        return base
    plain = re.sub(r"[^\w-]+", "_", key)[:30]
    return os.path.join(base, f"{plain}-{hashlib.sha256(key.encode('utf-8', 'surrogatepass')).hexdigest()[:12]}")


def _write(path, data):
    part = path + ".part"
    try:
        with gzip.open(part, "wt", encoding="utf-8", errors="replace", compresslevel=5) as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(part, path)
    except OSError:
        try:
            os.unlink(part)
        except OSError:
            pass
        raise


def read(path):
    """A kept run, or None where it cannot be read (gone meanwhile, or damaged)."""
    try:
        with gzip.open(path, "rt", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, EOFError, ValueError):
        return None


def files(place):
    """The kept runs in a job's folder, the oldest first."""
    try:
        return [os.path.join(place, n) for n in sorted(os.listdir(place)) if n.endswith((".run", ".quiet"))]
    except OSError:
        return []


def had_good_run(key, local, remote):
    """Does the history hold a run of this job, with these two folders, that worked? A quiet entry does not count: it
    does not say whether it was a dry run, and the first sync of a job is never one."""
    for path in reversed(files(folder(key))):
        run = read(path) if path.endswith(".run") else None
        if run and run.get("result") == "ok" and not run.get("dry") and run.get("local") == local and run.get("remote") == remote:
            return True
    return False


def running(place):
    """What the run that is going on has written down about itself; also one that was cut off (`alive` False)."""
    try:
        with open(os.path.join(place, "now.json"), encoding="utf-8") as f:
            now = json.load(f)
        now["alive"] = _alive(now["pid"], now.get("since"))
        return now
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _since_boot(pid):
    """When a process was started, in the kernel's count. Tells it from a later one with the same number."""
    with open(f"/proc/{pid}/stat") as f:
        return f.read().rsplit(")", 1)[1].split()[19]


def _alive(pid, since):
    try:
        return _since_boot(pid) == since
    except (OSError, IndexError):
        return False


def _shortened(text):
    if len(text) <= WORDS:
        return text
    head, tail = text[:WORDS // 4].rpartition("\n")[0], text[-WORDS * 3 // 4:].partition("\n")[2]
    left_out = text.count("\n") - head.count("\n") - tail.count("\n")
    return f"{head}\n\n[… {left_out} lines left out here …]\n\n{tail}"


def _same_failure(a, b):
    def words(run):
        return re.sub(r"\d+", "#", (run.get("error") or {}).get("message") or "")
    return a["result"] == b.get("result") == "failed" and not a["count"] and not b.get("count") and words(a) == words(b)


def keep(run):
    """Write a finished run down. One without a change is only counted, and so is the same failure again: neither
    may push out the runs in which something happened."""
    place = folder(run["job"])
    os.makedirs(place, mode=0o700, exist_ok=True)
    kept = files(place)
    last = kept[-1] if kept else None
    path = os.path.join(place, datetime.fromisoformat(run["started"]).strftime("%Y%m%d-%H%M%S-%f"))
    if run["result"] == "ok" and not run["count"] and run["kind"] == "sync":
        before = read(last) if last and last.endswith(".quiet") else None
        entry = {k: run[k] for k in ("job", "started", "ended", "local", "remote", "named")}
        entry["dry"], entry["links"] = bool(run.get("dry")), run.get("links") or []
        if before and bool(before.get("dry")) != entry["dry"]:
            before = None
        if before:
            entry.update(started=before["started"], times=before.get("times", 1) + 1)
        return _write(last if before else path + ".quiet", {"result": "quiet", "times": 1, **entry})
    before = read(last) if last and last.endswith(".run") else None
    if before and _same_failure(run, before):
        run.update(first=before.get("first") or before["started"], times=before.get("times", 1) + 1)
        path = last[:-len(".run")]
    _write(path + ".run", run)
    kept = files(place)
    real = [f for f in kept if f.endswith(".run")]
    if len(real) >= KEEP:
        old = kept[:kept.index(real[-KEEP])]
        path, newest = _newest_back(kept) if old else (None, None)
        named = path if newest and _a_day(newest) else None     # the job names its files for a day (brought_back)
        for f in old:
            if f == named:
                continue
            if f in real[-KEEP_TWICE:] and any(_lie_there(names, run["local"]) for names in _conflicts(f)):
                continue        # else the icon turns green over it, and nobody can say any more which version is from where
            os.unlink(f)


_TWICE = {}      # folder of a job: (its kept runs, the conflict copies in them, one tuple per file)


def _conflicts(path):
    """The conflict copies a run made: one tuple of names per file."""
    pairs = {}
    for what, _, name in (read(path) or {}).get("changes") or ():
        if what == "conflict":
            pairs.setdefault(re.sub(r"\d+$", "", name), set()).add(name)
    return {tuple(sorted(names)) for names in pairs.values()}


def _lie_there(names, local):
    return all(os.path.lexists(os.path.join(local, n)) for n in names)


def kept_twice(key, local):
    """Files that lie in two versions in the job's folder, by the kept runs: both sides had changed them. One list
    per file: both names, or only the loser's where the winner kept the old name (conflict_loser). Settled once
    one of them is gone."""
    place = folder(key)
    now = files(place)
    if _TWICE.get(place, (None,))[0] != now:
        _TWICE[place] = (now, sorted(set().union(*map(_conflicts, now))))
    return [list(names) for names in _TWICE[place][1] if _lie_there(names, local)]


def no_times(key, now=None):
    """Are changes that leave the size of a file as it was not seen in this job? Set with `now`; returns whether that is news."""
    path = os.path.join(folder(key), "no-times")
    known = os.path.exists(path)
    if now is None or now == known:
        return known if now is None else False
    if now:
        os.makedirs(folder(key), mode=0o700, exist_ok=True)
        with open(path, "w"):
            pass
    else:
        os.unlink(path)
    return now


_GONE = {}       # folder of a job: (its kept runs, what the newest one that deleted files did)


def deleted_lately(key, now=None):
    """{at, local, remote, names}: how many files the newest such run deleted on which side, if that was within a day."""
    place = folder(key)
    kept = files(place)
    if _GONE.get(place, (None,))[0] != kept:
        found = None
        for path in reversed(kept):
            run = read(path) or {}
            here, there = ((run.get("counts") or {}).get(f"deleted {side}", 0) for side in ("local", "remote"))
            if here or there:
                found = {"at": run.get("ended"), "local": here, "remote": there,
                         "names": sorted(name for what, _, name in run.get("changes") or () if what == "deleted")[:5]}
                break
        _GONE[place] = (kept, found)
    found = _GONE[place][1]
    try:
        return found if found and (now or datetime.now()) - datetime.fromisoformat(found["at"]) < timedelta(days=1) else None
    except (TypeError, ValueError):
        return None


_BACK = {}       # folder of a job: (its kept runs, what the newest resync brought back)


PENDING = "came-back.json"      # what came_back.py noted, until a run that says it is written down
_TRIED = {}     # path: the version of it that was taken up


def pick_up(key, again=False):
    """A resync whose run was never written down (the program was ended, the disk was full) left what came back
    beside the runs: written down as a run of its own. The file stays for the resync that may be done again."""
    place = folder(key)
    path = os.path.join(place, PENDING)
    try:
        version = os.stat(path).st_mtime_ns
    except OSError:
        return
    now = running(place)
    if not again and _TRIED.get(path) == version or now and now["alive"]:     # once for the status, again at each run
        return
    _TRIED[path] = version
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        found = data.get("found") or {}
        if not (found.get("count") or found.get("maybe_count")) or data.get("written"):     # no row that names nothing
            return
        remote, local = data["folders"]
        keep({"job": key, "kind": "resync", "started": data["at"], "ended": data["at"], "result": "cut", "error": None,
              "unwritten": True, "changes": [], "count": 0, "counts": {}, "words": "", "named": True, "local": local,
              "remote": remote, "resync": {**(data.get("about") or {}), "back": found}})
        data["written"] = True
        with open(path + ".part", "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(path + ".part", path)
        _TRIED[path] = os.stat(path).st_mtime_ns
    except Exception as e:      # came_back.py says so at the next resync, and removes it
        log_error(f"The noted names of {key} cannot be written down: {e}")


def _newest_back(kept):
    """(path, run) of the newest resync that has something to say on files that came back, or (None, None) where the
    newest that says anything has nothing."""
    for path in reversed(kept):
        run = read(path) or {}
        back = (run.get("resync") or {}).get("back")
        if run.get("kind") == "resync" and not run.get("dry") and (run.get("result") != "cut" or back):
            copied = any((run.get("counts") or {}).get(f"new {side}") for side in ("local", "remote")) or not run.get("named", True)
            if back and (back.get("count") or back.get("maybe_count") or back.get("record") != "ok" and copied):
                return path, run
            break
    return None, None


def _a_day(run, now=None):
    try:
        return (now or datetime.now()) - datetime.fromisoformat(run["ended"]) < timedelta(days=1)
    except (KeyError, TypeError, ValueError):
        return False


def brought_back(key, now=None):
    """{at, back}: what the newest resync said about files that came back (came_back.Look.result), if that was within a day."""
    pick_up(key)
    place = folder(key)
    kept = files(place)
    if _BACK.get(place, (None,))[0] != kept:
        found = None
        _path, run = _newest_back(kept)
        if run:
            back = run["resync"]["back"]
            maybe = trimmed(maybe_group(back))
            found = {"at": run.get("ended"), "back": {**back, "maybe": [e[0] for e in maybe["names"]], "maybe_folders": maybe["folders"],
                                                      "groups": [trimmed(g) for g in back.get("groups") or ()]}}
        _BACK[place] = (kept, found)
    found = _BACK[place][1]
    try:
        return found if found and (now or datetime.now()) - datetime.fromisoformat(found["at"]) < timedelta(days=1) else None
    except (TypeError, ValueError):
        return None


# -- while a job runs
CURRENT = None      # the recorder of the run that is going on in this process


def names_shown(options):
    """Does rclone name the files it copies, with these options? None: the config does not say, so it can be told to."""
    env = os.environ
    if options.get("quiet") or options.get("use_json_log"):
        return False
    level = options.get("log_level") or env.get("RCLONE_LOG_LEVEL")
    if level:
        return str(level).upper() in ("INFO", "DEBUG")
    if "verbose" in options or env.get("RCLONE_VERBOSE"):
        return options.get("verbose") is not False
    return False if env.get("RCLONE_QUIET") or env.get("RCLONE_USE_JSON_LOG") else None


class Recorder:
    """Follows one run of a job, from before the first rclone to the end. Its errors never reach the sync."""

    def __init__(self, key, context):
        self.key, self.words, self.text = key, Words(), []
        self.lock, self.reading = threading.Lock(), threading.Lock()
        self.kind = "sync"
        self.resync = None      # {why, mode, kept}: what the sync says about its resync
        self.log_path = context.rclone_log_file_path if context.redirect_rclone_log_output else None
        self.log_at, self.live, self.broken, self.length = None, None, False, 0
        self.started, self.begun = datetime.now(), time.monotonic()
        self.moved = (None, self.begun, self.started.isoformat(timespec="seconds"))     # what progress() saw last, and since when
        options = options_for("bisync", context, context.job)
        self.shown = names_shown(options)
        self.about = {"local": os.path.join(context.local_base_path, context.job.local),
                      "remote": f"{context.job.rclone_remote}:{context.job.remote}", "dry": bool(context.dry_run),
                      "options": {k: options[k] for k in TELLING if k in options},
                      "more_options": sorted(k for k in options if k not in TELLING)}
        self.place = folder(key)
        self._safely(self._begin)

    def _safely(self, act):
        if self.broken:
            return
        try:
            act()
        except Exception as e:      # a full disk, a damaged file: the sync goes on without a record
            self.broken = True
            log_error(f"The run of {self.key} cannot be recorded for the window: {e}")

    def _begin(self):
        os.makedirs(self.place, mode=0o700, exist_ok=True)
        earlier = running(self.place)
        if earlier and not earlier["alive"]:
            self._keep_cut_off(earlier)
        pick_up(self.key, again=True)
        now = {"job": self.key, "started": self.started.isoformat(), "pid": os.getpid(), "since": _since_boot(os.getpid()),
               **{k: self.about[k] for k in ("local", "remote", "dry")}}
        with open(os.path.join(self.place, "now.json"), "w", encoding="utf-8") as f:
            json.dump(now, f)
        self.live = open(os.path.join(self.place, "now.log"), "w", encoding="utf-8", errors="replace", buffering=1)

    def _keep_cut_off(self, earlier):
        words = Words()
        try:
            with open(os.path.join(self.place, "now.log"), encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            text = ""
        for line in text.splitlines():
            words.hear(line)
        log = os.path.join(self.place, "now.log")
        ended = os.path.getmtime(log) if os.path.exists(log) else time.time()
        keep({"job": self.key, "kind": earlier.get("kind", "sync"), "started": earlier["started"],
              "ended": datetime.fromtimestamp(ended).isoformat(), "result": "cut", "error": None,
              "changes": words.changes, "count": words.count, "counts": words.counts, "words": _shortened(text), "named": True,
              "local": earlier.get("local"), "remote": earlier.get("remote")})

    def before(self, args):
        """rclone is about to be started with these arguments. Returns those to add: only more words, and only where
        the config says nothing about how much rclone is to say."""
        if "--resync" in args:
            self.kind = "resync"
        self.catch_up()
        self._safely(self._note_log)
        return ["-v"] if self.shown is None else []

    def _note_log(self):
        if self.log_path:
            self.log_at = os.path.getsize(self.log_path) if os.path.exists(self.log_path) else 0

    def hear(self, line):
        def act():
            with self.lock:
                self.text.append(_ANSI.sub("", line))
                self.words.hear(line)
                self.length += len(line)
                if self.live and self.length < 50_000_000:
                    self.live.write(self.text[-1])
        self._safely(act)

    def catch_up(self):
        """rclone writes into its own log file: read on from where the last look ended."""
        def act():
            if self.log_at is None or not os.path.exists(self.log_path):
                return
            with self.reading, open(self.log_path, "rb") as f:
                f.seek(self.log_at)
                new = f.read()
                new = new[:new.rfind(b"\n") + 1]
                self.log_at += len(new)
                for line in new.decode("utf-8", errors="replace").splitlines(True):
                    self.hear(line)
        self._safely(act)

    away = answers = None      # since when the other side does not answer; whether it did when it was asked (see standstill.py)

    def progress(self):
        self.catch_up()
        w = self.words
        now, at = (w.copied, w.queued, w.listed, w.sent, w.checked, w.count), time.monotonic()
        if now != self.moved[0] or w.fast and at - (w.reported or 0) < SILENT:
            self.moved = (now, at, datetime.now().isoformat(timespec="seconds"))
        return {"kind": self.kind, "copied": w.copied, "queued": w.queued, "listed": w.listed, "copying": w._side is not None,
                "still": int(at - self.moved[1]), "since": self.away or self.moved[2], "answers": False if self.away else self.answers,
                "silent": at - (w.reported or self.begun) > SILENT}

    def end(self, result, error=None):
        self.catch_up()

        def act():
            text = "".join(self.text)
            keep({"job": self.key, "kind": self.kind, "started": self.started.isoformat(),
                  "ended": datetime.now().isoformat(), "result": result, "error": error, "changes": self.words.changes,
                  "count": self.words.count, "counts": self.words.counts, "links": self.words.links, "words": _shortened(text), "named": self.shown is not False,
                  "rclone": subprocess_executor.rclone_seen, "resync": self.resync, **self.about})
            back = (self.resync or {}).get("back")
            if not self.about["dry"] and (back or result == "ok") and (back or {}).get("record") != "error":
                try:
                    os.unlink(os.path.join(self.place, PENDING))        # what it held is written down now
                except FileNotFoundError:
                    pass
        self._safely(act)
        self._clean_up()

    def _clean_up(self):
        if self.live:
            self.live.close()
        for name in ("now.json", "now.log"):
            try:
                os.unlink(os.path.join(self.place, name))
            except OSError:
                pass


def begin(key, context):
    """The recorder for a run, or None: then nothing is recorded and the sync goes its way."""
    global CURRENT
    try:
        CURRENT = Recorder(key, context)
    except Exception as e:
        CURRENT = None
        log_message(f"The run of {key} is not recorded for the window: {e}", logging.WARNING)
    return CURRENT


def end(recorder, result, error=None):
    global CURRENT
    CURRENT = None
    if recorder is not None:
        try:
            recorder.end(result, error)
        except Exception as e:
            log_error(f"The run of {recorder.key} was not recorded for the window: {e}")
