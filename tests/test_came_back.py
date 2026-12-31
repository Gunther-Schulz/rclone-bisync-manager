"""Which files a resync brought back (came_back.py): named by rclone's lists, never guessed."""
import json
import os
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from rclone_bisync_manager import came_back, runs, sync, tray_runs, tray_text
from rclone_bisync_manager.back_folders import trimmed as came_back_trimmed
from rclone_bisync_manager.sync_state_store import SyncState

T1, T2 = "2026-12-01T10:00:00.123456789+0000", "2026-12-02T10:00:00.000000000+0000"


class Job:
    """A job with rclone's lists in a folder of its own; `there` and the local folder are what is found now."""

    def __init__(self, tmp_path, monkeypatch):
        self.local, self.remote, self.lists = str(tmp_path / "job"), "far:data", tmp_path / "lists"
        os.makedirs(self.local); self.lists.mkdir()
        monkeypatch.setattr(runs, "get_state_dir", lambda: str(tmp_path / "state"))
        monkeypatch.setattr(came_back, "keeps_dates", lambda *a: self.dates)
        self.dates, self.options, self.state = True, {"workdir": str(self.lists)}, SyncState()
        self.state.folders["j"] = [self.remote, self.local]
        self.there = set()

    def list(self, here, there, ending=".lst", name=None):
        base = name or "far_data.." + self.local.strip("/").replace("/", "_")
        for n, files in ((1, there), (2, here)):
            (self.lists / f"{base}.path{n}{ending}").write_text("# bisync\n" + "".join(
                f"- {size:8} - - {at} {json.dumps(f, ensure_ascii=False)}\n" for f, (size, at) in files.items()))

    def put(self, *names):
        for n in names:
            path = os.path.join(self.local, n); os.makedirs(os.path.dirname(path), exist_ok=True); open(path, "w").close()

    def look(self, here=None, asked=False):
        here = here if here is not None else [os.path.relpath(os.path.join(r, f), self.local) for r, _, fs in os.walk(self.local) for f in fs]
        return came_back.Look("j", self.remote, self.local, self.options, here, self.there, self.state, asked)


@pytest.fixture
def job(tmp_path, monkeypatch):
    return Job(tmp_path, monkeypatch)


def names(found):
    return {n[0]: (g["side"], n[1], n[2]) for g in found["groups"] for n in g["names"]}


def five(job, size=5):
    """a gone here, b gone there, c gone on both, d on both, e renamed here to e2."""
    old = {n: (size + i, T1) for i, n in enumerate("abcde")}
    job.list(old, old)
    job.put("b", "d", "e2"); job.there = {"a", "d", "e"}
    new = {**{n: old[n] for n in "abde"}, "e2": old["e"]}
    return old, new


def test_names_just_what_came_back(job):
    _, new = five(job)
    look = job.look(); job.put("a", "e"); job.list(new, new)
    found = look.result(None)
    assert names(found) == {"a": ("local", False, None), "b": ("remote", False, None), "e": ("local", False, "e2")}
    assert found["count"] == 3 and found["record"] == "ok" and not found["maybe"]
    assert look.hold(found, {}) and json.load(open(look._file()))["found"]["count"] == 3     # until a run says it is written down


def test_the_record_that_an_abort_left_counts(job):
    old, new = five(job)
    for f in list(job.lists.iterdir()):
        f.rename(str(f) + "-err")
    look = job.look(); job.put("a", "e"); job.list(new, new)
    assert set(names(look.result(None))) == {"a", "b", "e"}


def test_what_the_resync_did_not_bring_is_not_named(job):
    _, new = five(job)
    look = job.look(); del new["a"], new["b"]; job.put("e"); job.list(new, new)
    assert set(names(look.result(None))) == {"e"}


def test_changed_on_the_side_that_still_had_it(job):
    _, new = five(job)
    look = job.look(); job.put("a", "e"); new["a"], new["b"] = (99, T2), (6, T2); job.list(new, new)
    found = names(look.result(None))
    assert found["a"][1] is True and found["b"][1] is True


@pytest.mark.parametrize("dates,options", [(False, {}), (None, {}), (True, {"compare": "size,checksum"}), (True, {"size_only": None})])
def test_without_file_times_only_another_size_is_a_change(job, dates, options):
    _, new = five(job); job.dates = dates; job.options.update(options)
    look = job.look(); job.put("a", "e"); new["a"], new["b"] = (99, T2), (6, T2); job.list(new, new)
    found = look.result(None)
    assert names(found) == {"a": ("local", True, None), "b": ("remote", None, None), "e": ("local", None, None)}
    assert "cannot be told" in " ".join(tray_text.came_back(found, "far:data"))


def test_a_name_the_other_side_spells_differently_is_no_question_of_file_times():
    found = {"record": "ok", "since": T1[:19], "dates": True, "sure": True, "maybe": [], "maybe_count": 0, "count": 2,
             "groups": [{"side": "local", "since": T1[:19], "count": 2, "names": [["a", False, None], ["caf\u00e9", None, None]]}]}
    said = " ".join(tray_text.came_back(found, "far:data"))
    assert "could not be asked" not in said and "no file of exactly that name" in said and "some of them" in said
    found["groups"][0].update(count=1, names=[["caf\u00e9", None, None]])
    assert "Whether they were changed meanwhile cannot be told: the other side lists no file" in " ".join(tray_text.came_back(found, "far:data"))


@pytest.mark.parametrize("env", [{"RCLONE_SIZE_ONLY": "true"}, {"RCLONE_CHECKSUM": "1"}, {"RCLONE_IGNORE_TIMES": "true"},
                                 {"RCLONE_COMPARE": "size"}])
def test_the_environment_can_take_the_file_times_away(job, monkeypatch, env):
    for n, v in env.items():
        monkeypatch.setenv(n, v)
    none = "0001-01-01T00:00:00.000000000+0000"      # what rclone's lists then hold for every file
    old = {"a": (5, none), "d": (6, none)}
    job.list(old, old); job.put("d"); job.there = set(old); look = job.look(); job.put("a"); job.list(old, old)
    found = look.result(None)
    assert names(found) == {"a": ("local", None, None)} and found["dates"] is False


@pytest.mark.parametrize("env,options", [({"RCLONE_SIZE_ONLY": "false"}, {}), ({"RCLONE_COMPARE": "size,modtime"}, {}),
                                         ({"RCLONE_COMPARE": "size"}, {"compare": "size,modtime"}),
                                         ({"RCLONE_SIZE_ONLY": "true"}, {"compare": "size,modtime,checksum"})])
def test_an_environment_that_leaves_the_file_times(job, monkeypatch, env, options):
    for n, v in env.items():
        monkeypatch.setenv(n, v)
    job.options.update(options); _, new = five(job)
    look = job.look(); job.put("a", "e"); job.list(new, new)
    assert names(look.result(None))["a"] == ("local", False, None)


def test_a_time_that_was_not_taken_says_nothing(job):
    none = "0001-01-01T00:00:00.000000000+0000"
    assert not came_back._same_time(none, none)
    old = {"a": (5, none), "d": (6, none)}
    job.list(old, old); job.put("d"); job.there = set(old); look = job.look(); job.put("a"); job.list(old, old)
    found = look.result(None)
    assert names(found) == {"a": ("local", None, None)} and found["dates"] is False


def test_times_that_a_list_holds_less_exactly_are_the_same():
    assert came_back._same_time(T1, "2026-12-01T10:00:00.000000000+0000")
    assert came_back._same_time(T1, "2026-12-01T10:00:00.123000000+0000")
    assert not came_back._same_time(T1, "2026-12-01T10:00:01.123456789+0000")
    assert not came_back._same_time(T1, "2026-12-01T10:00:00.123456788+0000")


def test_two_files_that_could_be_the_new_name_are_no_answer(job):
    old, new = five(job); job.put("e3"); new["e3"] = old["e"]
    look = job.look(); job.put("a", "e"); job.list(new, new)
    assert names(look.result(None))["e"] == ("local", False, None)


def test_a_half_copied_file_is_no_new_name(job):
    old, new = five(job); os.rename(f"{job.local}/e2", f"{job.local}/e.ac63464c.partial"); new["e.ac63464c.partial"] = new.pop("e2")
    look = job.look(); job.put("a", "e"); job.list(new, new)
    assert names(look.result(None))["e"] == ("local", False, None)


def test_a_half_copied_file_is_no_file_that_came_back(job):
    old = {"big.dat.30c4a418.partial": (5, T1), "d": (6, T1)}
    job.list(old, old); job.put("d"); job.there = set(old)
    assert not job.look().missing


def test_a_renamed_folder_of_many_files_of_one_size_takes_no_time(job):
    n = 4000
    old = {f"a/{i}": (0, f"2026-12-01T10:{i // 60 % 60:02}:{i % 60:02}.{i:09}+0000") for i in range(n)}
    renamed = {"b" + name[1:]: v for name, v in old.items()}
    job.list(old, old); job.put(*renamed); job.there = set(old); look = job.look(); job.put(*old); job.list({**old, **renamed}, {**old, **renamed})
    begun = time.monotonic(); found = look.result(None)
    assert found["count"] == n and time.monotonic() - begun < 5
    assert found["groups"][0]["names"][0] == ["a/0", False, "b/0"]


def test_many_of_one_size_and_second_name_no_new_name(job):
    old = {f"a/{i}": (0, f"2026-12-01T10:00:00.{i + 1:09}+0000") for i in range(3000)}
    coarse = {"b" + name[1:]: (0, "2026-12-01T10:00:00.000000000+0000") for name in old}
    job.list(old, old); job.put(*coarse); job.there = set(old); look = job.look(); job.put(*old); job.list({**old, **coarse}, {**old, **coarse})
    begun = time.monotonic(); found = look.result(None)
    assert time.monotonic() - begun < 5 and found["groups"][0]["names"][0][2] is None


@pytest.mark.parametrize("quoted,name", [(r'"a\x07b"', "a\x07b"), (r'"f\U000e0067"', "f\U000e0067"), (r'"q\"\\n"', 'q"\\n'), (r'"t\tb"', "t\tb"),
                                         (r'"b\xffc"', "b\ufffdc"), ('"plain é"', "plain é"), (r'"\u200b"', "\u200b")])
def test_names_as_rclone_quotes_them(tmp_path, quoted, name):
    (tmp_path / "l").write_text(f"- 5 - - {T1} {quoted}\n", encoding="utf-8")
    assert came_back.read_list(tmp_path / "l") == ({name: ("5", T1)}, True)


def test_a_link_that_came_back(job):
    old = {"lnk.rclonelink": (5, T1), "d": (6, T1)}
    job.list(old, old); job.put("d"); job.there = set(old)
    look = job.look(); os.symlink("d", f"{job.local}/lnk"); job.list(old, old)
    assert set(names(look.result(None))) == {"lnk.rclonelink"}


def test_none_is_said_only_where_it_is_certain(job):
    old = {"a": (5, T1), "d": (6, T1)}
    job.list(old, old); job.put("a", "d"); job.there = set(old)
    for dates in (None, True, False):
        assert "none of them had been missing" in tray_text.came_back(job.look().result(None, dates), "r")[0]
    os.unlink(f"{job.local}/a"); found = job.look().result(None)        # missing, and not seen to come back
    assert not found["groups"] and "cannot be told for certain" in tray_text.came_back(found, "r")[0]


def test_the_names_stay_when_file_times_cannot_be_asked(job, monkeypatch):
    _, new = five(job)
    look = job.look(); job.put("a", "e"); job.list(new, new)
    monkeypatch.setattr(came_back, "keeps_dates", lambda *a: 1 / 0)
    found = look.result(None)
    assert names(found)["a"] == ("local", None, None) and "could not be asked" in " ".join(tray_text.came_back(found, "r"))


def test_file_times_are_not_asked_twice(job, monkeypatch):
    _, new = five(job)
    look = job.look(); job.put("a", "e"); job.list(new, new)
    monkeypatch.setattr(came_back, "keeps_dates", lambda *a: 1 / 0)
    assert names(look.result(None, True))["e"] == ("local", False, "e2")


def test_a_file_that_a_filter_hides_was_not_missing(job):
    old, new = five(job); job.put("a")
    look = job.look(here=["b", "d", "e2"]); job.put("e"); job.list(new, new)
    assert "a" not in names(look.result(None))


def test_only_the_case_was_changed_and_the_cloud_takes_both_for_one(job):
    old = {"Readme": (5, T1), "d": (6, T1)}
    job.list(old, old); job.put("Readme"); job.there = {"readme"}
    look = job.look(); job.list(old, old)
    assert look.missing and names(look.result(None)) == {}


def test_a_name_with_accents_that_each_side_spells_its_own_way(job):
    here, there = "caf\u00e9", "cafe\u0301"
    job.list({here: (5, T1), "d": (6, T1)}, {there: (5, T1), "d": (6, T1)}); job.put("d"); job.there = {there, "d"}
    look = job.look(); job.put(there); job.list({there: (5, T1)}, {there: (5, T1)})
    assert set(names(look.result(None))) == {there}


def test_asked_for_by_somebody(job):
    five(job)
    look = job.look(asked=True)
    assert look.result(None) is None and not os.path.exists(look._file())


@pytest.mark.parametrize("known", [True, False])
def test_no_record(job, known):
    if not known:
        job.state.folders.clear()       # a first sync
    found = job.look().result(None)
    assert (found or {}).get("record") == ("gone" if known else None)
    if known:
        assert tray_text.came_back(found, "far:data") == ["Nobody can tell whether a deleted file is among the files the resync copied: rclone's record of the last sync is gone."]


def test_a_record_that_is_not_this_jobs(job):
    old, _ = five(job); job.state.folders["j"] = ["far:elsewhere", job.local]
    assert job.look().result(None)["record"] == "other"
    job.state.folders["j"] = [job.remote, job.local]
    for f in list(job.lists.iterdir()):
        f.unlink()
    job.list(old, old, name="t_remote_data.." + job.local.strip("/").replace("/", "_"))      # an alias: named after its target
    found = job.look().result(None)
    assert found["record"] == "other" and not found["groups"] and "cannot be matched" in tray_text.came_back(found, "r")[0]


def test_a_record_from_before_the_last_good_run(job):
    five(job); job.state.good_starts["j"] = datetime.fromtimestamp(time.time() + 60).isoformat()
    assert job.look().result(None)["record"] == "other"
    job.state.good_starts["j"] = datetime.fromtimestamp(time.time() - 60).isoformat()
    assert job.look().result(None)["record"] == "ok"


def test_a_job_that_was_empty_says_nothing(job):
    job.state.had_files["j"] = False
    assert job.look().result(None) is None


def test_a_resync_that_was_cut_off(job):
    old, new = five(job)
    job.look()                          # the first try is killed: a has come back, e has not
    job.put("a")
    look = job.look(); job.put("e"); job.list(new, new)
    found = look.result(None)
    assert set(names(found)) == {"b", "e"} and found["maybe"] == ["a"]
    said = " ".join(tray_text.came_back(found, "far:data"))
    assert "1 file may have come back in a resync that was cut off: a." in said


def test_after_a_cut_off_what_is_still_missing_is_known_without_a_record(job):
    _, new = five(job); job.look()
    for f in list(job.lists.iterdir()):
        f.unlink()
    look = job.look(); job.put("a", "e"); job.list(new, new)
    found = look.result(None)
    assert found["record"] == "gone" and set(names(found)) == {"a", "b", "e"}
    assert "another deleted file" in " ".join(tray_text.came_back(found, "far:data"))


def test_the_cut_off_try_of_other_folders_says_nothing(job):
    five(job); path = job.look()._file(); data = json.load(open(path)); data["folders"] = ["x:", "/y"]; json.dump(data, open(path, "w"))
    job.put("a")
    assert job.look().maybe == []


def test_many_names_are_cut_and_the_number_is_not(job, monkeypatch):
    monkeypatch.setattr(came_back, "NAMES", 3)
    old = {f"f{i}": (i, T1) for i in range(9)}
    job.list(old, old); job.there = set(old); look = job.look(); job.put(*old); job.list(old, old)
    found = look.result(None)
    assert found["count"] == found["groups"][0]["count"] == 9 and len(found["groups"][0]["names"]) == 3
    assert "and 6 more" in "\n".join(tray_runs._back_lines({"remote": "far:data"}, found))


def test_no_word_says_that_somebody_deleted_them(job):
    _, new = five(job)
    look = job.look(); job.put("a", "e"); job.list(new, new)
    said = " ".join(tray_text.came_back(look.result(None), "far:data"))
    assert "had been missing on this computer" in said and "you deleted" not in said and "nobody can tell" in said


def test_an_error_does_not_stop_the_resync(monkeypatch):
    monkeypatch.setattr(came_back, "Look", lambda *a: 1 / 0)
    context = SimpleNamespace(job=None, force_resync=False, recorder=SimpleNamespace(resync={"why": "filters"}))
    monkeypatch.setattr(sync, "options_for", lambda *a: {}); 
    back = sync.look_what_is_missing("j", "r:", "/l", context, {"here": [], "there": []})
    sync.note_what_came_back("j", back, context)
    assert back is None and context.recorder.resync["back"] == {"record": "error"}


def test_the_log_page_names_them_also_when_the_run_failed_afterwards(job):
    _, new = five(job)
    look = job.look(); job.put("a", "e"); job.list(new, new)
    run = {"job": "j", "kind": "resync", "started": "2026-12-29T10:00:00", "ended": "2026-12-29T10:01:00", "result": "failed", "error": None,
           "changes": [], "count": 0, "counts": {}, "local": job.local, "remote": job.remote, "resync": {"why": "filters", "mode": "newer", "back": look.result(None)}}
    page = tray_runs.describe(run)
    assert "2 files had been missing on this computer" in page and "    e (now also there as e2)" in page


def test_the_job_says_it_for_a_day(job):
    _, new = five(job)
    look = job.look(); job.put("a", "e"); job.list(new, new)
    runs.keep({"job": "j", "kind": "resync", "started": "2026-12-29T10:00:00", "ended": "2026-12-29T10:01:00", "result": "ok", "changes": [], "count": 3,
               "counts": {"new local": 2}, "local": job.local, "remote": job.remote, "resync": {"why": "filters", "back": look.result(None)}})
    now = datetime(2026, 12, 29, 12)
    told = runs.brought_back("j", now)
    assert told["back"]["count"] == 3 and runs.brought_back("j", datetime(2026, 12, 31)) is None
    view = tray_text.job_view("j", {"sync_status": "COMPLETED", "resync_status": "COMPLETED", "last_sync": "2026-12-29T10:01:00", "last_good": "2026-12-29T10:01:00",
                                    "local": job.local, "remote": job.remote, "brought_back": told}, {}, now)
    assert view.state == "ok" and "A resync ran at 10:01. 2 files that had been missing on this computer" in view.text


def moved_away(job, names):
    """`names` and d were there at the last good run; all but d are gone here, and back after the resync."""
    old = {n: (5, T1) for n in [*names, "d"]}
    job.list(old, old); job.put("d"); job.there = set(old); look = job.look(); job.put(*names); job.list(old, old)
    return old, look


def test_a_folder_that_came_back_is_one_line_with_its_number(job):
    names = [f"photos/2019/{i:02}.jpg" for i in range(12)] + ["photos/2019/raw/a", "letters/x", "top.txt"]
    _, look = moved_away(job, names)
    found = look.result(None)
    assert found["groups"][0]["folders"] == [["", 1, 0], ["letters", 1, 0], ["photos/2019", 13, 0]]
    said = tray_text.came_back(found, "far:data")[0]
    assert "are back: 13 files in photos/2019, letters/x, top.txt." in said
    assert "came back whole" not in said


def test_the_folders_are_counted_over_all_files_also_where_the_names_are_cut(job, monkeypatch):
    monkeypatch.setattr(came_back, "NAMES", 3)
    _, look = moved_away(job, [f"a/{i}" for i in range(5)] + [f"b/{i}" for i in range(7)])
    found = look.result(None)
    assert found["groups"][0]["folders"] == [["a", 5, 0], ["b", 7, 0]]
    assert "are back: 7 files in b, 5 files in a." in tray_text.came_back(found, "r")[0]
    run = {"remote": "r", "local": job.local, "resync": {"back": found}}
    (_, lines), = tray_runs.back_tree(run)
    assert [(t, len(n)) for t, _, n in lines] == [("5 files in a", 4), ("7 files in b", 1)]
    assert lines[1][2] == ["… and 7 more, whose names are not kept"]


def test_more_folders_than_are_shown_are_marked_as_more(job):
    _, look = moved_away(job, [f"f{i}/{j}" for i in range(7) for j in range(2)])
    found = look.result(None)
    assert tray_text.came_back(found, "r")[0].endswith("2 files in f4 …")
    short = came_back_trimmed(found["groups"][0])
    assert len(short["folders"]) == 5 and short["count"] == 14
    assert tray_text.came_back({**found, "groups": [short]}, "r") == tray_text.came_back(found, "r")


def test_changed_files_are_counted_at_their_folder(job):
    names = ["a/1", "a/2", "a/3"]
    old, look = moved_away(job, names)
    new = {**old, "a/1": (99, T2)}
    job.list(new, new)
    assert "3 files in a (1 of them changed since on far:data)." in tray_text.came_back(look.result(None), "far:data")[0]


def test_what_may_have_come_back_is_grouped_too(job):
    old = {n: (5, T1) for n in ["a/1", "a/2", "d"]}
    job.list(old, old); job.put("d"); job.there = set(old); job.look()      # cut off
    job.put("a/1", "a/2")
    found = job.look().result(None)
    assert "may have come back in a resync that was cut off: 2 files in a." in " ".join(tray_text.came_back(found, "r"))
    page = "\n".join(tray_runs._back_lines({"remote": "r"}, found))
    assert "2 files in a:" in page and "none of them had been missing" not in page


def test_the_tree_of_the_log_page(job):
    names = ["one/a", "one/sub/b", "odd #?% \u00e9/c", "bad\ufffd/e", "top"]
    _, look = moved_away(job, names)
    run = {"job": "j", "kind": "resync", "result": "ok", "local": job.local, "remote": "r", "resync": {"why": "filters", "back": look.result(None)}}
    (heading, lines), = tray_runs.back_tree(run)
    assert heading.startswith("5 files had been missing on this computer since the sync of")
    lines = {t: (p, n) for t, p, n in lines}
    assert lines["1 file directly in the job's folder"] == (job.local, ["top"])
    assert lines["2 files in one"] == (os.path.join(job.local, "one"), ["a", "sub/b"])
    assert lines["1 file in odd #?% \u00e9"][0] == os.path.join(job.local, "odd #?% \u00e9")
    assert lines["1 file in bad\ufffd (this folder's name is not text, so it cannot be opened from here)"][0] is None
    page = tray_runs.describe(run, names=False)
    assert "The list above has the names" in page and "    top" not in page and "\n  2 files in one\n" in page
    assert "    one/sub/b" in tray_runs.describe(run)


def context(broken=False, counts=None):
    recorder = SimpleNamespace(resync={"why": "filters", "mode": "newer"}, shown=True, catch_up=lambda: None, broken=broken,
                               words=SimpleNamespace(counts=counts or {}))
    return SimpleNamespace(recorder=recorder, force_resync=False, job=SimpleNamespace(rclone_remote="far", remote="data"))


def came_back_here(job):
    """a gone here and back; the lookup made, the resync done."""
    old = {n: (5, T1) for n in "ad"}
    job.list(old, old); job.put("d"); job.there = set(old); look = job.look(); job.put("a"); job.list(old, old)
    return look


@pytest.mark.parametrize("counts", [{}, {"new local": 1}])
def test_a_run_that_cannot_be_recorded_says_neither_none_nor_the_log_page(job, counts):
    look = came_back_here(job); c = context(broken=True, counts=counts)
    sync.note_what_came_back("j", look, c)
    said = sync._brought_back(c)
    assert "1 file that had been missing" in said and "a" in said
    assert "No file was missing" not in said and "The Log page names them" not in said and "could not be written down" in said


def test_names_that_cannot_be_written_are_still_told(job, monkeypatch):
    old = {n: (5, T1) for n in "ad"}
    job.list(old, old); job.put("d"); job.there = set(old)
    monkeypatch.setattr(came_back.Look, "_store", lambda *a: (_ for _ in ()).throw(OSError(28, "No space left on device")))
    look = job.look(); job.put("a"); job.list(old, old); c = context()
    sync.note_what_came_back("j", look, c)
    assert c.recorder.unheld and c.recorder.resync["back"]["count"] == 1
    assert "No file was missing" not in sync._brought_back(c)


def test_an_error_in_the_words_leaves_the_resync_done(job, monkeypatch):
    look = came_back_here(job); c = context()
    monkeypatch.setattr(sync, "printable", lambda n: 1 / 0)
    sync.note_what_came_back("j", look, c)
    monkeypatch.setattr(tray_text, "came_back", lambda *a, **k: 1 / 0)
    assert "cannot be told" in sync._brought_back(c)


def a_run(job, kind, at, **more):
    runs.keep({"job": "j", "kind": kind, "started": at.isoformat(), "ended": at.isoformat(), "result": "ok", "error": None,
               "changes": [["new", "local", "z"]], "count": 1, "counts": {"new local": 1}, "local": job.local, "remote": job.remote,
               "words": "", "named": True, **more})


def test_the_names_are_there_for_a_day_however_many_runs_follow(job):
    found = came_back_here(job).result(None)
    begun = datetime.now() - timedelta(hours=3)
    a_run(job, "resync", begun, resync={"why": "filters", "mode": "newer", "back": found})
    for n in range(1, 60):
        a_run(job, "sync", begun + timedelta(minutes=n))
    assert runs.brought_back("j")["back"]["count"] == 1
    assert len(runs.files(runs.folder("j"))) == runs.KEEP + 1


def test_an_old_resync_is_not_spared(job):
    found = came_back_here(job).result(None)
    begun = datetime.now() - timedelta(days=3)
    a_run(job, "resync", begun, resync={"why": "filters", "mode": "newer", "back": found})
    for n in range(1, 30):
        a_run(job, "sync", begun + timedelta(minutes=n))
    assert len(runs.files(runs.folder("j"))) == runs.KEEP


def test_a_program_ended_after_the_resync_keeps_the_names(job):
    look = came_back_here(job); found = look.result(None); look.hold(found, {"why": "filters", "mode": "newer"})
    told = runs.brought_back("j")
    assert told["back"]["count"] == 1
    run = runs.read(runs.files(runs.folder("j"))[-1])
    page = tray_runs.describe(run)
    assert "NOT WRITTEN DOWN WHOLE" in page and "    a" in page
    runs.pick_up("j"); runs._TRIED.clear(); runs.pick_up("j")
    assert len(runs.files(runs.folder("j"))) == 1
    again = job.look()                  # the resync is done once more: it does not say that none was missing
    said = " ".join(tray_text.came_back(again.result(None), "r"))
    assert "none of them had been missing" not in said and "may have come back" in said


@pytest.mark.parametrize("shape", ['[]', 'null', '', '{"folders": F, "missing": [], "maybe": []}', '{"folders": F, "missing": {}, "maybe": null}',
                                   '{"folders": F, "missing": {"a": {}}, "maybe": []}', '{"folders": F, "missing": {}, "maybe": [1]}',
                                   '{"folders": F, "missing": {"q": {"side": "local", "name": {"local": "q", "remote": "q"}, "old": 1}}, "maybe": []}'])
def test_a_damaged_note_is_cleared_and_told_once(job, shape):
    old = {"d": (6, T1)}
    job.list(old, old); job.put("d"); job.there = {"d"}
    path = os.path.join(runs.folder("j"), "came-back.json"); os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, "w").write(shape.replace("F", json.dumps([job.remote, job.local])))
    runs.pick_up("j")
    found = job.look().result(None)
    assert not os.path.exists(path) and "cannot be told for certain" in " ".join(tray_text.came_back(found, "r"))
    assert "none of them" in " ".join(tray_text.came_back(job.look().result(None), "r"))


def test_a_name_that_the_lists_write_in_another_way_is_not_none(job):
    shown, after = "tab\u2409x", "tab\u201b\u2409x"      # as seen over SFTP: rclone's sign for a tab, then with its mark before it
    old, new = {shown: (5, T1), "d": (6, T1)}, {after: (5, T1), "d": (6, T1)}
    job.list(old, old); job.put("d"); job.there = {"d", after}; look = job.look(here=["d"]); job.put("tab\tx"); job.list(new, new)
    found = look.result(None)
    said = " ".join(tray_text.came_back(found, "r"))
    assert "none of them" not in said and "cannot be told for certain" in said
    page = tray_runs._back_lines({"remote": "r"}, {**found, "groups": [{"side": "local", "since": T1[:19], "count": 1, "names": [["a", False, None]]}]})
    assert any("cannot be told for certain" in line for line in page)


def test_what_could_not_be_written_down_is_tried_again_at_the_next_run(job, monkeypatch):
    look = came_back_here(job); look.hold(look.result(None), {})
    real = runs._write
    monkeypatch.setattr(runs, "_write", lambda *a: (_ for _ in ()).throw(OSError(28, "No space left on device")))
    assert runs.brought_back("j") is None
    monkeypatch.setattr(runs, "_write", real)
    runs.pick_up("j", again=True)
    assert runs.brought_back("j")["back"]["count"] == 1


def test_a_run_that_ended_with_nothing_come_back_leaves_no_row_of_names(job):
    job.list({"d": (6, T1)}, {"d": (6, T1)}); job.put("d"); job.there = {"d"}
    look = job.look(); found = look.result(None); look.hold(found, {})
    assert runs.brought_back("j") is None and not runs.files(runs.folder("j"))
