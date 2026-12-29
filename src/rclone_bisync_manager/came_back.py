"""Which files a resync brought back: they had been missing on one side since the last good run. It only names them, by
rclone's own lists of that run, which the resync overwrites. Why a file was missing nobody can tell: deleted, renamed,
or a drive that was away."""

import json
import os
import re
from datetime import datetime, timezone

from rclone_bisync_manager import runs
from rclone_bisync_manager.deletions import listing_file, read_listing
from rclone_bisync_manager.resync_backup import _same_name
from rclone_bisync_manager.resync_plan import keeps_dates

NAMES = 1000        # so many at most are kept; the numbers are always the whole
SIDES = ("local", "remote")
_PARTIAL = re.compile(r"\.[0-9a-f]{8}\.partial$")       # what a copy of rclone's that was cut off leaves
OTHER = {"local": "remote", "remote": "local"}


class Look:
    """Made when both sides have been looked at and before rclone resyncs; `result()` after a resync that worked.
    What is missing is written down in between: a resync that is cut off has brought some of it back already, and the
    next one finds it on both sides. `there` holds all names of the remote, also those that a filter hides."""

    def __init__(self, key, remote, local, options, here, there, state, asked):
        self.key, self.remote, self.local, self.options = key, remote, local, options
        self.now = {"local": set(here), "remote": set(there)}
        self.old, self.record, self.since = None, None, None
        self.missing, self.maybe = {}, []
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
        self.old = {side: read_listing(p) for side, p in paths.items()}
        self.record, self.since = "ok", datetime.fromtimestamp(at).isoformat(timespec="seconds")

    def _there_now(self, side, name):
        return name in self.now[side] or side == "local" and os.path.lexists(os.path.join(self.local, name))

    def _find(self):
        if not self.old:
            return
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
                earlier = json.load(f)
            if earlier["folders"] != [self.remote, self.local]:
                return
        except (FileNotFoundError, ValueError, KeyError, TypeError):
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
        path = self._file()
        if not self.missing and not self.maybe:
            return self._forget()
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        with open(path + ".part", "w", encoding="utf-8") as f:
            json.dump({"folders": [self.remote, self.local], "missing": self.missing, "maybe": self.maybe}, f)
        os.replace(path + ".part", path)

    def _forget(self):
        try:
            os.unlink(self._file())
        except FileNotFoundError:
            pass

    def _is_back(self, m, new):
        side = m["side"]
        if not any(n in new[side] and (side == "remote" or os.path.lexists(os.path.join(self.local, n)))
                   for n in m["name"].values()):
            return False
        return m.get("twin") is None or m["twin"] in new[side]

    def result(self, run):
        """What tray_text.came_back puts into words, or None where there is nothing to say. `run` starts rclone."""
        back = {}
        if self.missing:
            path = listing_file(self.remote, self.local, self.options, exact_only=True)
            if not path:
                raise OSError("rclone has left no list of this resync")
            new = {"local": read_listing(path), "remote": read_listing(path.replace(".path2.lst", ".path1.lst"))}
            back = {name: m for name, m in self.missing.items() if self._is_back(m, new)}
        dates = bool(back) and self._compares_dates() and keeps_dates(self.remote, self.options, run) is True
        renamed = self._renamed(back, new) if dates and self.old else {}
        groups, room = {}, NAMES
        for name, m in sorted(back.items()):
            group = groups.setdefault((m["side"], m["since"]), {"side": m["side"], "since": m["since"], "count": 0, "names": []})
            group["count"] += 1
            if room:
                room -= 1
                group["names"].append([name, self._changed(m, new, dates), renamed.get(name)])
        self._forget()
        if self.record is None and not back and not self.maybe:
            return None
        return {"record": self.record, "since": self.since, "count": len(back), "groups": list(groups.values()),
                "dates": dates, "maybe": self.maybe[:NAMES], "maybe_count": len(self.maybe)}

    def _compares_dates(self):
        compare = str(self.options.get("compare") or "")
        return ("modtime" in compare if compare else True) and not any(
            self.options.get(n, False) is not False for n in ("size_only", "checksum", "ignore_times"))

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
            by_size = {}
            for n in self.now[side]:
                if n in new[side] and n not in self.old[side] and not _PARTIAL.search(n):
                    by_size.setdefault(new[side][n][0], []).append(n)
            for name, m in back.items():
                if m["side"] == side:
                    size, at = m["old"][side]
                    like = [n for n in by_size.get(size, ()) if _same_time(new[side][n][1], at)]
                    if len(like) == 1:
                        found[name] = like[0]
                        taken[like[0]] = taken.get(like[0], 0) + 1
        return {name: n for name, n in found.items() if taken[n] == 1}


def _same_time(a, b):
    """Two times of rclone's lists, held against each other as exactly as the coarser one is."""
    if a == b:
        return True
    try:
        (at, fine), (bt, fine_b) = _parts(a), _parts(b)
    except ValueError:
        return False
    return abs(at - bt) < 10 ** (9 - min(fine, fine_b))


def _parts(text):
    """(nanoseconds, digits behind the second that say something)"""
    seconds, _, rest = text.partition(".")
    fraction = rest[:9].ljust(9, "0")
    zone = datetime.strptime(text[-5:], "%z").utcoffset()
    at = datetime.fromisoformat(seconds[:19]).replace(tzinfo=timezone.utc) - zone
    return int(at.timestamp()) * 10 ** 9 + int(fraction), len(fraction.rstrip("0"))
