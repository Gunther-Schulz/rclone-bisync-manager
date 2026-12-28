"""Tests for config schema validation (ConfigSchema, SyncJobConfig, disallowed keys)."""

import tempfile
from pathlib import Path

import pytest

from rclone_bisync_manager.config import ConfigSchema, SyncJobConfig
from pydantic import ValidationError


def _minimal_sync_jobs(local_base_path: str) -> dict:
    return {
        "job1": {
            "local": "subdir",
            "rclone_remote": "remote",
            "remote": "path/on/remote",
            "schedule": "0 * * * *",
        }
    }


def test_config_schema_valid_minimal(tmp_path: Path):
    """Valid minimal config loads."""
    data = {
        "local_base_path": str(tmp_path),
        "sync_jobs": _minimal_sync_jobs(str(tmp_path)),
    }
    schema = ConfigSchema(**data)
    assert schema.local_base_path == tmp_path
    assert "job1" in schema.sync_jobs
    assert schema.sync_jobs["job1"].schedule == "0 * * * *"


def test_config_schema_sync_job_without_schedule_valid(tmp_path: Path):
    """Sync job without schedule is valid (manual-only job)."""
    data = {
        "local_base_path": str(tmp_path),
        "sync_jobs": {
            "job1": {
                "local": "subdir",
                "rclone_remote": "remote",
                "remote": "path/on/remote",
            }
        },
    }
    schema = ConfigSchema(**data)
    assert schema.sync_jobs["job1"].schedule is None


def test_a_wrong_schedule_says_how_to_write_it():
    from rclone_bisync_manager.config import SyncJobConfig
    with pytest.raises(ValidationError, match="30 7 . . ..* is every day at 7:30"):
        SyncJobConfig(local="a", rclone_remote="b", remote="c", schedule="7:30")


def test_config_schema_invalid_cron_rejected():
    """Invalid cron string raises ValidationError."""
    with tempfile.TemporaryDirectory() as d:
        data = {
            "local_base_path": d,
            "sync_jobs": {
                "job1": {
                    "local": "sub",
                    "rclone_remote": "r",
                    "remote": "p",
                    "schedule": "not-a-cron",
                }
            },
        }
        with pytest.raises(ValidationError):
            ConfigSchema(**data)


def test_sync_job_options_disallowed_keys_rejected():
    """rclone_options with disallowed key raises ValidationError."""
    with tempfile.TemporaryDirectory() as d:
        data = {
            "local_base_path": d,
            "sync_jobs": {
                "job1": {
                    "local": "sub",
                    "rclone_remote": "r",
                    "remote": "p",
                    "schedule": "0 0 * * *",
                    "rclone_options": {"resync": True},
                }
            },
        }
        with pytest.raises(ValidationError) as exc_info:
            ConfigSchema(**data)
        assert "not allowed" in str(exc_info.value).lower() or "resync" in str(exc_info.value)


def test_sync_job_options_log_file_disallowed():
    """rclone_options with 'log-file' raises ValidationError."""
    with tempfile.TemporaryDirectory() as d:
        data = {
            "local_base_path": d,
            "sync_jobs": {
                "job1": {
                    "local": "sub",
                    "rclone_remote": "r",
                    "remote": "p",
                    "schedule": "0 0 * * *",
                    "rclone_options": {"log-file": "/tmp/x"},
                }
            },
        }
        with pytest.raises(ValidationError):
            ConfigSchema(**data)


def test_filters_that_can_hide_one_side_are_named():
    from rclone_bisync_manager.config import crossing_filters
    assert crossing_filters({"max_size": "1M"}, {"exclude": ["*.tmp"]}, None, {"min_age": "1d"}) == ["max_size", "min_age"]
    assert crossing_filters({"max_delete": 5, "max_depth": 2, "max_lock": "2m"}) == []


GROUPS = ("rclone_options", "bisync_options", "resync_options")


def _schema(where, options):
    job = {"local": "sub", "rclone_remote": "r", "remote": "p"}
    data = {"local_base_path": tempfile.gettempdir(), "sync_jobs": {"j": job}}
    (job if where == "job" else data).update({group: dict(options) for group in GROUPS})
    config = ConfigSchema(**data)
    return config.sync_jobs["j"] if where == "job" else config


@pytest.mark.parametrize("where", ["job", "general"])
def test_the_config_knows_one_spelling_of_an_option(where):
    one, other = (_schema(where, {name: "1M"}) for name in ("max-size", "max_size"))
    for group in GROUPS:
        assert getattr(one, group) == getattr(other, group) == {"max_size": "1M"}


@pytest.mark.parametrize("where", ["job", "general"])
def test_one_option_in_two_spellings_is_refused(where):
    with pytest.raises(ValidationError, match="'filters-file' and 'filters_file' are the same option"):
        _schema(where, {"filters-file": "/a", "filters_file": "/b"})


def test_a_jobs_option_wins_over_the_general_one_in_the_other_spelling():
    from rclone_bisync_manager.config import options_for
    general, job = _schema("general", {"max-delete": 50}), _schema("job", {"max_delete": 5})
    assert options_for("bisync", general, job) == options_for("resync", general, job) == {"max_delete": 5}


def test_force_options_in_the_config_are_said_to_do_nothing(monkeypatch):
    from rclone_bisync_manager import config
    said = []
    monkeypatch.setattr(config, "log_message", lambda text, *a: said.append(text))
    config.Config._warn_about_dead_options(config.Config(), {"sync_jobs": {"a": {"force_resync": True, "force_operation": False}, "b": None}})
    config.Config._warn_about_dead_options(config.Config(), None)
    assert len(said) == 1 and "force_resync" in said[0] and "does nothing" in said[0]
