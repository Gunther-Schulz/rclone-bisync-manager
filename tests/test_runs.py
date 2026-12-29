"""The record of runs: rclone's words read, kept, folded, found again. The words are from rclone 1.76.1, the same in
1.69 and 1.75 but for the order of files copied at the same time."""

import os
import sys
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from rclone_bisync_manager import runs, status_protocol as sp, subprocess_executor as se, tray_runs

T = "2026/12/27 22:30:04 "
SYNC = [
    'INFO  : Synching Path1 "nas:m/" with Path2 "/b/m/"',
    "INFO  : - \x1b[34mPath2\x1b[0m    \x1b[35m\x1b[31mQueue delete\x1b[0m\x1b[0m              - \x1b[36m/b/m/f4\x1b[0m",
    "NOTICE: - WARNING  New or changed in both paths       - sub/f3",
    "NOTICE: - Path1    Renaming Path1 copy                - nas:m/sub/f3.conflict1",
    "NOTICE: - Path1    Queue copy to Path2       - /b/m/sub/f3.conflict1",
    "NOTICE: - Path2    Renaming Path2 copy                - /b/m/sub/f3.conflict2",
    "NOTICE: - Path2    Queue copy to Path1       - nas:m/sub/f3.conflict2",
    "INFO  : - Path2    Queue copy to Path1       - nas:m/big",
    "INFO  : - Path2    Do queued copies to                - Path1",
    "INFO  : big: Multi-thread Copied (new)", "INFO  : sub/f3.conflict2: Copied (new)", "INFO  : f5: Deleted",
    "INFO  : - Path1    Do queued copies to                - Path2",
    "INFO  : odd: Copied (new): Copied (replaced existing)", "INFO  : sub/f3.conflict1: Copied (new)", "INFO  : f4: Deleted",
    "INFO  : Bisync successful"]


def words(lines):
    w = runs.Words()
    for line in lines:
        w.hear(T + line + "\n")
    w.hear("Checks:                21 / 21, 100%, Listed 30\n")
    return w


def test_a_sync_is_read():
    w = words(SYNC)
    assert w.changes == [
        ["conflict", "remote", "sub/f3.conflict1"], ["conflict", "local", "sub/f3.conflict2"], ["new", "remote", "big"],
        ["new", "remote", "sub/f3.conflict2"], ["deleted", "remote", "f5"], ["replaced", "local", "odd: Copied (new)"],
        ["new", "local", "sub/f3.conflict1"], ["deleted", "local", "f4"]]
    assert (w.queued, w.copied, w.listed) == (3, 4, 30)


def test_a_resync_with_a_backup_folder_replaces():
    w = words(["INFO  : - Path1    Resync is copying files to         - Path2", "INFO  : d2: Moved (server-side)",
               "INFO  : d2: Copied (new)", "INFO  : d3: Copied (new)"])
    assert w.changes == [["replaced", "local", "d2"], ["new", "local", "d3"]]


def test_many_changes_are_cut_with_the_number(monkeypatch):
    monkeypatch.setattr(runs, "NAMES", 3)
    w = words(["INFO  : - Path1    Resync is copying files to         - Path2", *(f"INFO  : f{i}: Copied (new)" for i in range(9))])
    assert len(w.changes) == 3 and w.count == 9
    text = tray_runs.describe(run(changes=w.changes, count=w.count, counts=w.counts))
    assert "9 files copied to this computer:" in text and "6 more" in text


START = datetime(2026, 12, 27, 10)


def run(n=0, **more):
    at = START + timedelta(minutes=n)
    return {"job": "ph/otos", "kind": "sync", "started": at.isoformat(), "ended": at.isoformat(), "result": "ok", "error": None,
            "changes": [], "count": 0, "words": "", "named": True, "local": "/b/m", "remote": "nas:m", **more}


def kept(key="ph/otos"):
    return [r for _, r in tray_runs.Kept().of([key])]


def test_runs_without_a_change_push_nothing_out():
    keep = runs.keep
    keep(run(0, changes=[["new", "local", "a"]], count=1))
    for n in range(1, 100):
        keep(run(n))
    keep(run(100, changes=[["new", "local", "b"]], count=1))
    assert [(r["result"], r.get("times")) for r in kept()] == [("ok", None), ("quiet", 99), ("ok", None)]
    for n in range(101, 200, 2):
        keep(run(n, changes=[["new", "local", f"n{n}"]], count=1))
        keep(run(n + 1))
    found = kept()
    assert sum(r["result"] == "ok" for r in found) == runs.KEEP and len(found) <= 2 * runs.KEEP + 1
    assert os.stat(runs.folder("ph/otos")).st_mode & 0o77 == 0


def test_the_same_failure_again_is_counted():
    for n in range(50):
        runs.keep(run(n, result="failed", error={"kind": "other", "message": f"timeout after {n} s", "timestamp": None}))
    runs.keep(run(50, result="failed", error={"kind": "other", "message": "something else", "timestamp": None}))
    new, old = kept()
    assert old["times"] == 50 and old["first"] == START.isoformat() and "times" not in new
    assert "50 times since" in tray_runs.row("p", old).text


def test_a_failed_run_opens_with_the_reason_of_the_jobs_page():
    from rclone_bisync_manager.sync import explain
    said = explain('ERROR : Safety abort: too many deletes (>50%, 7 of 8) on Path2 "/b/m/". Run with --force')
    text = tray_runs.describe(run(result="failed", error={"kind": "deletions", "side": "remote", "message": said},
                                  words="INFO  : fine\nERROR : Safety abort: too many deletes\n"))
    assert text.index("7 of 8 files are gone from /b/m. They are still on nas:m.") < text.index("What rclone said")
    assert "✖ ERROR : Safety abort" in text and "✖ INFO" not in text


def test_a_file_is_found_with_day_and_direction():
    runs.keep(run(0, changes=[["new", "remote", "Lieder/Übung.txt"]], count=1))
    runs.keep(run(1, changes=[["deleted", "local", "Lieder/Übung.txt"]], count=1))
    rows, reach = tray_runs.search(tray_runs.Kept().of(["ph/otos"]), "u\u0308bung")
    assert [r.text.split("\n")[1] for r in rows] == ["deleted on this computer, because it was gone on nas:m", "copied to nas:m"]
    assert "since" in reach and not tray_runs.search([], "x")[0]


def test_the_copy_names_options_that_may_hold_a_secret_without_their_value():
    text = tray_runs.copy(run(options={"max_delete": 20, "check_access": None}, more_options=["password_command"],
                              rclone="rclone v1.76.1"), "0.4", "Linux")
    assert "max_delete: 20, check_access: (on)" in text and "password_command" in text and "rclone v1.76.1" in text


@pytest.mark.parametrize("options, added", [({}, ["-v"]), ({"log_level": "NOTICE"}, []), ({"log_level": "INFO"}, []),
                                            ({"verbose": None}, []), ({"quiet": True}, [])])
def test_rclone_is_asked_for_names_only_where_the_config_is_silent(options, added, tmp_path):
    r = runs.Recorder("j", context(tmp_path, options))
    assert r.before(["rclone", "bisync"]) == added
    r.end("ok")
    assert kept("j")[0]["named"] == (added == ["-v"] or options.get("log_level") == "INFO" or "verbose" in options)


def context(tmp_path, options=None, log=None):
    return SimpleNamespace(rclone_log_file_path=log, redirect_rclone_log_output=bool(log), rclone_options=options or {},
                           bisync_options={}, resync_options={}, exclusion_rules_file=None, local_base_path=str(tmp_path), dry_run=False,
                           job=SimpleNamespace(local="l", remote="m", rclone_remote="nas", rclone_options={}, bisync_options={}, resync_options={}))


def test_a_run_that_was_cut_off_is_told_at_the_next(tmp_path):
    place = runs.folder("j")
    r = runs.Recorder("j", context(tmp_path))
    for line in SYNC[:10]:
        r.hear(T + line + "\n")
    assert runs.running(place)["alive"]
    now = os.path.join(place, "now.json")
    with open(now) as f:
        text = f.read()
    with open(now, "w") as f:
        f.write(text.replace(f'"pid": {os.getpid()}', '"pid": 1'))
    assert not runs.running(place)["alive"]
    runs.Recorder("j", context(tmp_path)).end("ok")
    ok, cut = kept("j")
    assert cut["result"] == "cut" and ["new", "remote", "big"] in cut["changes"] and not runs.running(place)


def test_a_log_file_of_its_own_is_read_as_it_grows(tmp_path):
    log = tmp_path / "rclone.log"
    log.write_text("of an earlier run: Copied (new)\n")
    r = runs.Recorder("j", context(tmp_path, log=str(log)))
    r.before(["rclone", "bisync"])
    with open(log, "a") as f:
        f.write("".join(T + x + "\n" for x in SYNC[:10]) + "half a li")
    assert r.progress().items() >= {"kind": "sync", "copied": 1, "queued": 3, "listed": 0, "copying": True, "still": 0}.items()
    with open(log, "a") as f:
        f.write("ne\n" + "".join(T + x + "\n" for x in SYNC[10:]))
    r.end("ok")
    assert kept("j")[0]["count"] == 8 and "earlier" not in kept("j")[0]["words"]


def test_a_record_that_cannot_be_written_stops_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(runs, "get_state_dir", lambda: "/proc/nothing")
    r = runs.begin("j", context(tmp_path))
    r.before(["rclone", "bisync"])
    r.hear("x\n")
    runs.end(r, "ok")
    assert r.broken and runs.CURRENT is None


def test_lines_are_heard_while_the_program_runs():
    heard = []
    done = se._run_tracked([sys.executable, "-c", "import sys; print('out'); sys.stderr.buffer.write(b'a\\xff\\nb'); sys.exit(7)"],
                           listen=heard.append)
    assert (done.returncode, done.stdout, done.stderr, heard) == (7, "out\n", "a\ufffd\nb", ["a\ufffd\n", "b"])


def test_progress_in_words():
    assert tray_runs.progress({"copied": 2, "queued": 12, "listed": 9}) == "copying 3 of 12"
    assert "69,930 files" in tray_runs.progress({"copied": 0, "queued": 0, "listed": 69930}) and tray_runs.progress(None) == ""
    status = {sp.CURRENTLY_SYNCING: "x", sp.PROGRESS: {"copied": 2, "queued": 12}, sp.QUEUED_PATHS: ["x"]}
    from rclone_bisync_manager.tray_text import job_view
    assert job_view("x", {}, status).text == "Copying 3 of 12. Runs once more afterwards."


def test_a_conflict_is_one_file_in_words():
    changes = [["conflict", "remote", "a.conflict1"], ["conflict", "local", "a.conflict2"], ["new", "remote", "a.conflict2"],
               ["new", "local", "a.conflict1"], ["new", "local", "b"]]
    r = run(changes=changes, count=5)
    assert "1 copied, 1 changed on both sides" in tray_runs.row("p", r).text
    text = tray_runs.describe(r)
    assert "1 file changed on both sides" in text and "a.conflict1   (the version of nas:m)" in text
    assert "1 file copied to this computer:\n    b\n" in text and "copied to nas:m" not in text


def test_links_that_rclone_leaves_out_are_named():
    w = runs.Words()
    for name in ("ld", "x/lf", "ld"):
        w.hear(f"{T}NOTICE: {name}: Can't follow symlink without -L/--copy-links")
    assert w.links == ["ld", "x/lf"] and not w.count
    quiet = {"job": "a", "result": "quiet", "started": "2026-12-28T10:00:00", "ended": "2026-12-28T10:00:01", "links": w.links}
    assert "Left out: 2 links (ld, x/lf)" in tray_runs.describe(quiet) and "Left out" not in tray_runs.describe({**quiet, "links": []})
