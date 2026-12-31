"""Tests for the --check-access marker pre-flight: opt-in, and exact-match."""

import shutil
import subprocess
from datetime import datetime
from types import SimpleNamespace

import pytest

from rclone_bisync_manager import preview, resync_plan, sync, tray_text
from rclone_bisync_manager import status_protocol as sp
from rclone_bisync_manager.reasons import kind_of
from rclone_bisync_manager.subprocess_executor import check_access_marker
from rclone_bisync_manager.sync import resolve_access_check
from rclone_bisync_manager.sync_state_store import SyncState

TELL_ONCE = sync.tell_once


class FakeJob:
    def __init__(self, rclone_options=None, bisync_options=None, resync_options=None):
        self.rclone_options = rclone_options or {}
        self.bisync_options = bisync_options or {}
        self.resync_options = resync_options or {}


class FakeContext:
    def __init__(self, rclone_options=None, bisync_options=None, resync_options=None, job=None):
        self.rclone_options = rclone_options or {}
        self.bisync_options = bisync_options or {}
        self.resync_options = resync_options or {}
        self.job = job or FakeJob()


@pytest.fixture
def marker_name(monkeypatch):
    """Pin the configured marker filename without loading a real config."""
    class FakeConfig:
        rclone_test_file_name = "RCLONE_TEST"

    monkeypatch.setattr("rclone_bisync_manager.config.get_config", lambda: FakeConfig())
    return "RCLONE_TEST"


def test_check_disabled_when_check_access_absent(marker_name):
    """The default: no check_access in config means no marker is required."""
    enabled, _ = resolve_access_check(FakeContext())
    assert enabled is False


def test_check_enabled_by_yaml_null(marker_name):
    """`check_access:` with no value is YAML null, meaning "pass the bare flag"."""
    enabled, filename = resolve_access_check(FakeContext(rclone_options={"check_access": None}))
    assert enabled is True
    assert filename == "RCLONE_TEST"


def test_check_enabled_by_true(marker_name):
    enabled, _ = resolve_access_check(FakeContext(rclone_options={"check_access": True}))
    assert enabled is True


def test_check_disabled_by_explicit_false(marker_name):
    enabled, _ = resolve_access_check(FakeContext(rclone_options={"check_access": False}))
    assert enabled is False


def test_check_enabled_per_job(marker_name):
    """A job can opt in even when the global options don't."""
    enabled, _ = resolve_access_check(FakeContext(job=FakeJob({"check_access": None})))
    assert enabled is True


def test_custom_marker_filename_is_honored(marker_name):
    """rclone's --check-filename renames the marker; we must look for the same name."""
    _, filename = resolve_access_check(
        FakeContext(rclone_options={"check_access": None, "check_filename": "MY_MARKER"})
    )
    assert filename == "MY_MARKER"


def lsf(returncode, stdout="", stderr=""):
    return lambda command: SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr)


@pytest.mark.parametrize("returncode, stdout, state", [
    (0, "RCLONE_TEST\nnotes.txt\nsubdir/\n", None),
    (0, "notes.txt\n", "no_file"),
    (0, "RCLONE_TESTING.txt\n", "no_file"),        # whole names, not parts of them
    (0, "RCLONE_TEST/\n", "a_folder"),              # a folder is not the file: rclone refuses it
    (0, "", "empty"),
    (3, "", "no_folder"),
    (1, "", "unreadable")])
def test_what_the_look_finds(returncode, stdout, state):
    assert check_access_marker("remote:data", "RCLONE_TEST", [], lsf(returncode, stdout))[0] == state


def test_rclones_words_come_with_an_unreadable_side():
    run = lsf(1, stderr="dial tcp: connection refused\n")
    assert check_access_marker("remote:gone", "RCLONE_TEST", [], run) == ("unreadable", "dial tcp: connection refused")


def context(remote="data", had=False, config=None):
    state = SyncState()
    if had:
        state.last_good_times["x"] = datetime.now()
        state.folders["x"] = [f"r:{remote}", "/b/x"]
    options = {"check_access": None, **({"config": config} if config else {})}
    return SimpleNamespace(job=SimpleNamespace(local="x", rclone_remote="r", remote=remote, rclone_options=options,
                                               bisync_options={}, resync_options={}),
                           rclone_options={}, bisync_options={}, resync_options={}, exclusion_rules_file=None,
                           force_resync=False, dry_run=False, recorder=None,
                           state_store=SimpleNamespace(sync_state=state, save=lambda: None))


def looks(monkeypatch, here, there, must_have=False, said=""):
    monkeypatch.setattr(sync, "check_access_marker", lambda path, *a: (there, said) if path.startswith("r:") else (here, said))
    monkeypatch.setattr(sync, "_must_have_files", lambda *a: must_have)
    monkeypatch.setattr(sync, "tell_once", lambda *a: None)
    monkeypatch.delenv("RCLONE_CONFIG", raising=False)


AWAY_WORDS = "2026/12/31 10:00:00 CRITICAL: Failed to lsf: dial tcp 127.0.0.1:1: connect: connection refused"


def stopped(ctx, local="/b/x", remote="r:data"):
    with pytest.raises(sync.SyncError) as e:
        sync.check_marker("x", local, remote, "RCLONE_TEST", ctx)
    return e.value


@pytest.mark.parametrize("here, there", [("no_file", "unreadable"), (None, "unreadable"), ("unreadable", None),
                                         ("no_folder", "unreadable")])
def test_a_side_that_is_away_stops_the_look_and_is_told_as_away(monkeypatch, here, there):
    """No rclone run follows, with or without --check-access, and nothing is made for a folder that is not there."""
    looks(monkeypatch, here, there, said=AWAY_WORDS)
    ctx = context()
    message = str(stopped(ctx))
    assert kind_of(message) == "network" and "check_access" not in message
    assert ctx.at_resync      # the first sync was due: it stays due, and is tried again like one rclone gave up
    assert ctx.state_store.sync_state.resync_status["x"] == "FAILED"


def test_an_away_side_of_a_job_in_use_owes_nothing(monkeypatch):
    looks(monkeypatch, None, "unreadable", said=AWAY_WORDS)
    ctx = context(had=True)
    ctx.state_store.sync_state.resync_status["x"] = "COMPLETED"
    stopped(ctx)
    assert ctx.state_store.sync_state.resync_status["x"] == "COMPLETED" and not getattr(ctx, "at_resync", False)
    ctx.force_resync = True       # a resync that was asked for is not forgotten
    stopped(ctx)
    assert ctx.state_store.sync_state.resync_status["x"] == "FAILED" and ctx.at_resync


@pytest.mark.parametrize("state", ["empty", "no_folder"])
def test_an_empty_side_of_a_job_that_had_files_stops_the_look(monkeypatch, state):
    looks(monkeypatch, state, None, must_have=True)
    message = str(stopped(context()))
    assert kind_of(message) == "empty" and "/b/x is empty or missing" in message
    looks(monkeypatch, state, None, must_have=False)        # a new job: nothing is made before the file is there
    assert kind_of(str(stopped(context()))) == "marker"


def refused(ctx, local="/b/x", remote="r:data"):
    error = stopped(ctx, local, remote)
    assert kind_of(str(error)) == "marker"
    return error


def commands(error):
    return error.commands.split("\n") if error.commands else []


def test_the_commands_are_for_the_side_that_lacks_the_file(monkeypatch):
    looks(monkeypatch, None, "no_file")
    assert commands(refused(context())) == ["rclone touch r:data/RCLONE_TEST"]
    looks(monkeypatch, "no_folder", None)
    assert commands(refused(context())) == ["mkdir -p /b/x", "touch /b/x/RCLONE_TEST"]
    looks(monkeypatch, None, "no_file")
    assert commands(refused(context(config="/c d/r.conf"), remote="r:")) == ["rclone touch --config '/c d/r.conf' r:RCLONE_TEST"]


@pytest.mark.parametrize("state", ["empty", "no_folder"])
def test_a_folder_that_is_empty_or_gone_is_asked_about_first(monkeypatch, state):
    """With the state lost, this is how a drive that is away looks."""
    looks(monkeypatch, state, None)
    message = str(refused(context()))
    assert message.startswith("Access check failed for x. Does a drive or share belong at /b/x that is not mounted now?")


def test_nothing_is_made_where_a_drive_is_not_mounted(monkeypatch):
    looks(monkeypatch, "no_folder", "no_file")
    monkeypatch.setattr("rclone_bisync_manager.preview.missing_drive", lambda path: "/media/usb")
    error = refused(context())
    assert str(error).startswith("Access check failed for x. No drive is mounted at /media/usb")
    assert commands(error) == ["rclone touch r:data/RCLONE_TEST"]


def test_options_that_say_where_on_the_storage_are_named(monkeypatch):
    looks(monkeypatch, None, "no_file")
    monkeypatch.setattr(sync, "storage_options", lambda: {"drive_shared_with_me", "drive_root_folder_id", "kdrive_drive_id"})
    ctx = context()
    ctx.job.rclone_options = {"check_access": None, "drive_shared_with_me": None, "drive_root_folder_id": "secret-id"}
    message = str(refused(ctx))
    assert "drive_root_folder_id, drive_shared_with_me" in message and "secret-id" not in message
    assert "for its kind of storage" not in str(refused(context()))


def test_a_job_that_has_synced_is_told_to_find_out_first(monkeypatch):
    looks(monkeypatch, None, "no_file")
    assert "find out why it is gone" in str(refused(context(had=True)))
    assert "find out why it is gone" not in str(refused(context()))


def test_a_folder_of_that_name_gets_no_command(monkeypatch):
    looks(monkeypatch, "a_folder", None)
    error = refused(context())
    assert "is a folder" in str(error) and not error.commands


NASTY = ["plain/RCLONE_TEST", "a b/Ärger's Plan", 'quo"te $HOME `x` !', "back\\slash \\\\ two", "end\\", "'", "~x;&|*?()"]


@pytest.mark.parametrize("shell", ["bash", "fish", "zsh"])
def test_a_quoted_word_is_read_as_it_is(shell):
    if not shutil.which(shell):
        pytest.skip(f"no {shell}")
    for text in NASTY:
        said = subprocess.run([shell, "-c", f"printf %s {sync.shell_word(text)}"], capture_output=True, text=True)
        assert said.stdout == text, (shell, text, sync.shell_word(text), said.stderr)


def test_the_notification_leaves_the_commands_to_the_window(monkeypatch):
    told = []
    looks(monkeypatch, None, "no_file")
    monkeypatch.setattr(sync, "tell_once", TELL_ONCE)
    monkeypatch.setattr(sync, "notify_user", lambda title, body, key: told.append((title, body)))
    monkeypatch.setattr(sync, "_shutting_down", lambda: False)
    sync.TOLD.pop("x", None)
    refused(context())
    title, body = told[0]
    assert title == "x: the check file is missing" and body.startswith("There is no file RCLONE_TEST in r:data.")
    assert "rclone touch" not in body and "The window and the log have the commands." in body


def window(key, error, local="/b/x"):
    said = {"kind": kind_of(str(error)), "message": str(error), "side": "remote", "timestamp": datetime.now().isoformat(),
            **({"commands": error.commands} if error.commands else {})}
    return tray_text.job_view(key, {sp.JOB_ERROR: said, sp.SYNC_STATUS: "FAILED", sp.LOCAL: local, sp.REMOTE: "r:data"}, {})


def test_the_window_shows_the_commands(monkeypatch):
    looks(monkeypatch, None, "no_file")
    view = window("x", refused(context()))
    assert view.title == "Waiting: the check file is missing" and view.commands == "rclone touch r:data/RCLONE_TEST"
    assert view.text.startswith("There is no file RCLONE_TEST in r:data.") and view.text.endswith("\nIn a terminal:\n" + view.commands)


@pytest.mark.parametrize("key", ["my job. The folder of a. b", "a\nb. c"])
def test_no_rest_of_the_jobs_name_stays_in_front(monkeypatch, key):
    looks(monkeypatch, None, "no_file")
    with pytest.raises(sync.SyncError) as e:
        sync.check_marker(key, "/b/x", "r:data", "RCLONE_TEST", context())
    assert window(key, e.value).text.startswith("There is no file")


def test_a_folder_name_that_reads_like_the_window_does_not_spoil_the_commands(monkeypatch):
    looks(monkeypatch, "no_file", None)
    local = "/b/x\nIn a terminal:\necho HI"
    view = window("x", refused(context(), local=local), local)
    assert view.commands == f"mkdir -p {sync.shell_word(local)}\ntouch {sync.shell_word(local + '/RCLONE_TEST')}"


@pytest.mark.parametrize("general, job, on", [
    ({"resync_options": {"check_access": False}, "rclone_options": {"check_access": None}}, {}, True),     # the bisync has it
    ({"resync_options": {"check_access": None}}, {}, True),
    ({"rclone_options": {"check_access": None}}, {"rclone_options": {"check_access": False}}, False)])
def test_the_look_is_taken_where_any_run_of_the_job_has_the_check(marker_name, general, job, on):
    assert resolve_access_check(FakeContext(**general, job=FakeJob(**job)))[0] is on


def test_rclones_variables_count_as_rclone_reads_them(marker_name, monkeypatch):
    monkeypatch.setenv("RCLONE_CHECK_ACCESS", "true")
    monkeypatch.setenv("RCLONE_CHECK_FILENAME", "OTHER")
    assert resolve_access_check(FakeContext()) == (True, "OTHER")
    assert resolve_access_check(FakeContext({"check_filename": "MINE"})) == (True, "MINE")
    monkeypatch.setenv("RCLONE_CHECK_ACCESS", "false")
    assert resolve_access_check(FakeContext())[0] is False


def test_the_look_can_be_stopped_like_every_listing_of_a_run(monkeypatch):
    ran = []
    monkeypatch.setattr(sync, "run_rclone_command",
                        lambda command, ctx, env=None: ran.append(command[:2]) or SimpleNamespace(returncode=0, stdout="RCLONE_TEST\n", stderr=""))
    sync.check_marker("x", "/b/x", "r:data", "RCLONE_TEST", context())
    assert ran == [["rclone", "lsf"], ["rclone", "lsf"]]


FAILED_CHECK = "2026/12/31 09:25:55 ERROR : Access test failed: Path1 count {}, Path2 count {} - RCLONE_TEST\n"


@pytest.mark.parametrize("counts, more, words", [
    ((0, 0), "", "Or the file is not there"),
    ((1, 0), "", "or it is not there (any more)"),
    ((2, 1), "2026/12/31 09:25:55 ERROR : -          Access test failed: Path1 file not found in Path2 - sub/RCLONE_TEST\n",
     "sub/RCLONE_TEST")])
def test_rclones_own_check_is_told_in_plain_words(counts, more, words):
    said = sync.explain(FAILED_CHECK.format(*counts) + more + "ERROR : Bisync critical error: check file check failed\n")
    assert words in said and kind_of(said) == "marker_unseen"


def test_the_look_before_a_resync_is_without_the_check():
    """With it rclone names no file where the check file is missing."""
    assert "check_access" in resync_plan._NOT_HERE


def test_the_card_says_that_a_resync_follows():
    said = FAILED_CHECK.format(0, 0) + "ERROR : Bisync aborted. Must run --resync to recover.\n"
    assert "asks for a resync" in sync.explain(said) and "asks for a resync" not in sync.explain(FAILED_CHECK.format(0, 0))


def test_the_look_before_a_resync_switches_the_variable_off():
    ran = []

    def run(command):
        ran.append(command)
        return SimpleNamespace(returncode=0, stderr="Resync is copying files to - Path1", stdout="[]")

    resync_plan.make("r:data", "/b/x", {}, ["a"], ["b"], run, "newer")
    assert "--check-access=false" in ran[0]


def mounted(monkeypatch, *points, holds=()):
    """A computer where just these folders are mount points, and these hold files."""
    monkeypatch.setattr(preview.os.path, "ismount", lambda folder: folder in ("/", *points))
    monkeypatch.setattr(preview, "_holds_something", lambda folder: folder in holds)


@pytest.mark.parametrize("points, path, drive", [
    (("/run",), "/run/media/me/STICK/photos", "/run/media/me/STICK"),                    # /run is a mount on most systems
    (("/run", "/run/media/me"), "/run/media/me/STICK", "/run/media/me/STICK"),
    (("/run", "/run/media/me/STICK"), "/run/media/me/STICK/photos", None),
    (("/media",), "/media/STICK/photos", "/media/STICK"),
    (("/media", "/media/STICK"), "/media/STICK/photos", None)])
def test_a_mount_above_the_drives_place_says_nothing_about_the_drive(monkeypatch, points, path, drive):
    mounted(monkeypatch, *points)
    assert preview.missing_drive(path, "/nonexistent") == drive


def test_a_folder_with_files_there_is_no_drive(monkeypatch):
    mounted(monkeypatch, "/run", holds=("/run/media/me/plain",))
    assert preview.missing_drive("/run/media/me/plain/photos", "/nonexistent") is None
    mounted(monkeypatch, holds=("/media/plain",))            # no mount in between: as it always was
    assert preview.missing_drive("/media/plain/photos", "/nonexistent") == "/media/plain"


def test_a_drive_in_fstab_below_a_mounted_one_is_missed(monkeypatch, tmp_path):
    (tmp_path / "fstab").write_text("UUID=1 /mnt/data/usb ext4 noauto 0 0\n")
    mounted(monkeypatch, "/mnt/data")
    assert preview.missing_drive("/mnt/data/usb/photos", str(tmp_path / "fstab")) == "/mnt/data/usb"


def test_the_card_names_the_variable_where_the_config_asks_for_nothing(monkeypatch):
    looks(monkeypatch, None, "no_file")
    monkeypatch.setenv("RCLONE_CHECK_ACCESS", "true")
    ctx = context()
    ctx.job.rclone_options = {}
    message = str(refused(ctx))
    assert "The variable RCLONE_CHECK_ACCESS asks" in message and "config" not in message


def test_only_options_of_a_storage_are_named(monkeypatch):
    looks(monkeypatch, None, "no_file")
    monkeypatch.setattr(sync, "storage_options", lambda: {"drive_shared_with_me", "drive_root_folder_id", "kdrive_drive_id"})
    ctx = context()
    ctx.job.rclone_options = {"check_access": None, "http_proxy": "x", "cache_dir": "/c", "kdrive_drive_id": "1"}
    message = str(refused(ctx))
    assert "(kdrive_drive_id)" in message


@pytest.mark.parametrize("due, dropped", [("COMPLETED", True), ("FAILED", False)])
def test_a_resync_that_was_only_asked_for_is_said_to_be_dropped(monkeypatch, due, dropped):
    def stop(*a, **k):
        raise sync.SyncError(sync.STOPPED)
    monkeypatch.setattr(sync, "run_rclone_command", stop)
    ctx = context(had=True)
    ctx.force_resync = True
    ctx.state_store.sync_state.resync_status["x"] = due
    with pytest.raises(sync.SyncError) as e:
        sync.check_marker("x", "/b/x", "r:data", "RCLONE_TEST", ctx)
    assert ("is dropped" in str(e.value)) is dropped and kind_of(str(e.value)) == "stopped"


def rclone_says(monkeypatch, answer):
    """`rclone config providers` as a made-up rclone answers it; an exception is raised."""
    def run(command, **kw):
        if isinstance(answer, Exception):
            raise answer
        return SimpleNamespace(returncode=0, stdout=answer, stderr="")
    monkeypatch.setattr(sync.subprocess, "run", run)


def test_the_options_of_a_storage_are_read_from_rclones_own_list(monkeypatch):
    rclone_says(monkeypatch, '[{"Prefix": "drive", "Options": [{"Name": "root_folder_id"}]}, '
                             '{"Prefix": "local", "Options": [{"Name": "nounc"}]}]')
    assert sync.storage_options() == {"drive_root_folder_id"}       # what is for this computer moves nothing over there


@pytest.mark.parametrize("answer", [
    FileNotFoundError("rclone"), subprocess.TimeoutExpired("rclone", 30), "", "Error: unknown command", "null", "{}",
    '{"a": 1}', '[{"Prefix": "drive"}]', '[{"Prefix": "drive", "Options": null}]'])
def test_the_card_comes_where_rclone_cannot_be_asked(monkeypatch, answer):
    looks(monkeypatch, None, "no_file")
    rclone_says(monkeypatch, answer)
    ctx = context()
    ctx.job.rclone_options = {"check_access": None, "drive_root_folder_id": "1"}
    error = refused(ctx)
    assert "kind of storage" not in str(error) and commands(error) == ["rclone touch r:data/RCLONE_TEST"]
