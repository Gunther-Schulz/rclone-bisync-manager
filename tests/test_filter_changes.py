"""A change to ANY filter input must force a resync first.

If it doesn't, the newly-excluded files vanish from rclone's listings, bisync reads them as
deletions, and deletes them for real on the other side.
"""

import pytest

from rclone_bisync_manager.utils import compute_filter_fingerprint


class FakeJob:
    def __init__(self, rclone_options=None, bisync_options=None, resync_options=None):
        self.rclone_options = rclone_options or {}
        self.bisync_options = bisync_options or {}
        self.resync_options = resync_options or {}


class FakeConfig:
    def __init__(self, exclusion_rules_file=None, rclone_options=None,
                 bisync_options=None, resync_options=None):
        self.exclusion_rules_file = exclusion_rules_file
        self.rclone_options = rclone_options or {}
        self.bisync_options = bisync_options or {}
        self.resync_options = resync_options or {}


def test_changing_the_exclude_option_changes_the_fingerprint():
    """The gap that neither rclone nor the old MD5 file check covered: rclone does not track
    --exclude changes, and the old check only hashed the filters file."""
    before = compute_filter_fingerprint(FakeJob(), FakeConfig(rclone_options={"exclude": ["*.tmp"]}))
    after = compute_filter_fingerprint(
        FakeJob(), FakeConfig(rclone_options={"exclude": ["*.tmp", "*.iso"]}))
    assert before != after


def test_changing_the_filters_file_changes_the_fingerprint(tmp_path):
    rules = tmp_path / "filter.txt"
    rules.write_text("- *.tmp\n")
    before = compute_filter_fingerprint(FakeJob(), FakeConfig(exclusion_rules_file=str(rules)))
    rules.write_text("- *.tmp\n- *.iso\n")
    after = compute_filter_fingerprint(FakeJob(), FakeConfig(exclusion_rules_file=str(rules)))
    assert before != after


def test_a_job_level_filter_change_changes_the_fingerprint():
    before = compute_filter_fingerprint(FakeJob(), FakeConfig())
    after = compute_filter_fingerprint(FakeJob(rclone_options={"exclude": ["*.iso"]}), FakeConfig())
    assert before != after


def test_min_size_counts_as_a_filter():
    """--min-size also decides which files are listed, so changing it can look like deletions."""
    before = compute_filter_fingerprint(FakeJob(), FakeConfig())
    after = compute_filter_fingerprint(FakeJob(), FakeConfig(rclone_options={"min_size": "1M"}))
    assert before != after


def test_non_filter_options_do_not_force_a_resync():
    """A resync of a large remote is expensive: only filter changes may trigger one."""
    before = compute_filter_fingerprint(FakeJob(), FakeConfig(rclone_options={"log_level": "INFO"}))
    after = compute_filter_fingerprint(
        FakeJob(), FakeConfig(rclone_options={"log_level": "DEBUG", "retries": 5}))
    assert before == after


def test_fingerprint_is_stable_for_unchanged_config(tmp_path):
    """Must not drift between runs, or every job would resync forever."""
    rules = tmp_path / "filter.txt"
    rules.write_text("- *.tmp\n")
    cfg = FakeConfig(exclusion_rules_file=str(rules), rclone_options={"exclude": ["*.log"]})
    assert compute_filter_fingerprint(FakeJob(), cfg) == compute_filter_fingerprint(FakeJob(), cfg)


def test_the_fingerprint_is_the_one_earlier_versions_wrote():
    """Else every job resyncs at the update. Value computed with 0.4.0b6."""
    options = {"min_size": "1M", "exclude_from": "/x", "exclude": ["*.tmp"], "filters_file": "/f"}
    assert compute_filter_fingerprint(FakeJob(), FakeConfig(rclone_options=options), files=False) == "3b28638f19873351cb1d2e8094ee09f8"


def test_a_missing_rules_file_stops_the_job_and_is_no_filter_change(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from rclone_bisync_manager import sync, utils

    monkeypatch.setattr(sync, "run_rclone_command", lambda *a: pytest.fail("rclone was started"))
    monkeypatch.setattr(utils, "_mark_changed_filters", lambda *a: pytest.fail("fingerprints were touched"))
    gone = str(tmp_path / "gone")
    monkeypatch.setattr(utils, "get_config", lambda: SimpleNamespace(_config=FakeConfig(exclusion_rules_file=gone)))
    utils.handle_filter_changes()
    context = SimpleNamespace(local_base_path=str(tmp_path), exclusion_rules_file=gone,
                              job=SimpleNamespace(local="l", remote="x", rclone_remote="r", active=True))
    with pytest.raises(sync.SyncError, match="is not there"):
        sync._perform("job", context)


def test_rules_file_problem(tmp_path):
    from rclone_bisync_manager.utils import rules_file_problem
    (tmp_path / "f").write_text("")
    assert rules_file_problem(None) is None and rules_file_problem(str(tmp_path / "f")) is None
    assert rules_file_problem(str(tmp_path)) and rules_file_problem(str(tmp_path / "x"))


def test_a_filter_of_the_bisync_is_seen_beside_another_value_for_the_resync():
    def of(bisync, resync):
        return compute_filter_fingerprint(FakeJob(), FakeConfig(
            bisync_options={"max_size": bisync}, resync_options={"max_size": resync}))
    assert of("5M", "5M") != of("1M", "5M")
    assert of("5M", "5M") == compute_filter_fingerprint(FakeJob(), FakeConfig(rclone_options={"max_size": "5M"}))


def test_what_stands_in_the_file_of_exclude_from_counts_too(tmp_path, monkeypatch):
    from rclone_bisync_manager import utils
    from rclone_bisync_manager.sync_state_store import SyncStateStore
    rules, store = tmp_path / "ex", SyncStateStore(str(tmp_path))
    rules.write_text("*.bak\n")
    job, schema = FakeJob(rclone_options={"exclude_from": str(rules)}), FakeConfig()
    schema.sync_jobs = {"a": job}
    cfg, state = type("C", (), {"_config": schema})(), store.sync_state

    def look():
        changed = []
        utils._mark_changed_filters(cfg, store, changed, "a")
        return changed
    state.filter_fingerprints["a"] = compute_filter_fingerprint(job, schema, files=False)      # of an earlier version
    assert look() == [] and look() == []
    rules.write_text("*.bak\n*.tmp\n")
    assert look() == ["a"] and state.resync_reasons["a"] == "filters" and look() == []
    rules.unlink()
    assert look() == []         # away is no change
