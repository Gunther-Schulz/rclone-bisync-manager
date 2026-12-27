"""The add-sync channel: a request is kept, replaced or refused, and the answer says which."""

import json
import socket
import threading
import time
from types import SimpleNamespace

import pytest

import rclone_bisync_manager.daemon_functions as df
import rclone_bisync_manager.daemon_state as ds
from rclone_bisync_manager import daemon_client as client, runtime_paths


@pytest.fixture
def state(tmp_path, monkeypatch):
    s = ds.DaemonRuntimeState()
    s.in_limbo = False
    jobs = {k: SimpleNamespace(local=k, active=True) for k in ("photos", "music")}
    monkeypatch.setattr(ds, "daemon_state", s)
    monkeypatch.setattr(df, "_daemon_config", SimpleNamespace(
        _config=SimpleNamespace(sync_jobs=jobs, local_base_path=str(tmp_path))))
    monkeypatch.setattr(df, "missing_drive", lambda path: None)
    return s


def waiting(s):
    return list(s.sync_queue.queue)


def test_a_request_during_the_run_runs_afterwards(state):
    state.currently_syncing = "photos"
    ok, said = df.request_sync("photos", resync=True)
    assert ok and "right after" in said and waiting(state) == [("photos", False, True)]


def test_the_schedule_adds_nothing_to_a_running_or_waiting_job(state):
    state.currently_syncing = "photos"
    df.add_to_sync_queue("photos")
    df.add_to_sync_queue("music")
    df.add_to_sync_queue("music")
    assert waiting(state) == [("music", False, False)]


def test_a_resync_replaces_a_waiting_forced_run(state):
    df.request_sync("photos", force_bisync=True)
    ok, said = df.request_sync("photos", resync=True)
    assert ok and "resync now" in said and waiting(state) == [("photos", False, True)]


def test_force_never_joins_a_waiting_resync(state):
    df.request_sync("photos", resync=True)
    ok, _ = df.request_sync("photos", force_bisync=True)
    assert not ok and waiting(state) == [("photos", False, True)]


def test_approved_deletions_need_the_last_look_and_never_use_force(state):
    assert not df.request_sync("photos", approved="x")[0] and not waiting(state)
    state.previews["photos"] = SimpleNamespace(id="x")
    assert df.request_sync("photos", force_bisync=True, approved="x")[0]
    assert waiting(state) == [("photos", False, False)] and state.approved["photos"].id == "x"
    df.request_sync("photos", resync=True)
    assert not state.approved


@pytest.mark.parametrize("change, words", [
    (dict(config_invalid=True), "config file has an error"), (dict(shutting_down=True), "shutting down")])
def test_a_request_that_cannot_run_is_refused(state, change, words):
    vars(state).update(change)
    ok, said = df.request_sync("photos")
    assert not ok and words in said and not waiting(state)


def test_no_resync_into_the_place_of_a_missing_drive(state, monkeypatch):
    monkeypatch.setattr(df, "missing_drive", lambda path: "/mnt/big")
    ok, said = df.request_sync("photos", resync=True)
    assert not ok and "/mnt/big" in said and not waiting(state)
    assert df.request_sync("photos")[0]


def test_a_silent_client_keeps_nobody_waiting(state, tmp_path_factory, monkeypatch):
    path = str(tmp_path_factory.mktemp("s") / "a")
    monkeypatch.setattr(df, "get_add_sync_socket_path", lambda: path)
    monkeypatch.setattr(client, "get_add_sync_socket_path", lambda: path)
    t = threading.Thread(target=df.handle_add_sync_request, daemon=True)
    t.start()
    silent = socket.socket(socket.AF_UNIX)
    for _ in range(50):
        try:
            silent.connect(path)
            break
        except OSError:
            time.sleep(.02)
    start = time.monotonic()
    assert client.request_add_sync("photos") == "OK"        # what a tray of 0.4.0b5 gets as well
    answer = client.request_run("nothere")
    assert answer["status"] == "error" and "no job nothere" in answer["message"]
    assert time.monotonic() - start < 2
    with socket.socket(socket.AF_UNIX) as old:
        old.connect(path)
        old.sendall(json.dumps({"job_key": "music"}).encode())
        assert old.recv(100) == b"OK"
    state.running = False
    t.join(3)
    silent.close()
