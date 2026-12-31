"""Which files a resync brought back: they had been missing on one side since the last good run. It only names them, by
rclone's own lists of that run, which the resync overwrites. Why a file was missing nobody can tell: deleted, renamed,
or a drive that was away."""

import json
import os
import re
from datetime import datetime, timezone

from rclone_bisync_manager import runs
from rclone_bisync_manager.back_folders import by_folder
from rclone_bisync_manager.deletions import _LINE, listing_file
from rclone_bisync_manager.env_helpers import switched_on
from rclone_bisync_manager.logging_utils import log_error
from rclone_bisync_manager.resync_backup import BAD_BYTE, _same_name, as_listed
from rclone_bisync_manager.resync_plan import keeps_dates

NAMES = 1000        # so many names, and so many folder lines, at most are kept; the numbers are always the whole
SIDES = ("local", "remote")
_PARTIAL = re.compile(r"\.[0-9a-f]{8}\.partial$")       # what a copy of rclone's that was cut off leaves
OTHER = {"local": "remote", "remote": "local"}

_ESCAPE = re.compile(rb'\\(?:x([0-9a-f]{2})|u([0-9a-f]{4})|U([0-9a-f]{8})|(.))', re.S)
_LETTERS = dict(zip(b"abfnrtv", b"\a\b\f\n\r\t\v"))
LIKE = 20           # with more new files of one size and second than this, no new name is looked for


def _unquoted(text):
    """A name as rclone's lists quote it (Go's way: \\x07, \\U000e0067), and as its JSON shows it."""
    def plain(m):
        if m[1]:
            return bytes([int(m[1], 16)])
        return chr(int(m[2] or m[3], 16)).encode("utf-8", "replace") if m[2] or m[3] else bytes([_LETTERS.get(m[4][0], m[4][0])])
    return as_listed(os.fsdecode(_ESCAPE.sub(plain, text[1:-1].encode("utf-8", "surrogateescape"))))


def _not_taken(time):
    """The year 1: rclone's lists hold it where no file time was taken, the same for every file."""
    return time.startswith("0001-")


def _checked(data):
    """came-back.json as it was written, else ValueError."""
    try:
        texts = [*data["folders"], *data["maybe"], *(n for m in data["missing"].values() for n in m["name"].values())]
        good = all(isinstance(t, str) for t in texts) and isinstance(data["maybe"], list) and all(
            m["side"] in SIDES and set(m["name"]) == set(SIDES) and isinstance(m["since"], (str, type(None)))
            and all(isinstance(x, str) for s in SIDES for x in (m["old"][s][0], m["old"][s][1])) and len(data["folders"]) == 2
            for m in data["missing"].values())
    except (KeyError, TypeError, IndexError, AttributeError) as e:
        raise ValueError(f"not as it was written ({type(e).__name__})")
    if not good:
        raise ValueError("not as it was written")
    return data


_SIGNS = {**{c: 0x2400 + c for c in range(32)}, 127: 0x2421, 0x201b: None}


def _signed(name):
    """A name without the difference rclone makes between a tab or line break and the sign it writes for it (␉, ␊; over
    SFTP also with ‛ before it). Only to see that two names may be one file, never to pair them."""
    return name.translate(_SIGNS)


def read_list(path):
    """({name: (size, time)}, was every name told from the others?). deletions.read_listing leaves out the names JSON cannot read."""
    names, sure = {}, True
    with open(path, encoding="utf-8", errors="surrogateescape") as f:
        for line in f:
            m = _LINE.match(line.rstrip("\n"))
            if m:
                name = _unquoted(m[5]) if "\\" in m[5] or not m[5].isprintable() else m[5][1:-1]
                sure = sure and name not in names
                names[name] = (m[1], m[4])
    return names, sure


class Look:
    """Made when both sides have been looked at and before rclone resyncs; `result()` after a resync that worked.
    What is missing is written down in between: a resync that is cut off has brought some of it back already, and the
    next one finds it on both sides. `there` holds all names of the remote, also those that a filter hides."""

    def __init__(self, key, remote, local, options, here, there, state, asked):
        self.key, self.remote, self.local, self.options = key, remote, local, options
        self.now = {"local": set(here), "remote": set(there)}
        self.old, self.record, self.since = None, None, None
        self.missing, self.maybe, self.sure = {}, [], True      # sure False: a file may have been missing that is not named
        self.absent = {side: [] for side in SIDES}      # in the record, and not found on that side under that name
        if not asked:       # else the files are back because somebody wanted them
            self._read_record(state)
            self._find()
        self._add_cut_off(asked)
        self._write()

    def _read_record(self, state):
        self._read_lists(state)
        if self.record in ("gone", "other") and not (state.folders.get(self.key) or state.last_good_times.get(self.key)
                                                     or runs.had_good_run(self.key, self.local, self.remote)):
            self.record = None      # a first sync, which has none

    def _read_lists(self, state):
        if state.had_files.get(self.key) is False:
            return      # nothing was there at the last good run
        endings = ('.path2.lst', '.path2.lst-err')
        path = listing_file(self.remote, self.local, self.options, endings, exact_only=True)
        if not path:
            self.record = "other" if listing_file(self.remote, self.local, self.options, endings) else "gone"
            return
        paths = {"local": path, "remote": path.replace(".path2.lst", ".path1.lst")}
        if not os.path.exists(paths["remote"]):
            self.record = "gone"
            return
        at = min(map(os.path.getmtime, paths.values()))
        began = state.good_starts.get(self.key)
        if state.folders.get(self.key) not in (None, [self.remote, self.local]) or (
                began and at < datetime.fromisoformat(began).timestamp() - 2):      # of a run before the last good one
            self.record = "other"
            return
        read = {side: read_list(p) for side, p in paths.items()}
        self.old, self.sure = {side: r[0] for side, r in read.items()}, all(r[1] for r in read.values())
        self.record, self.since = "ok", datetime.fromtimestamp(at).isoformat(timespec="seconds")

    def _there_now(self, side, name):
        return name in self.now[side] or side == "local" and self._on_disk(name)

    def _on_disk(self, name):
        path = os.path.join(self.local, name)       # with `links` rclone calls the link a: a.rclonelink
        return os.path.lexists(path) or name.endswith(".rclonelink") and os.path.islink(path[:-len(".rclonelink")])

    def _find(self):
        if not self.old:
            return
        self.absent = {side: [n for n in self.old[side] if not self._there_now(side, n)] for side in SIDES}
        alike = {_same_name(n): n for n in self.old["remote"]}
        for here in self.old["local"]:
            # A storage can spell a name in its own way (accents), and rclone still pairs the files.
            there = here if here in self.old["remote"] else alike.get(_same_name(here))
            if there is None or _PARTIAL.search(here):
                continue
            name = {"local": here, "remote": there}
            gone = [side for side in SIDES if not self._there_now(side, name[side])]
            if len(gone) == 1:
                self.missing[name[OTHER[gone[0]]]] = {
                    "side": gone[0], "since": self.since, "name": name, "old": {s: self.old[s][name[s]] for s in SIDES}}
        if self.missing:
            # Readme renamed to readme: where rclone takes both for one file, nothing comes back.
            alike = {side: {} for side in SIDES}
            for side in SIDES:
                for n in self.now[side]:
                    alike[side].setdefault(_same_name(n), n)
            for m in self.missing.values():
                m["twin"] = alike[m["side"]].get(_same_name(m["name"][m["side"]]))

    def _file(self):
        return os.path.join(runs.folder(self.key), "came-back.json")

    def _add_cut_off(self, asked):
        try:
            with open(self._file(), encoding="utf-8") as f:
                earlier = _checked(json.load(f))
        except FileNotFoundError:
            return
        except (ValueError, OSError) as e:      # names of an earlier try may be lost with it
            self.sure = False
            log_error(f"The names an earlier resync of {self.key} had noted cannot be read: {e}")
            return self._forget()
        if earlier["folders"] != [self.remote, self.local]:
            return
        maybe = {n for n in earlier["maybe"] if all(self._there_now(s, n) for s in SIDES)}
        for name, m in earlier["missing"].items():
            there = [self._there_now(s, m["name"][s]) or self._there_now(s, name) for s in SIDES]
            if all(there):
                maybe.add(name)     # brought back by that resync, or by somebody who mounted the drive
            elif any(there) and not asked:
                self.missing.setdefault(name, m)
        self.maybe = sorted(maybe)

    def _write(self):
        if not self.missing and not self.maybe:
            return self._forget()
        try:
            self._store({})
        except OSError as e:        # the names are still known to this run
            log_error(f"The files missing in {self.key} cannot be noted; a resync that is cut off now loses them: {e}")

    def _store(self, more):
        path = self._file()
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        with open(path + ".part", "w", encoding="utf-8") as f:
            json.dump({"folders": [self.remote, self.local], "missing": self.missing, "maybe": self.maybe, **more}, f)
        os.replace(path + ".part", path)

    def _forget(self):
        try:
            os.unlink(self._file())
        except FileNotFoundError:
            pass
        except OSError as e:
            log_error(f"The noted names of {self.key} cannot be removed: {e}")

    def hold(self, found, about):
        """After the resync: what it brought back stays on the disk until a run that says it is written down
        (runs.Recorder.end), for a program that is ended before that. False: it could not be written."""
        if found is None:
            self._forget()
            return True
        try:
            self._store({"found": found, "about": about, "at": datetime.now().isoformat()})
        except OSError as e:
            log_error(f"The files the resync of {self.key} brought back cannot be noted: {e}")
            return False
        return True

    def _is_back(self, m, new):
        side = m["side"]
        if not any(n in new[side] and (side == "remote" or BAD_BYTE in n or self._on_disk(n))
                   for n in m["name"].values()):
            return False
        return m.get("twin") is None or m["twin"] in new[side]

    def result(self, run, dates=None):
        """What tray_text.came_back puts into words, or None where there is nothing to say. `dates`: does the remote keep file
        times? None: not asked yet; `run` starts rclone for that."""
        back, sure = {}, self.sure
        if self.missing or any(self.absent.values()):
            path = listing_file(self.remote, self.local, self.options, exact_only=True)
            if not path:
                raise OSError("rclone has left no list of this resync")
            new = {"local": read_list(path)[0], "remote": read_list(path.replace(".path2.lst", ".path1.lst"))[0]}
            back = {name: m for name, m in self.missing.items() if self._is_back(m, new)}
            # Listed there now and not found under that name: rclone spells some names in another way than the disk.
            sure = sure and not any(name not in back and not m.get("twin") and any(n in new[m["side"]] for n in m["name"].values())
                                    for name, m in self.missing.items())
            # Listed now, and not there before under the name the record has, yet paired with no file of the other side:
            # rclone writes a name with a tab or a line break in more than one way.
            paired = {n for m in self.missing.values() for n in m["name"].values()}
            for side in SIDES:
                strange = [n for n in self.absent[side] if n not in paired and not _PARTIAL.search(n)]
                if strange and not {_signed(n) for n in strange}.isdisjoint(map(_signed, new[side])):
                    sure = False
        if not self._compares_dates():
            dates = False
        elif back and dates is None:
            try:
                dates = keeps_dates(self.remote, self.options, run)
            except Exception:       # the names are known all the same
                dates = None
        if dates and any(_not_taken(m["old"][OTHER[m["side"]]][1]) for m in back.values()):
            dates = False
        renamed = self._renamed(back, new) if back and dates and self.old else {}
        groups, every, room = {}, {}, NAMES
        for name, m in sorted(back.items()):
            at = (m["side"], m["since"])
            group = groups.setdefault(at, {"side": m["side"], "since": m["since"], "count": 0, "names": [], "unsure": 0})
            group["count"] += 1
            changed = self._changed(m, new, dates)
            group["unsure"] += changed is None
            every.setdefault(at, []).append((name, changed))
            if room:
                room -= 1
                group["names"].append([name, changed, renamed.get(name)])
        for at, group in groups.items():        # counted over all of them, also where the names are cut
            group["folders"] = by_folder(every[at])[:NAMES]
        if self.record is None and not back and not self.maybe:
            return None
        return {"record": self.record, "since": self.since, "count": len(back), "groups": list(groups.values()),
                "dates": dates, "sure": sure, "maybe": self.maybe[:NAMES], "maybe_count": len(self.maybe),
                "maybe_folders": by_folder([(n, False) for n in self.maybe])[:NAMES]}

    def _compares_dates(self):
        """By the job's options, and by rclone's variables where they reach the lists: not past a `compare` of the job."""
        compare = str(self.options.get("compare") or "")
        off = ("size_only", "checksum", "ignore_times")
        if any(self.options.get(n, False) is not False for n in off):
            return False
        if compare:
            return "modtime" in compare
        if any(switched_on(os.environ.get(f"RCLONE_{n.upper()}", "")) for n in off):
            return False
        compare = os.environ.get("RCLONE_COMPARE", "")
        return "modtime" in compare if compare else True

    @staticmethod
    def _changed(m, new, dates):
        """Was the version that came back worked on since the last good run? None: that cannot be told."""
        side = OTHER[m["side"]]
        now = new[side].get(m["name"][side])
        if now is None:
            return None
        if now[0] != m["old"][side][0]:
            return True
        return not _same_time(now[1], m["old"][side][1]) if dates else None

    def _renamed(self, back, new):
        """{name: the new name beside it}, where just one new file has its size and time."""
        found, taken = {}, {}
        for side in SIDES:
            exact, near = {}, {}
            for n in self.now[side]:
                if n in new[side] and n not in self.old[side] and not _PARTIAL.search(n):
                    size, at = new[side][n]
                    exact.setdefault((size, at), []).append(n)
                    near.setdefault((size, _second(at)), []).append(n)
            for name, m in back.items():
                if m["side"] == side:
                    size, at = m["old"][side]
                    like = exact.get((size, at))
                    if not like:
                        like = [n for s in (-1, 0, 1) for n in near.get((size, _second(at) + s), ())]
                        like = [n for n in like if _same_time(new[side][n][1], at)] if len(like) <= LIKE else []
                    if len(like) == 1:
                        found[name] = like[0]
                        taken[like[0]] = taken.get(like[0], 0) + 1
        return {name: n for name, n in found.items() if taken[n] == 1}


def _same_time(a, b):
    """Two times of rclone's lists, held against each other as exactly as the coarser one is."""
    if _not_taken(a) or _not_taken(b):
        return False
    if a == b:
        return True
    try:
        (at, fine), (bt, fine_b) = _parts(a), _parts(b)
    except ValueError:
        return False
    return abs(at - bt) < 10 ** (9 - min(fine, fine_b))


def _second(text):
    try:
        return _parts(text)[0] // 10 ** 9
    except ValueError:
        return 0


def _parts(text):
    """(nanoseconds, digits behind the second that say something)"""
    seconds, _, rest = text.partition(".")
    fraction = rest[:9].ljust(9, "0")
    zone = datetime.strptime(text[-5:], "%z").utcoffset()
    at = datetime.fromisoformat(seconds[:19]).replace(tzinfo=timezone.utc) - zone
    return int(at.timestamp()) * 10 ** 9 + int(fraction), len(fraction.rstrip("0"))
