"""The kinds are read from the manager's own words: every one of them, as sync.py writes it."""

from types import SimpleNamespace

import pytest

from rclone_bisync_manager import sync
from rclone_bisync_manager.reasons import kind_of, local_side_is_empty


@pytest.mark.parametrize("output, kind", [
    ("too many deletes (>50%, 7 of 8)", "deletions"), ("prior lock file found: x", "lock"),
    ("empty current Path1 listing", "empty"), ("Empty current Path2 listing", "empty")])
def test_kinds_of_what_rclone_said(output, kind):
    assert kind_of(sync.explain(output)) == kind


def test_the_side_that_is_empty(monkeypatch):
    monkeypatch.setattr(sync, "tell_once", lambda *a: None)
    assert local_side_is_empty(sync.explain("empty current Path2 listing"), "/b/x")
    assert not local_side_is_empty(sync.explain("empty current Path1 listing"), "/b/x")
    with pytest.raises(sync.SyncError) as e:
        sync.refuse_missing_side("x", "/b/x")
    assert kind_of(str(e.value)) == "empty" and local_side_is_empty(str(e.value), "/b/x")
    with pytest.raises(sync.SyncError) as e:
        sync.refuse_missing_side("x", "r:x")
    assert not local_side_is_empty(str(e.value), "/b/x")


def test_kinds_of_a_run_that_did_not_start(tmp_path, monkeypatch):
    job = SimpleNamespace(local="x", rclone_remote="r", remote="x")
    ctx = SimpleNamespace(job=job, local_base_path=str(tmp_path / "away"), exclusion_rules_file=str(tmp_path / "no"))
    monkeypatch.setattr(sync, "rclone_problem", lambda: None)
    for kind in ("base", "rules"):
        with pytest.raises(sync.SyncError) as e:
            sync._perform("x", ctx)
        assert kind_of(str(e.value)) == kind
        ctx.local_base_path = str(tmp_path)
    monkeypatch.setattr(sync, "twin_job", lambda *a: None)
    monkeypatch.setattr(sync, "rules_file_problem", lambda f: None)
    monkeypatch.setattr(sync, "resolve_access_check", lambda c: (True, "RCLONE_TEST"))
    monkeypatch.setattr(sync, "check_access_marker", lambda p, f: "no marker")
    with pytest.raises(sync.SyncError) as e:
        sync._perform("x", ctx)
    assert kind_of(str(e.value)) == "marker"
    assert kind_of("rclone v1.60 (/usr/bin/rclone) is too old: version 1.66 or newer") == "old_rclone"
    assert kind_of("anything") == "other"


@pytest.mark.parametrize("said, kind", [
    ('CRITICAL: Failed to create file system for "r:data": NewFs: couldn\'t connect SSH: dial tcp 127.0.0.1:2022: connect: connection refused', "network"),
    ('CRITICAL: Failed to create file system for "r:data": read metadata failed: 401 Unauthorized: 401 Unauthorized', "login"),
    ("ERROR : couldn't fetch token: invalid_grant: maybe token expired? - try refreshing", "login"),
    ("ERROR : big: Failed to copy: write /small/job/big.partial: no space left on device\nERROR : Bisync aborted.", "full"),
    ("NOTICE: Failed to bisync: all files were changed", "all_changed"),
    ("ERROR : Empty prior Path1 listing. Cannot sync to an empty directory: x", "record"),
    ("ERROR : Bisync critical error: 503 Service Unavailable\nERROR : Bisync aborted. Error is retryable without --resync", "server"),
    ("ERROR : what nobody knows\nERROR : Bisync aborted.", "other")])
def test_why_rclone_could_not_work(said, kind):
    text = sync.reason_of("\n".join("2026/12/28 14:24:55 " + line for line in said.split("\n")))
    assert kind_of(text) == kind
    assert "2026/" not in text and "bisync aborted" not in text.lower()


def test_a_file_name_is_no_reason():
    assert kind_of(sync.reason_of("INFO  : connection refused.txt: Copied (new)\nERROR : wrong option")) == "other"


def test_a_mistyped_address_and_a_wrong_password_say_what_to_correct():
    from rclone_bisync_manager.reasons import cause, plain
    said = plain(cause('CRITICAL: Failed to create file system for "homeservre:papers": couldn\'t connect SSH: dial tcp: lookup homeservre on 127.0.0.53:53: no such host'))
    assert kind_of(said) == "network" and '"homeservre"' in said and "rclone config" in said
    said = plain(cause("ERROR : dial tcp 10.0.0.1:22: connect: connection refused"))
    assert said == "The other side cannot be reached. Is the network away?"
    assert "rclone config" in plain(cause("CRITICAL: couldn't connect SSH: ssh: handshake failed: ssh: unable to authenticate"))


def test_other_content_under_the_same_size_and_date_is_said_with_the_way_out():
    said = sync.explain("2026/12/31 01:33:22 ERROR : -          Checksum not equal in listing. Path1: 5b, Path2: d5 - sub/same two\n"
                        "2026/12/31 01:33:22 ERROR : Bisync critical error: path1 and path2 are out of sync, run --resync to recover\n")
    assert kind_of(said) == "same_date" and "(sub/same two)" in said and "1 file differs" in said
