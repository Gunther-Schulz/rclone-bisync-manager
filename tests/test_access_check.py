"""Tests for the --check-access marker pre-flight: opt-in, and exact-match."""

import shutil
import subprocess
from datetime import datetime
from types import SimpleNamespace

import pytest

from rclone_bisync_manager import resync_plan, sync, tray_text
from rclone_bisync_manager import status_protocol as sp
from rclone_bisync_manager.reasons import kind_of
from rclone_bisync_manager.subprocess_executor import check_access_marker
from rclone_bisync_manager.sync import resolve_access_check
from rclone_bisync_manager.sync_state_store import SyncState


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


def lsf(monkeypatch, returncode, stdout="", stderr=""):
    monkeypatch.setattr("rclone_bisync_manager.subprocess_executor.subprocess.run",
                        lambda *a, **k: SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr))


@pytest.mark.parametrize("returncode, stdout, state", [
    (0, "RCLONE_TEST\nnotes.txt\nsubdir/\n", None),
    (0, "notes.txt\n", "no_file"),
    (0, "RCLONE_TESTING.txt\n", "no_file"),        # whole names, not parts of them
    (0, "RCLONE_TEST/\n", "a_folder"),              # a folder is not the file: rclone refuses it
    (0, "", "empty"),
    (3, "", "no_folder"),
    (1, "", "unreadable")])
def test_what_the_look_finds(monkeypatch, returncode, stdout, state):
    lsf(monkeypatch, returncode, stdout)
    assert check_access_marker("remote:data", "RCLONE_TEST")[0] == state


def test_rclones_words_come_with_an_unreadable_side(monkeypatch):
    lsf(monkeypatch, 1, stderr="dial tcp: connection refused\n")
    assert check_access_marker("remote:gone", "RCLONE_TEST") == ("unreadable", "dial tcp: connection refused")


def context(remote="data", had=False, config=None):
    state = SyncState()
    if had:
        state.last_good_times["x"] = datetime.now()
        state.folders["x"] = [f"r:{remote}", "/b/x"]
    options = {"check_access": None, **({"config": config} if config else {})}
    return SimpleNamespace(job=SimpleNamespace(local="x", rclone_remote="r", remote=remote, rclone_options=options,
                                               bisync_options={}, resync_options={}),
                           rclone_options={}, bisync_options={}, resync_options={}, exclusion_rules_file=None,
                           force_resync=False, state_store=SimpleNamespace(sync_state=state))


def looks(monkeypatch, here, there, must_have=False):
    monkeypatch.setattr(sync, "check_access_marker", lambda path, *a: (there if ":" in path else here, ""))
    monkeypatch.setattr(sync, "_must_have_files", lambda *a: must_have)
    monkeypatch.delenv("RCLONE_CONFIG", raising=False)


def test_a_side_that_cannot_be_looked_at_is_left_to_the_run(monkeypatch):
    for here, there in (("no_file", "unreadable"), (None, "unreadable"), ("unreadable", None)):
        looks(monkeypatch, here, there)
        sync.check_marker("x", "/b/x", "r:data", "RCLONE_TEST", context())


def test_an_unreadable_side_stops_a_job_that_has_the_check_for_one_kind_of_run_only(monkeypatch):
    looks(monkeypatch, "no_file", "unreadable")
    ctx = context()
    ctx.job.rclone_options, ctx.job.resync_options = {}, {"check_access": None}     # no bisync would be checked
    with pytest.raises(sync.SyncError) as e:
        sync.check_marker("x", "/b/x", "r:data", "RCLONE_TEST", ctx)
    assert "could not be looked at" in str(e.value)


@pytest.mark.parametrize("state", ["empty", "no_folder"])
def test_an_empty_side_of_a_job_that_had_files_is_left_to_the_run(monkeypatch, state):
    looks(monkeypatch, state, None, must_have=True)
    sync.check_marker("x", "/b/x", "r:data", "RCLONE_TEST", context())
    looks(monkeypatch, state, None, must_have=False)        # a new job: nothing is made before the file is there
    with pytest.raises(sync.SyncError):
        sync.check_marker("x", "/b/x", "r:data", "RCLONE_TEST", context())


def refused(ctx, local="/b/x", remote="r:data"):
    with pytest.raises(sync.SyncError) as e:
        sync.check_marker("x", local, remote, "RCLONE_TEST", ctx)
    assert kind_of(str(e.value)) == "marker"
    return str(e.value)


def commands(message):
    return message.split(sync.IN_A_TERMINAL)[1].split("\n")


def test_the_commands_are_for_the_side_that_lacks_the_file(monkeypatch):
    looks(monkeypatch, None, "no_file")
    assert commands(refused(context())) == ["rclone touch r:data/RCLONE_TEST"]
    looks(monkeypatch, "no_folder", None)
    assert commands(refused(context())) == ["mkdir -p /b/x", "touch /b/x/RCLONE_TEST"]
    looks(monkeypatch, None, "no_file")
    assert commands(refused(context(config="/c d/r.conf"), remote="r:")) == ["rclone touch --config '/c d/r.conf' r:RCLONE_TEST"]


def test_a_job_that_has_synced_is_told_to_find_out_first(monkeypatch):
    looks(monkeypatch, None, "no_file")
    assert "find out why it is gone" in refused(context(had=True))
    assert "find out why it is gone" not in refused(context())


def test_a_folder_of_that_name_gets_no_command(monkeypatch):
    looks(monkeypatch, "a_folder", None)
    message = refused(context())
    assert "is a folder" in message and sync.IN_A_TERMINAL not in message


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
    monkeypatch.setattr(sync, "notify_user", lambda title, body, key: told.append((title, body)))
    monkeypatch.setattr(sync, "_shutting_down", lambda: False)
    looks(monkeypatch, None, "no_file")
    sync.TOLD.pop("x", None)
    sync.tell_once("x", "Sync of x: failed", refused(context()))
    title, body = told[0]
    assert title == "x: the check file is missing" and body.startswith("There is no file RCLONE_TEST in r:data.")
    assert "rclone touch" not in body and "The window and the log have the commands." in body


def test_the_window_shows_the_commands(monkeypatch):
    looks(monkeypatch, None, "no_file")
    message = refused(context())
    error = {"kind": kind_of(message), "message": message, "side": "remote", "timestamp": datetime.now().isoformat()}
    view = tray_text.job_view("x", {sp.JOB_ERROR: error, sp.SYNC_STATUS: "FAILED", sp.LOCAL: "/b/x", sp.REMOTE: "r:data"}, {})
    assert view.title == "Waiting: the check file is missing"
    assert view.text.startswith("There is no file RCLONE_TEST in r:data.") and view.text.endswith("rclone touch r:data/RCLONE_TEST")


FAILED_CHECK = "2026/12/31 09:25:55 ERROR : Access test failed: Path1 count {}, Path2 count {} - RCLONE_TEST\n"


@pytest.mark.parametrize("counts, more, words", [
    ((0, 0), "", "a filter of this job leaves it out"),
    ((1, 0), "", "only on the remote"),
    ((2, 1), "2026/12/31 09:25:55 ERROR : -          Access test failed: Path1 file not found in Path2 - sub/RCLONE_TEST\n",
     "sub/RCLONE_TEST")])
def test_rclones_own_check_is_told_in_plain_words(counts, more, words):
    said = sync.explain(FAILED_CHECK.format(*counts) + more + "ERROR : Bisync critical error: check file check failed\n")
    assert words in said and kind_of(said) == "marker_unseen"


def test_the_look_before_a_resync_is_without_the_check():
    """With it rclone names no file where the check file is missing."""
    assert "check_access" in resync_plan._NOT_HERE
