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


def test_a_resync_knows_which_sides_were_empty_when_the_user_was_asked(state):
    state.looks["photos"] = ("l", {"local"})
    assert not df.request_sync("photos", resync=True, looked="old")[0] and not waiting(state)
    assert df.request_sync("photos", resync=True, looked="l")[0] and state.may_be_empty == {"photos": {"local"}}
    df.request_sync("photos", resync=True)      # an older tray, which looks at nothing
    assert not state.may_be_empty


def test_only_a_few_looks_at_a_time(state, monkeypatch):
    monkeypatch.setattr(df, "build_sync_context", lambda key, config: SimpleNamespace(
        local_base_path="/b", job=SimpleNamespace(local=key, remote=key, rclone_remote="nas")))
    monkeypatch.setattr(df, "options_for", lambda *a: {"backup_dir1": "x", "backup_dir2": "y"})
    state.looking.add("photos")
    with pytest.raises(ValueError, match="being compared already"):
        df.preview_job("photos")
    monkeypatch.setattr(df, "look", lambda key, config, plan: ({"local"}, "no record"))
    found = df.preview_job("music")
    assert found["problem"] == "no record" and state.looks["music"] == (found["look"], {"local"})
    assert state.looking == {"photos"}


def test_the_status_has_the_queue_in_its_order(state):
    from rclone_bisync_manager.status_server import _in_turn
    keys = [f"job{i}" for i in range(9, 0, -1)]
    df._daemon_config._config.sync_jobs.update(dict.fromkeys(keys))
    for k in keys:
        df.request_sync(k)
    assert _in_turn(state) == keys


def test_a_folder_that_hangs_does_not_hold_the_status():
    from rclone_bisync_manager.status_server import _Later
    later, free = _Later(), threading.Event()
    start = time.monotonic()
    assert later.get("a", free.wait) is None and later.get("a", free.wait) is None and later.queue.qsize() <= 1
    assert time.monotonic() - start < 1
    free.set()
    for _ in range(100):
        if later.known.get("a"):
            break
        time.sleep(.02)
    assert later.get("a", free.wait) is True


@pytest.mark.parametrize("line, refused", [
    ("add-sync a -d", "syncs for real"), ("add-sync -d a b", "sync a b -d"), ("daemon reload -d", "-d"), ("daemon pause -d", "-d"), ("daemon stop -d", "-d"),
    ("daemon resume --hours 2", "--hours"), ("add-sync a --console-log", "--console-log"), ("daemon stop --console-log", "--console-log"),
    ("sync --force-bisync", "names"), ("sync --resync a --force-bisync", "names"), ("sync --resync", "names"),
    ("sync a --resync", None), ("sync --resync a", None), ("sync a --force-bisync", None), ("sync a --console-log", None), ("add-sync a --config x", None),
    ("sync a -d", None), ("sync -d", None), ("daemon start -d --config x", None), ("daemon pause --hours 2", None), ("add-sync a", None),
    ("daemon stop --config x", None)])
def test_an_option_the_command_would_drop_is_refused(line, refused, monkeypatch, capsys):
    from rclone_bisync_manager import cli
    monkeypatch.setattr("sys.argv", ["rclone-bisync-manager", *line.split()])
    if not refused:
        cli.parse_args()
        return
    with pytest.raises(SystemExit) as e:
        cli.parse_args()
    assert e.value.code == 2 and refused in capsys.readouterr().err


@pytest.mark.parametrize("named, resync, fine", [(["a"], ["b"], False), (None, ["typo"], False), (["a"], ["a"], True), (["a"], [], True), (None, ["b"], True)])
def test_a_name_after_resync_is_never_dropped(named, resync, fine, monkeypatch):
    from rclone_bisync_manager import commands
    ran = []
    monkeypatch.setattr(commands, "daemon_is_running", lambda: False)
    monkeypatch.setattr(commands, "acquire_sync_lock", lambda: (None, None))
    monkeypatch.setattr(commands, "release_sync_lock", lambda lock: None)
    monkeypatch.setattr(commands, "handle_filter_changes", lambda: None)
    monkeypatch.setattr(commands, "build_sync_context", lambda *a, **k: SimpleNamespace(log_state=SimpleNamespace(last_log_position=0)))
    monkeypatch.setattr(commands, "perform_sync_operations", lambda key, context: ran.append(key) or True)
    config = SimpleNamespace(specific_sync_jobs=named, _config=SimpleNamespace(sync_jobs={k: SimpleNamespace(active=True) for k in "ab"}))
    assert (commands.run_sync(SimpleNamespace(resync=resync, dry_run=False), config) == 0) is fine and bool(ran) is fine
