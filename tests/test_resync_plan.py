"""What a resync would do, read from rclone's dry run; and the choice of the side on its way into the run."""

import json
import os
from types import SimpleNamespace

import pytest

from rclone_bisync_manager import resync_plan, runs, sync
from rclone_bisync_manager.exceptions import SyncError
from rclone_bisync_manager.sync_state_store import SyncStateStore

SAID = """2026/12/28 11:00:00 INFO  : Copying Path2 files to Path1
2026/12/28 11:00:00 NOTICE: - \x1b[34mPath2\x1b[0m    \x1b[35mResync is copying files to\x1b[0m         - \x1b[36mPath1\x1b[0m
2026/12/28 11:00:00 NOTICE: only here: x: Skipped copy as --dry-run is set (size 2)
2026/12/28 11:00:00 NOTICE: D.txt: Skipped copy as --dry-run is set (size 3)
2026/12/28 11:00:00 NOTICE: sub: Skipped set directory modification time as --dry-run is set
2026/12/28 11:00:00 NOTICE: - Path1    Resync is copying files to         - Path2
2026/12/28 11:00:00 NOTICE: there: Skipped copy as --dry-run is set (size 2)
2026/12/28 11:00:00 NOTICE: e: Skipped move as --dry-run is set (size 3)
2026/12/28 11:00:00 NOTICE: e: Skipped copy as --dry-run is set (size 2)
"""


def make(tmp_path, options=None, said=SAID, code=0):
    calls = []

    def run(args):
        calls.append(args)
        if args[1] == "lsjson":
            return SimpleNamespace(returncode=0, stderr="", stdout=json.dumps(
                [{"Path": "d.txt", "Size": 9, "ModTime": "2026-12-22T18:00:00.123456789Z"}]))
        return SimpleNamespace(returncode=code, stdout="", stderr=said)
    (tmp_path / "D.txt").write_text("abc")
    return resync_plan.make("r:x", str(tmp_path), options or {}, ["only here: x", "D.txt", "e"], ["there", "d.txt", "e"], run, "newer"), calls


def test_the_plan(tmp_path):
    p, calls = make(tmp_path, {"force": True, "workdir": "/w", "log_level": "ERROR", "max_size": "1M"})
    assert p["to_local"] == ["there"] and p["to_remote"] == ["only here: x"] and p["mode"] == "newer" and not p["no_date"]
    d, e = p["differ"]
    assert (d["name"], d["loses"], e["name"], e["loses"]) == ("D.txt", "remote", "e", "local")
    assert d["local"][0] == 3 and d["remote"][0] == 9 and "remote" not in e
    asked = calls[0]
    assert "--dry-run" in asked and "--force" not in asked and "/w" not in asked and "--max-size" in asked
    assert not os.path.exists(asked[asked.index("--workdir") + 1])


def test_where_rclone_ignores_the_dates_the_other_side_wins(tmp_path):
    said = "NOTICE: WARNING: ignoring --resync-mode newer as at least one remote does not support modtimes.\n" + SAID
    p, _ = make(tmp_path, said=said)
    assert (p["mode"], p["no_date"], p["by"]) == ("path1", "times", None) and {d["loses"] for d in p["differ"]} == {"local"}
    said = said.replace("at least one remote does not support modtimes", "--compare does not include modtime")
    assert make(tmp_path, said=said)[0]["no_date"] == "compare"


def test_a_configured_side(tmp_path):
    p, calls = make(tmp_path, {"resync_mode": "path2"})
    assert p["mode"] == "path2" and p["by"] == "newer" and {d["loses"] for d in p["differ"]} == {"remote"}
    assert calls[0][calls[0].index("--resync-mode") + 1] == "newer"


def test_rclone_cannot_say(tmp_path):
    with pytest.raises(SyncError, match="no such option"):
        make(tmp_path, said="Error: no such option\n", code=1)


def test_an_answer_that_cannot_be_read_is_no_plan(tmp_path):
    with pytest.raises(SyncError, match="did not say"):
        make(tmp_path, said='{"level":"notice"}')
    assert "--syslog" not in make(tmp_path, {"syslog": None, "log_format": "json"})[1][0]


def test_the_choice_outlives_a_resync_that_was_cut_off(tmp_path):
    store = SyncStateStore(str(tmp_path))
    store.load()

    def context(**more):
        return SimpleNamespace(**{"force_resync": False, "resync_mode": None, "rclone_options": {}, "resync_options": {}, "recorder": None,
                                  "exclusion_rules_file": None, "job": SimpleNamespace(rclone_options={}, resync_options={}), **more})
    sync._begin_resync("j", context(force_resync=True, resync_mode="path2"), store)
    store.save()
    store.load()
    again = context()
    sync._begin_resync("j", again, store)
    assert again.resync_mode == "path2" and store.sync_state.resync_reasons["j"] == "asked"
    sync._begin_resync("j", context(force_resync=True), store)
    assert "j" not in store.sync_state.resync_modes


def test_reasons():
    assert sync.resync_reason("cannot find prior Path1 or Path2 listings") == "record"
    assert sync.resync_reason("empty prior Path1 listing") == "empty"
    assert sync.resync_reason("Must run --resync to recover") == "broken"


def test_a_file_in_two_versions_until_one_is_gone(tmp_path):
    at = "2026-12-27T22:00:00"
    runs.keep({"job": "j", "kind": "sync", "started": at, "ended": at, "result": "ok", "error": None, "count": 2, "words": "",
               "named": True, "local": "", "remote": "", "changes": [["conflict", "local", "a.conflict2"], ["conflict", "remote", "a.conflict1"]]})
    for n in "12":
        (tmp_path / f"a.conflict{n}").write_text(n)
    assert runs.kept_twice("j", str(tmp_path)) == [["a.conflict1", "a.conflict2"]]
    (tmp_path / "a.conflict1").rename(tmp_path / "a")
    assert runs.kept_twice("j", str(tmp_path)) == []


def test_the_loser_beside_the_file_and_the_same_again_later(tmp_path):
    for n, at in (("1", "2026-12-26T22:00:00"), ("2", "2026-12-27T22:00:00")):
        runs.keep({"job": "j", "kind": "sync", "started": at, "ended": at, "result": "ok", "error": None, "count": 1, "words": "",
                   "named": True, "local": "", "remote": "", "changes": [["conflict", "local", f"a.conflict{n}"]]})
        (tmp_path / f"a.conflict{n}").write_text(n)
    assert runs.kept_twice("j", str(tmp_path)) == [["a.conflict1"], ["a.conflict2"]]
    (tmp_path / "a.conflict1").unlink()
    assert runs.kept_twice("j", str(tmp_path)) == [["a.conflict2"]]
