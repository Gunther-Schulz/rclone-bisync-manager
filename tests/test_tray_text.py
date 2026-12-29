"""What the tray says about a job, and what it asks before something is deleted or written."""

import json
from datetime import datetime
from types import SimpleNamespace

import pytest

from rclone_bisync_manager import preview, status_protocol as sp, status_server, tray_text as t
from rclone_bisync_manager.sync_state_store import SyncStateStore

NOW = datetime(2026, 12, 27, 22, 30)
P = {"state": "well", "local": "/b/photos", "remote": "nas:photos", "mounted_at": "/", "missing_drive": None, "resync_mode": "newer",
     "backup": "/b/.old/photos", "id": "x", "total": 8, "here": ["a", "b"], "here_count": 2, "there": [], "there_count": 0}


PLAN = {"mode": "newer", "by": "newer", "no_date": None, "to_local": ["a", "b", "fresh"], "to_local_count": 3,
        "to_remote": ["n"], "to_remote_count": 1, "differ_count": 1, "differ": [
            {"name": "d", "loses": "local", "loses_by": "local", "local": [19, "2026-12-20T09:00:00"], "remote": [2400, "2026-12-22T18:00:00"]}]}


def view(error=None, **job):
    job = {"sync_status": "FAILED" if error else "COMPLETED", "resync_status": "COMPLETED", "error": error,
           "local": "/b/photos", "remote": "nas:photos", "last_sync": "2026-12-27T22:21:00",
           "last_good": "2026-12-26T21:51:00", **job}
    return t.job_view("photos", job, {}, NOW)


def test_times():
    assert t.when("2026-12-27T22:05:01.500000", NOW) == "22:05" and t.when("2026-12-28T06:00:00", NOW) == "tomorrow 06:00"
    assert t.when("2025-01-03T06:00:00", NOW) == "3 Jan 2025 06:00" and t.when(None, NOW) == ""


def test_a_failed_job_tells_attempt_and_last_good_run_apart():
    v = view({"kind": "other", "message": "why"})
    assert (v.state, v.text) == ("bad", "why") and v.when.startswith("failed 22:21, last good run yesterday 21:51")


def test_filling_is_not_offered_while_the_drive_is_known_to_be_missing():
    empty = {"kind": "empty", "side": "local", "message": ""}
    assert [a[0] for a in view(empty).actions] == ["run", "fill"]
    v = view({**empty, "missing_drive": "/mnt/big"})
    assert [a[0] for a in v.actions] == ["run"] and "/mnt/big" in v.text
    q = t.resync_question("photos", {**P, "missing_drive": "/mnt/big"}, "fill")
    assert not q.yes and "/mnt/big" in q.text
    assert "/b/photos lies on the system disk" in t.resync_question("photos", P, "fill").text


def test_questions_name_numbers_places_and_files():
    q = t.deletion_question("photos", P)
    assert "2 files of 8 are missing in /b/photos, and will be deleted on nas:photos too" in q.text
    assert q.yes == "Delete 2 files" and q.request == {"approved": "x"} and q.names[0][1] == ["a", "b"]
    q = t.resync_question("photos", P, "restore")
    assert "2 files to this computer" in q.text and "the newer version stays" in q.text and "/b/.old/photos" in q.text
    assert t.deletion_question("photos", {**P, "here_count": 0}).request == {}


def test_headline():
    bad, ok = view({"kind": "deletions", "message": "than max_delete allows"}), view()
    assert t.headline({"running": True}, [bad, ok]) == "1 job needs you" and t.headline({"running": True}, [ok], now=NOW) == "All in sync as of yesterday 21:51"
    assert t.headline({"running": True, "queued_paths": ["a", "b"]}, [ok]) == "2 waiting"
    many = [e for e in t.menu("x", [ok] * 30) if e]
    assert len(many) == 18 and many[13][0] == "… 18 more in the window"
    assert t.headline(None, []) == "The daemon is not running"


def test_the_pause_in_words():
    s = {"running": True, "paused": {"since": "2026-12-27T22:00:00", "until": "2026-12-27T23:30:00"}}
    v = t.job_view("p", {"sync_status": "COMPLETED", "resync_status": "COMPLETED", "next_run": "2026-12-27T23:00:00"}, s, NOW)
    assert v.when == "next after the pause"
    v = t.job_view("p", {"sync_status": "COMPLETED", "resync_status": "COMPLETED", "next_run": "2026-12-28T06:00:00"}, s, NOW)
    assert v.when == "next tomorrow 06:00"
    s["paused"]["until"] = None
    v = t.job_view("p", {"sync_status": "COMPLETED", "resync_status": "COMPLETED", "next_run": "2026-12-28T06:00:00"}, s, NOW)
    assert v.when == "next tomorrow 06:00, not before you resume"
    assert t.headline(s, [v]) == "Paused until you resume" and t.notice(s)[1] == ("resume",)
    assert t.notice({**s, "config_changed_on_disk": True})[1] == ("reload", "resume")
    assert ("Resume now", "resume", None) in t.menu("x", [v], True)
    assert t.pause_end("hour", NOW) == "2026-12-27T23:30:00" and t.pause_end("tomorrow", NOW) == "2026-12-28T06:00:00"
    assert t.pause_end("open", NOW) is None


def test_missing_drive_is_read_from_fstab(tmp_path, monkeypatch):
    fstab = tmp_path / "fstab"
    fstab.write_text("# x\nUUID=1 /mnt/big\\040disk ext4 defaults 0 0\nUUID=2 / ext4 defaults 0 1\n")
    monkeypatch.setattr(preview.os.path, "ismount", lambda p: p in ("/", "/run/media/me/STICK"))
    assert preview.missing_drive("/mnt/big disk/photos", fstab) == "/mnt/big disk"
    assert preview.missing_drive("/home/me/photos", fstab) is None
    assert preview.missing_drive("/run/media/me/OTHER/photos", fstab) == "/run/media/me/OTHER"
    assert preview.missing_drive("/run/media/me/STICK/photos", fstab) is None


def test_a_link_to_a_missing_drive_is_seen(tmp_path):
    (tmp_path / "Sync").symlink_to(tmp_path / "big")
    fstab = tmp_path / "fstab"
    fstab.write_text(f"UUID=1 {tmp_path}/big ext4 defaults 0 0\n")
    assert preview.missing_drive(str(tmp_path / "Sync" / "photos"), str(fstab)) == str(tmp_path / "big")


def test_too_many_deletions_are_told_with_number_and_side():
    from rclone_bisync_manager.sync import explain
    said = explain('ERROR : Safety abort: too many deletes (>50%, 7 of 8) on Path2 "/b/photos/". Run with --force')
    v = view({"kind": "deletions", "message": said})
    assert "7 of 8 files are gone from /b/photos. They are still on nas:photos." in v.text
    assert "gone from nas:photos" in view({"kind": "deletions", "message": said.replace("this computer", "the remote")}).text


def test_filling_an_empty_folder_says_nothing_of_versions():
    plan = {**PLAN, "differ": [], "differ_count": 0, "to_remote": [], "to_remote_count": 0, "to_local_count": 8}
    q = t.resync_question("photos", {**P, "here_count": 8, "plan": plan}, "fill")
    assert "8 files are only on nas:photos and will be copied to this computer" in q.text
    assert "differ" not in q.text and "replaced" not in q.text and not q.choices


def test_no_resync_without_a_place_for_old_versions():
    q = t.resync_question("photos", {**P, "backup": None}, "restore")
    assert not q.yes and "backup_dir1" in q.text


def test_the_smallest_limit_that_lets_the_shown_deletions_pass():
    m = preview.Missing.__new__(preview.Missing)
    m.total, m.folders = 8, set()
    for gone, percent in ((7, 88), (4, 50), (0, 0)):
        m._share = m._part(["x"] * gone, [])
        assert m.percent() == percent
    m.here, m.there = ["a", "b"], []
    assert m.beyond(SimpleNamespace(here=["a"], there=[])) == ["b"]


def test_status_of_a_job_taken_out_and_of_one_without_schedule(tmp_path, monkeypatch):
    store = SyncStateStore(str(tmp_path))
    store.load()
    store.sync_errors = {"/b/gone": {"message": "x"}, "/b/photos": {"message": "than max_delete allows"}}
    store.sync_state.update_job_state("photos", "COMPLETED", "COMPLETED", last_sync=datetime(2026, 1, 1), next_run=NOW)
    store.sync_state.update_job_state("photos", "FAILED", last_sync=datetime(2026, 1, 2))
    monkeypatch.setattr(status_server, "get_sync_state_store", lambda: store)
    job = SimpleNamespace(active=True, local="photos", rclone_remote="nas", remote="photos", schedule=None, rclone_options={}, bisync_options={}, resync_options={})
    config = SimpleNamespace(_config=SimpleNamespace(rclone_options={}, bisync_options={}, resync_options={}, exclusion_rules_file=None, sync_jobs={"photos": job}, local_base_path="/b", log_file_path="/l/x"))
    s = json.loads(status_server.generate_status_report(SimpleNamespace(in_limbo=False), config))
    assert list(s["sync_errors"]) == ["/b/photos"]
    got = s["sync_jobs"]["photos"]
    assert got["next_run"] is None and got["last_good"].startswith("2026-01-01") and got["last_sync"].startswith("2026-01-02")
    assert got["error"]["kind"] == "deletions"


def names(q, mode=None):
    return "\n".join(t.name_lines(q.names if mode is None else next(n for m, _, n in q.choices if m == mode)))


def test_a_resync_says_why_what_and_which_side_wins():
    q = t.resync_question("photos", {**P, "plan": PLAN, "reason": "filters"})
    assert "Why: The filters of this job were changed" in q.text and "Not needed" not in q.text
    assert "3 files are only on nas:photos and will be copied to this computer" in q.text and "1 file differs" in q.text
    assert q.chosen == "newer" and [c[0] for c in q.choices] == ["newer", "path2", "path1"]
    said = names(q)
    assert said.index("stays:       nas:photos") < said.index("replaced:  this computer") and "2 kB" in said
    assert "Comes back to this computer, deleted or renamed there since the last sync: 2 files" in said
    assert "New, copied to this computer: 1 file\n    fresh" in said and "Differs on the two sides: 1 file" in said
    said = names(q, "path2")
    assert said.index("stays:       this computer") < said.index("replaced:  nas:photos")


def test_without_the_record_nobody_claims_to_know_what_was_deleted():
    q = t.resync_question("photos", {**P, "here": [], "here_count": 0, "plan": PLAN, "reason": "record", "problem": "no record"})
    assert "cannot be told apart now" in q.text and "kept in /b/.old/photos" in q.text and "Comes back" not in names(q) and "Copied to this computer" in names(q)


def test_without_dates_the_user_has_to_choose():
    plan = {**PLAN, "mode": "path1", "by": None, "no_date": "times"}
    q = t.resync_question("photos", {**P, "plan": plan})
    assert q.chosen is None and [c[0] for c in q.choices] == ["path2", "path1"] and "you have to choose" in q.text
    assert "stays" not in names(q) and "Not needed" in q.text and "changed 22 Dec" not in names(q)
    assert t.resync_question("photos", {**P, "resync_mode": "path1", "plan": plan}).chosen == "path1"


def test_an_owed_resync_is_no_failure():
    e = {"kind": "other", "type": "Bisync", "message": "Fatal error"}
    v = view(e, resync_status="FAILED", resync_reason="record", next_run="2026-12-28T06:00:00")
    assert v.title == "Needs a resync" and "cache was emptied" in v.text and "(tomorrow 06:00)" in v.text and v.actions[0][0] == "resync"
    v = view({**e, "type": "Resync", "message": "no room"}, resync_status="FAILED", resync_reason="record")
    assert v.title == "Failed" and v.text == "A resync is needed. It was tried and did not come through. no room"
    assert [a[0] for a in v.actions] == ["run", "resync"]
    v = view({**e, "kind": "network", "message": "stopped. X cannot be reached."}, resync_status="FAILED", resync_reason="record")
    assert v.title == "Needs a resync" and v.text.startswith("X cannot be reached.\n")
    assert view({"kind": "empty", "side": "local", "message": ""}, resync_reason="record").title.startswith("Waiting")


def test_two_versions_are_shown_on_the_card():
    v = view(kept_twice=[["a.txt.conflict1", "a.txt.conflict2"]])
    assert v.state == "ok" and "1 file is there in two versions" in v.title and ("folder", "Open folder") in v.actions
    assert "conflict1 and a.txt.conflict2: give the one you want its old name back" in v.text
    v = view(kept_twice=[["a.conflict1"], ["a.conflict2"]])
    assert "2 files are there" in v.title and "One version kept the name" in v.text and "old name back" not in v.text


def test_what_a_resync_by_itself_keeps():
    plan = {**PLAN, "mode": "path1", "by": None, "no_date": "times"}
    assert "does not start by itself here" in t.resync_question("photos", {**P, "plan": plan}).text
    assert "without asking, it keeps the version on nas:photos" in t.resync_question("photos", {**P, "plan": {**plan, "no_date": "compare"}}).text
    q = t.resync_question("photos", {**P, "resync_mode": "path2", "plan": {**plan, "mode": "path2"}})
    assert "without asking, it keeps the version on this computer" in q.text and "have to choose" not in q.text and q.chosen == "path2"
    q = t.resync_question("photos", {**P, "plan": PLAN, "chosen": "path2"})
    assert q.chosen == "path2" and "You chose the version on this computer before" in q.text and "stays:       this computer" in names(q)


def test_not_needed_is_said_of_a_job_that_is_well_only():
    for state, said in (("new", "has not been synced yet"), ("trouble", "did not end well")):
        q = t.resync_question("photos", {**P, "plan": PLAN, "state": state})
        assert said in q.text and "Not needed" not in q.text


def test_a_resync_that_waits_for_a_choice():
    for why in ("filters", None):
        v = view({"kind": "choice", "type": "Resync", "message": "x"}, resync_status="FAILED", resync_reason=why)
        assert v.state == "wait" and v.actions == [("resync", "Show the files and choose…")] and "until you choose" in v.text


def test_the_sides_can_be_chosen_without_a_plan():
    q = t.resync_question("photos", {**P, "plan_problem": "x", "no_dates": True})
    assert q.chosen is None and [c[0] for c in q.choices] == ["path2", "path1"]
    q = t.resync_question("photos", {**P, "plan_problem": "x"})
    assert q.chosen == "newer" and len(q.choices) == 3


def test_a_click_on_a_job_in_the_icon_menu_says_what_it_does():
    ago = datetime(2026, 12, 28, 18, 0).isoformat()
    fine = {sp.SYNC_STATUS: "COMPLETED", sp.RESYNC_STATUS: "COMPLETED", sp.LAST_GOOD: ago, sp.LAST_SYNC: ago, sp.REMOTE: "c:x", sp.LOCAL: "/b/x"}
    bad = {**fine, sp.ERROR: {"kind": "deletions", "message": "than max_delete allows"}}
    status = {sp.RUNNING: True, sp.SYNC_JOBS: {"b": fine, "z": bad, "a": fine, "n": {sp.REMOTE: "c:x", sp.LOCAL: "/b/x"}}, sp.CURRENTLY_SYNCING: "a"}
    lines = t.menu("x", t.jobs_of(status, datetime(2026, 12, 28, 18, 5)))[2:6]
    assert [e[1:] for e in lines] == [("run", "b"), ("window", "z"), ("window", "a"), ("run", "n")]        # the order of the config
    assert lines[0][0] == "✓  Sync b now (last 18:00)" and lines[1][0].endswith("…") and "syncing" in lines[2][0] and lines[3][0] == "○  Sync n now (not synced yet)"


def test_what_the_words_promise_before_the_click():
    """Finds of a reader who wrote down what each label makes one expect, and then clicked."""
    look = {"local": "/b/j", "remote": "c:j", "backup": "/b/old", "mounted_at": "/mnt", "resync_mode": "newer"}
    assert "wrong disk" in t.resync_question("j", {**look, "kind": "empty"}).text and "wrong disk" not in t.resync_question("j", look).text
    assert "does not help here: an earlier run has left a lock" in t.resync_question("j", {**look, "kind": "lock"}).text
    lock = {sp.LOCAL: "/b/j", sp.REMOTE: "c:j", sp.JOB_ERROR: {"kind": "lock", "lock": {"state": "unknown", "id": "1"}}}
    said = [t.unlock_question("j", {sp.SYNC_JOBS: {"j": {**lock, sp.RESYNC_REASON: why}}}).text for why in (None, "asked", "record")]
    assert "runs as usual" in said[0] and "the resync you asked for" in said[1] and "it still needs" in said[2]
    assert "opened the next time" in t.stop_question(None).text
    assert t.menu("x", [], True)[-1][0].endswith("(the pause goes on)")
    waits = {sp.SYNC_STATUS: "FAILED", sp.RETRY_AT: datetime(2026, 12, 28, 18, 34).isoformat(), sp.JOB_ERROR: {"kind": "network", "message": "x"}}
    view = t.job_view("j", waits, {sp.PAUSED: {"until": None}}, datetime(2026, 12, 28, 18, 5))
    assert view.short == "next try 18:34, not before you resume" and "at 18:34, not before you resume" in view.text


def test_a_run_that_was_cut_off_is_not_in_sync():
    good = {sp.SYNC_STATUS: "COMPLETED", sp.RESYNC_STATUS: "COMPLETED", sp.LAST_GOOD: "2026-12-28T09:00:00", sp.CUT_OFF: "2026-12-28T10:00:00"}
    status, now = {"running": True, sp.SYNC_JOBS: {"j": good}}, datetime(2026, 12, 28, 11)
    assert "cut off" in t.headline(status, t.jobs_of(status, now), now=now) and "in sync" not in t.headline(status, t.jobs_of(status, now), now=now).lower()
    assert "in a moment" in t.job_view("j", good, status, now).text
    assert "when you resume" in t.job_view("j", good, {sp.PAUSED: {"until": None}}, now).text
    assert sp.status_to_display_state(status) == sp.DaemonState.WAITING


RESTING = {     # what the last run can leave behind
    "well": {}, "missed": {sp.MISSED: "2026-12-28T06:00:00"}, "deleted": {sp.DELETED: {"local": 30, "remote": 0, "at": "2026-12-28T19:00:00", "names": ["a"]}},
    "twice": {sp.KEPT_TWICE: [["a", "b"]]}, "cut": {sp.CUT_OFF: "2026-12-28T10:00:00"}, "moved": {sp.MOVED: True}, "hash": {sp.HASH_WARNINGS: "w"}, "no times": {sp.NO_TIMES: True},
    "owed": {sp.RESYNC_STATUS: "FAILED", sp.RESYNC_REASON: "filters"},
    **{f"{kind} {n}": {sp.SYNC_STATUS: "FAILED", sp.JOB_ERROR: {"kind": kind, "message": "OLD", **more}, **({sp.RETRY_AT: "2026-12-28T19:20:00"} if n else {})}
       for kind, more in (("network", {}), ("empty", {"side": "local"}), ("base", {"back": True}), ("deletions", {}), ("login", {}), ("stopped", {}),
                          ("lock", {"lock": {"state": "running", "pid": 7}}), ("lock", {"lock": {"state": "unknown", "id": "1"}})) for n in (0, 1)},
}


@pytest.mark.parametrize("name", RESTING)
def test_what_goes_on_now_leaves_nothing_standing_of_the_last_run(name):
    """The class of "is syncing, a run was missed" for the run that makes up for it."""
    now, long = datetime(2026, 12, 28, 19, 10), "a-very-long-name-for-a-job-" * 3
    job = {sp.SYNC_STATUS: "COMPLETED", sp.RESYNC_STATUS: "COMPLETED", sp.LAST_GOOD: "2026-12-28T19:05:00", sp.LOCAL: "/b", sp.REMOTE: "c:j", **RESTING[name]}
    for busy, said in (({sp.CURRENTLY_SYNCING: long}, "syncing"), ({sp.QUEUED_PATHS: [long]}, "waiting")):
        status = {"running": True, sp.SYNC_JOBS: {long: job}, **busy}
        jobs = t.jobs_of(status, now)
        head = t.headline(status, jobs, now=now)
        assert said in head and ", " not in head and "needs you" not in head
        assert not jobs[0].text and not jobs[0].actions and said in jobs[0].short
        assert said in t.overall(status, jobs, now=now).lower()
    for pause in (None, {"until": None}, {"until": "2026-12-28T20:00:00"}):
        status = {"running": True, sp.SYNC_JOBS: {long: job}, sp.PAUSED: pause, sp.CONFIG_REFUSED: {"error": "x"} if pause else None}
        jobs = t.jobs_of(status, now)
        assert len(t.overall(status, jobs, now=now)) < 50 and "very-long" not in t.overall(status, jobs, now=now)
        if pause:
            assert "by itself in a moment" not in jobs[0].text and not jobs[0].text.endswith("by itself when it has ended.")


def test_no_button_for_a_deletion_that_would_be_refused():
    def card(n, of):
        return t.job_view("j", {sp.SYNC_STATUS: "FAILED", sp.LOCAL: "/b/j", sp.REMOTE: "c:j", sp.JOB_ERROR: {
            "kind": "deletions", "message": f"Many files are gone on this computer (>50%, {n} of {of}), more than one run may delete."}}, {})
    assert "delete" in dict(card(10, 11).actions) and "delete" not in dict(card(11, 11).actions) and "emptied it on purpose: delete the files in c:j yourself" in card(11, 11).text
    p = {"local": "/b/j", "remote": "c:j", "here_count": 8, "there_count": 0, "total": 8, "id": "1", "here": ["a"], "there": []}
    assert t.deletion_question("j", p).yes and not t.deletion_question("j", {**p, "all_gone": True}).yes


def test_what_two_more_readers_did_not_understand():
    empty = {"kind": "empty", "side": "local", "message": ""}
    v = view({**empty, "back": True}, next_run="2026-12-28T06:00:00")
    assert (v.state, v.held) == ("queue", True) and t.headline({"running": True}, [v], now=NOW) == "photos: folder is back"
    assert view({**empty, "back": True}).state == "wait"        # no planned run: somebody has to press
    assert view({**empty, "back": True}, next_run="2026-12-28T06:00:00", resync_reason="record").state == "wait"
    assert "delete the files in nas:photos yourself too" in view(empty).text
    v = view(empty, moved=True)
    assert "other folders for this job than at its last run" in v.text and v.actions[0][0] == "config"
    v = view(None, sync_status="FAILED")
    assert "settings as they are now" in v.text and "log says more" not in v.text
    v = view({"kind": "network", "message": "x"}, retry_at="2026-12-27T22:35:00", next_run="2026-12-28T06:00:00")
    assert "22:35" in v.text and "tomorrow" not in v.when
    v = t.job_view("j", {"sync_status": "COMPLETED", "resync_status": "COMPLETED", "next_run": "2026-12-28T06:00:00"}, {sp.SHUTTING_DOWN: True}, NOW)
    assert not v.actions and not v.when


def test_a_file_in_two_versions_does_not_hide_jobs_that_were_never_synced():
    twice = view(kept_twice=[["a.conflict1", "a.conflict2"]])
    assert t.headline({"running": True}, [twice], now=NOW).startswith("All synced at")
    head = t.headline({"running": True}, [twice, view(resync_status="NONE", last_good=None)], now=NOW)
    assert head.startswith("1 of 2 jobs not synced yet") and "two versions" in head
