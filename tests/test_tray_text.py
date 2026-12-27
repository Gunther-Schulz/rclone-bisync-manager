"""What the tray says about a job, and what it asks before something is deleted or written."""

import json
from datetime import datetime
from types import SimpleNamespace

from rclone_bisync_manager import preview, status_server, tray_text as t
from rclone_bisync_manager.sync_state_store import SyncStateStore

NOW = datetime(2026, 12, 27, 22, 30)
P = {"local": "/b/photos", "remote": "nas:photos", "mounted_at": "/", "missing_drive": None, "resync_mode": "newer",
     "backup": "/b/.old/photos", "id": "x", "total": 8, "here": ["a", "b"], "here_count": 2, "there": [], "there_count": 0}


def view(error=None, **job):
    job = {"sync_status": "FAILED" if error else "COMPLETED", "resync_status": "COMPLETED", "error": error,
           "local": "/b/photos", "remote": "nas:photos", "last_sync": "2026-12-27T22:21:00",
           "last_good": "2026-12-26T21:51:00", **job}
    return t.job_view("photos", job, {}, NOW)


def test_times():
    assert t.when("2026-12-27T22:05:01.5", NOW) == "22:05" and t.when("2026-12-28T06:00:00", NOW) == "tomorrow 06:00"
    assert t.when("2025-01-03T06:00:00", NOW) == "3 Jan 2025 06:00" and t.when(None, NOW) == ""


def test_a_failed_job_tells_attempt_and_last_good_run_apart():
    v = view({"kind": "other", "message": "why"})
    assert (v.state, v.text) == ("bad", "why") and v.when.startswith("tried 22:21, last good run yesterday 21:51")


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
    assert "2 files to /b/photos" in q.text and "the newer one wins" in q.text and "/b/.old/photos" in q.text
    assert t.deletion_question("photos", {**P, "here_count": 0}).request == {}


def test_headline():
    bad, ok = view({"kind": "deletions", "message": "than max_delete allows"}), view()
    assert t.headline({"running": True}, [bad, ok]) == "1 job needs you" and t.headline({"running": True}, [ok]) == "All in sync"
    assert t.headline(None, []) == "The daemon is not running"


def test_missing_drive_is_read_from_fstab(tmp_path, monkeypatch):
    fstab = tmp_path / "fstab"
    fstab.write_text("# x\nUUID=1 /mnt/big\\040disk ext4 defaults 0 0\nUUID=2 / ext4 defaults 0 1\n")
    monkeypatch.setattr(preview.os.path, "ismount", lambda p: p in ("/", "/run/media/me/STICK"))
    assert preview.missing_drive("/mnt/big disk/photos", fstab) == "/mnt/big disk"
    assert preview.missing_drive("/home/me/photos", fstab) is None
    assert preview.missing_drive("/run/media/me/OTHER/photos", fstab) == "/run/media/me/OTHER"
    assert preview.missing_drive("/run/media/me/STICK/photos", fstab) is None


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
    job = SimpleNamespace(active=True, local="photos", rclone_remote="nas", remote="photos", schedule=None)
    config = SimpleNamespace(_config=SimpleNamespace(sync_jobs={"photos": job}, local_base_path="/b", log_file_path="/l/x"))
    s = json.loads(status_server.generate_status_report(SimpleNamespace(in_limbo=False), config))
    assert list(s["sync_errors"]) == ["/b/photos"]
    got = s["sync_jobs"]["photos"]
    assert got["next_run"] is None and got["last_good"].startswith("2026-01-01") and got["last_sync"].startswith("2026-01-02")
    assert got["error"]["kind"] == "deletions"
