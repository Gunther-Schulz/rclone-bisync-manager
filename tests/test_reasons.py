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
