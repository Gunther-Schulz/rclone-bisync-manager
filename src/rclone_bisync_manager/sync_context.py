"""Sync run context: job + global options + log state. Callers build from config and pass into perform_sync_operations."""

import os
from dataclasses import dataclass
from typing import Any, Dict, Optional

from rclone_bisync_manager.config import SyncJobConfig, options_for
from rclone_bisync_manager.env_helpers import switched_on
from rclone_bisync_manager.sync_state_store import SyncStateStore, get_sync_state_store


def rclone_log_path(daemon_log_file_path: str) -> str:
    """rclone gets its own log file, next to the daemon's.

    They used to share one file: rclone held it open while the daemon's RotatingFileHandler
    renamed it away underneath, so rclone kept writing into the rotated-out file, and the byte
    offset used to scan for hash warnings pointed into a file that no longer existed.
    """
    return os.path.join(os.path.dirname(daemon_log_file_path) or ".", "rclone.log")


def dry_run_in_options(c, job) -> bool:
    """`dry_run` written among the rclone options, where it does not belong but is easily put. The whole
    job is dry then, whichever of the option groups holds it: a rehearsal must never sync for real.
    RCLONE_DRY_RUN counts too: rclone obeys it, and the run was then called a good sync."""
    if switched_on(os.environ.get("RCLONE_DRY_RUN", "")):
        return True
    for merged in (options_for('bisync', c, job), options_for('resync', c, job)):
        if 'dry_run' in merged and str(merged['dry_run']).strip().lower() not in ('false', '0', 'no', 'off'):
            return True
    return False


@dataclass
class LogState:
    """Mutable log state updated during sync (last_log_position, hash_warnings)."""
    last_log_position: int
    hash_warnings: Dict[str, Any]


@dataclass
class SyncContext:
    """Everything sync needs for one run: one job + global options + log state."""
    job_key: str
    job: SyncJobConfig
    local_base_path: Any  # DirectoryPath from config
    dry_run: bool
    force_bisync: bool
    force_resync: bool
    bisync_options: Dict[str, Any]
    resync_options: Dict[str, Any]
    rclone_options: Dict[str, Any]
    exclusion_rules_file: Any
    redirect_rclone_log_output: bool
    log_file_path: str
    rclone_log_file_path: str
    max_cpu_usage_percent: int
    log_state: LogState
    state_store: Optional[SyncStateStore] = None
    # Deletions the user has seen and approved (preview.Missing), and the max_delete that lets just them pass.
    approved: Any = None
    # Writes down what the run did, for the window (runs.Recorder).
    recorder: Any = None
    # For a resync the user was asked about: the sides that were empty then ("local", "remote"). None: not asked.
    may_be_empty: Optional[set] = None
    approved_percent: Optional[int] = None
    # Which version a resync lets win (rclone's --resync-mode), where the user chose. None: as configured.
    resync_mode: Optional[str] = None


def build_sync_context(
    key: str,
    config_obj,
    state_store: Optional[SyncStateStore] = None,
    dry_run_override: Optional[bool] = None,
    force_bisync_override: Optional[bool] = None,
    force_resync_override: Optional[bool] = None,
) -> SyncContext:
    """Build SyncContext from config object. Caller should set config_obj._last_log_position = context.log_state.last_log_position after run.
    dry_run_override / force_bisync_override / force_resync_override: if not None, use for context instead of loaded config (avoids mutating _config).
    """
    c = getattr(config_obj, "_config", None)
    if not c or key not in c.sync_jobs:
        raise ValueError(f"Config not loaded or job '{key}' not in sync_jobs.")
    job = c.sync_jobs[key]
    _store = state_store if state_store is not None else get_sync_state_store()
    # A job's own dry_run must be honored: it was defined, documented and offered in the
    # config, but never read, so `dry_run: true` on a job ran a real bisync.
    dry_run = dry_run_override if dry_run_override is not None else (
        c.dry_run or job.dry_run or dry_run_in_options(c, job))
    force_bisync = force_bisync_override if force_bisync_override is not None else job.force_operation
    force_resync = force_resync_override if force_resync_override is not None else job.force_resync
    return SyncContext(
        job_key=key,
        job=job,
        local_base_path=c.local_base_path,
        dry_run=dry_run,
        force_bisync=force_bisync,
        force_resync=force_resync,
        bisync_options=c.bisync_options,
        resync_options=c.resync_options,
        rclone_options=c.rclone_options,
        exclusion_rules_file=getattr(c, "exclusion_rules_file", None),
        redirect_rclone_log_output=getattr(c, "redirect_rclone_log_output", False),
        log_file_path=c.log_file_path,
        rclone_log_file_path=rclone_log_path(c.log_file_path),
        max_cpu_usage_percent=getattr(c, "max_cpu_usage_percent", 100),
        log_state=LogState(
            last_log_position=getattr(config_obj, "_last_log_position", 0),
            hash_warnings=getattr(config_obj, "hash_warnings", {}),
        ),
        state_store=_store,
    )
