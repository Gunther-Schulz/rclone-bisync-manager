"""What a resync would do, read from rclone's dry run; and the choice of the side on its way into the run."""

import json
import os
from types import SimpleNamespace

import pytest

from rclone_bisync_manager import resync_backup, resync_plan, runs, sync
from rclone_bisync_manager.exceptions import SyncError
from rclone_bisync_manager.reasons import kind_of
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
    sync._begin_resync("j", context(force_resync=True, resync_mode="path2"), store, "r:j", "/b/j")
    store.save()
    store.load()
    again = context()
    sync._begin_resync("j", again, store, "r:j", "/b/j")
    other = context()
    sync._begin_resync("j", other, store, "r:other", "/b/j")
    assert other.resync_mode is None        # the job points elsewhere now
    assert again.resync_mode == "path2" and store.sync_state.resync_reasons["j"] == "asked"
    sync._begin_resync("j", context(force_resync=True), store, "r:j", "/b/j")
    assert "j" not in store.sync_state.resync_choices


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


def test_a_run_is_kept_as_long_as_its_file_lies_there_in_two_versions(tmp_path):
    def run(n, changes):
        at = f"2026-12-27T{n // 60:02}:{n % 60:02}:00"
        runs.keep({"job": "j", "kind": "sync", "started": at, "ended": at, "result": "ok", "error": None, "count": 1, "words": "",
                   "named": True, "local": str(tmp_path), "remote": "", "changes": changes})
    (tmp_path / "a.conflict1").write_text("x")
    run(0, [["conflict", "local", "a.conflict1"]])
    for n in range(1, 31):
        run(n, [["new", "local", str(n)]])
    assert runs.kept_twice("j", str(tmp_path)) == [["a.conflict1"]] and len(runs.files(runs.folder("j"))) == runs.KEEP + 1
    (tmp_path / "a.conflict1").rename(tmp_path / "a of the office")
    run(31, [["new", "local", "x"]])
    assert runs.kept_twice("j", str(tmp_path)) == [] and len(runs.files(runs.folder("j"))) == runs.KEEP


class Waits:
    """A remote as rclone would describe it, for wait_for_a_choice."""

    def __init__(self, monkeypatch, precision=100 * 365 * 24 * 3600 * 10 ** 9, plan=None):
        self.calls, self.told = [], []
        features = "?" if precision is None else json.dumps({"Precision": precision})
        monkeypatch.setattr(sync, "run_rclone_command", lambda args, c: self.calls.append(args) or SimpleNamespace(
            returncode=0, stdout=features if args[1] == "backend" else '[{"Path": "a"}]', stderr=""))
        monkeypatch.setattr(sync, "tell_once", lambda *a: self.told.append(a))

        def make(*a):
            self.calls.append("plan")
            if isinstance(plan, Exception):
                raise plan
            return {"no_date": "times", "differ_count": 1, "differ": [{"name": "a"}], **(plan or {})}
        monkeypatch.setattr(resync_plan, "make", make)

    def run(self, mode=None, configured=None):
        options = {"resync_mode": configured} if configured else {}
        job = SimpleNamespace(rclone_options={}, bisync_options={}, resync_options=options)
        sync.wait_for_a_choice("j", "r:j", "/b/j", SimpleNamespace(job=job, resync_mode=mode, rclone_options={}, bisync_options={},
                                                                   resync_options={}, exclusion_rules_file=None))


def test_a_resync_nobody_asked_for_waits_where_no_dates_tell(monkeypatch):
    w = Waits(monkeypatch)
    with pytest.raises(SyncError) as e:
        w.run()
    assert kind_of(str(e.value)) == "choice" and "(a)" in str(e.value) and w.told
    with pytest.raises(SyncError, match="waits for your choice"):
        Waits(monkeypatch).run(mode="newer")        # chosen while nobody could look
    with pytest.raises(SyncError, match="could not be looked up"):
        Waits(monkeypatch, plan=SyncError("x")).run()


def test_nobody_else_waits(monkeypatch):
    w = Waits(monkeypatch, precision=1)
    w.run()
    assert "plan" not in w.calls and len(w.calls) == 1      # a remote with dates: one look at its features, no more
    for more in ({"mode": "path2"}, {"configured": "path1"}, {"configured": "larger"}):
        w = Waits(monkeypatch)
        w.run(**more)
        assert not w.calls
    Waits(monkeypatch, plan={"differ_count": 0}).run()
    Waits(monkeypatch, plan={"no_date": None}).run()
    Waits(monkeypatch, precision=None, plan=SyncError("away")).run()


def test_a_hidden_file_with_an_old_encoding_is_saved_too(tmp_path):
    here, folder = tmp_path / "here", tmp_path / "kept"
    odd = [os.fsdecode(b"Pl\xe4ne\xe2\x82/gr\xf6n.txt"), os.fsdecode(b"Pl\xe4ne\xe2\x82/gr\xe4n.txt")]
    for i, name in enumerate(odd):
        os.makedirs(os.path.dirname(here / name), exist_ok=True)
        (here / name).write_text(str(i))
    listed = resync_backup.as_listed(odd[0])
    assert listed == "Pl\ufffdne\ufffd\ufffd/gr\ufffdn.txt"
    names = resync_backup.hidden_here([listed, listed, "not here\ufffd"], [], str(here))      # two of the remote look the same
    assert sorted(resync_backup.save_hidden_local(names, str(here), str(folder))) == sorted(odd)
    assert sorted(resync_backup.hidden_here([listed], [listed], str(here))) == sorted(odd)     # one is shown, one hidden
    assert not resync_backup.hidden_here([listed], [listed] * 2, str(here))
    assert resync_backup.files_in(folder) == sorted(odd)
    resync_backup.drop_unneeded(odd, str(here), str(folder))
    assert not resync_backup.files_in(folder)


def test_a_choice_of_the_version_before(tmp_path):
    (tmp_path / "sync_state.json").write_text(json.dumps({"sync_status": {}, "resync_status": {}, "resync_modes": {"j": "path2"}}))
    store = SyncStateStore(str(tmp_path))
    store.load()
    context = SimpleNamespace(force_resync=False, resync_mode=None, recorder=None)
    sync._begin_resync("j", context, store, "r:j", "/b/j")
    assert context.resync_mode == "path2" and store.sync_state.chosen("j", "r:k", "/b/j") is None      # tied to its folders now
    store.sync_state.resync_choices["j"] = ["path1", "r:j", "/b/j"]
    store.save()
    assert json.loads((tmp_path / "sync_state.json").read_text())["resync_modes"] == {"j": "path1"}
    store.load()
    assert store.sync_state.chosen("j", "r:j", "/b/j") == "path1" and store.sync_state.chosen("j", "r:k", "/b/j") is None


def test_a_remote_that_cannot_be_listed_is_not_a_choice(monkeypatch):
    w = Waits(monkeypatch)
    monkeypatch.setattr(sync, "list_files", lambda *a: (_ for _ in ()).throw(SyncError("could not list r:j")))
    with pytest.raises(SyncError) as e:
        w.run()
    assert "The next run tries again" in str(e.value) and kind_of(str(e.value)) == "other"


def test_what_was_moved_aside_is_told_once(tmp_path):
    (tmp_path / "1-remote-earlier").mkdir()
    (tmp_path / "2-remote-earlier").mkdir()
    (tmp_path / "1-remote-earlier" / "a").write_text("a")
    assert sync.put_away_earlier(str(tmp_path)) == [str(tmp_path / "1-remote-cut-off")]
    assert sync.put_away_earlier(str(tmp_path)) == [] == sync.put_away_earlier(None)
