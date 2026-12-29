"""Single source of truth for status JSON keys (server builds with these; tray/CLI consume with these)."""

import enum
from typing import Any, Optional, TypedDict

# Top-level keys (success response)
VERSION = "version"
CODE = "code"              # env_helpers.RUNNING_CODE of the daemon
PID = "pid"
RUNNING = "running"
SHUTTING_DOWN = "shutting_down"
IN_LIMBO = "in_limbo"
CONFIG_INVALID = "config_invalid"
CONFIG_ERROR_MESSAGE = "config_error_message"
CURRENTLY_SYNCING = "currently_syncing"
QUEUED_PATHS = "queued_paths"
PROGRESS = "progress"      # of the run that is going on: {kind, copied, queued, listed, still: seconds without a movement, since: when that was, silent: rclone reports nothing,
#                            answers: whether the other side did when it was asked, None if it was not}
PAUSED = "paused"          # {since, until (None: until somebody resumes)}, or None
CONFIG_WARNINGS = "config_warnings"    # what is valid in the file, but perhaps not meant so
CONFIG_REFUSED = "config_refused"      # {error, changes}: the file has an error, the settings from before still run
CONFIG_CHANGED_ON_DISK = "config_changed_on_disk"
CONFIG_FILE_LOCATION = "config_file_location"
LOG_FILE_LOCATION = "log_file_location"
SYNC_ERRORS = "sync_errors"
CURRENT_CONFIG = "current_config"
SYNC_JOBS = "sync_jobs"
SYNC_STARTED = "sync_started"
RCLONE_LOG_LOCATION = "rclone_log_location"

# Per-job keys (inside sync_jobs[job_key])
LAST_SYNC = "last_sync"
NEXT_RUN = "next_run"
SYNC_STATUS = "sync_status"
RESYNC_STATUS = "resync_status"
HASH_WARNINGS = "hash_warnings"
LAST_GOOD = "last_good"        # end of the last run that worked; last_sync is the last attempt
LOCAL = "local"
REMOTE = "remote"
RETRY_AT = "retry_at"          # the other side was not to be reached: tried again then
JOB_ERROR = "error"            # {kind, side, message, timestamp, back} of the last failure, or None
RESYNC_REASON = "resync_reason"    # why a resync is owed (tray_text.WHY), None: none is owed, or the first sync
KEPT_TWICE = "kept_twice"      # files that lie there in two versions, since both sides had changed them (runs.kept_twice)
DELETED = "deleted"            # what the runs of the last day deleted: {at, local, remote: numbers, names}, or None (runs.deleted_lately)
BROUGHT_BACK = "brought_back"  # what a resync of the last day brought back: {at, back}, or None (runs.brought_back)
DRY_RUN = "dry_run"        # nothing is really synced
MOVED = "moved"                # the config names other folders than those of the last good run
CUT_OFF = "cut_off"            # start of the last run, if that was cut off before its end
MISSED = "missed"              # the planned run that was missed while the daemon was not running
NO_TIMES = "no_times"          # its cloud keeps no file times, and the config does not make up for it (runs.no_times)
BACKUPS = "backups"            # folder of the versions that resyncs replaced, once there is one

# Error response keys
STATUS = "status"
MESSAGE = "message"
ERROR = "error"


class StatusResponse(TypedDict, total=False):
    """Shared type for the status dict (success and error responses). Top-level keys only; sync_jobs values are variable."""
    version: str
    code: int
    pid: int
    running: bool
    shutting_down: bool
    in_limbo: bool
    config_invalid: bool
    config_error_message: str | None
    currently_syncing: str | None
    queued_paths: list
    paused: Optional[dict]
    progress: Optional[dict]
    config_refused: Optional[dict]
    config_warnings: list
    config_changed_on_disk: bool
    config_file_location: str
    log_file_location: str | None
    sync_errors: dict
    current_config: dict
    sync_jobs: dict[str, Any]
    sync_started: str | None
    rclone_log_location: str | None
    status: str
    message: str
    error: str | None


class DaemonState(enum.Enum):
    """Display state derived from status dict; shared by tray and any CLI/UI consumer."""
    INITIAL = "initial"
    STARTING = "starting"
    RUNNING = "running"
    SYNCING = "syncing"
    SHUTTING_DOWN = "shutting_down"
    SYNC_ISSUES = "sync_issues"
    PAUSED = "paused"
    WAITING = "waiting"         # a job is not synced now and goes on by itself, or has a file in two versions
    CONFIG_INVALID = "config_invalid"
    CONFIG_CHANGED = "config_changed"
    LIMBO = "limbo"
    OFFLINE = "offline"
    FAILED = "failed"


def is_back(job):
    """A folder that was away is there again, and the next planned run goes on."""
    return bool((job.get(JOB_ERROR) or {}).get("back") and job.get(NEXT_RUN) and not job.get(RESYNC_REASON))


def goes_on_soon(job):
    """The job goes on by itself soon: an earlier rclone of it still works or has just ended, or it is tried again."""
    return bool(job.get(RETRY_AT) or is_back(job) or job.get(CUT_OFF) and not job.get(JOB_ERROR)) or (((job.get(JOB_ERROR) or {}).get("lock") or {}).get("state") or "unknown") != "unknown"


def _has_sync_issues(status: StatusResponse | None) -> bool:
    if not isinstance(status, dict):
        return False
    sync_jobs = status.get(SYNC_JOBS)
    if not isinstance(sync_jobs, dict):
        sync_jobs = {}
    return (
        any(
            not goes_on_soon(job) and job.get(SYNC_STATUS, "NONE") not in ["COMPLETED", "NONE", "IN_PROGRESS"]
            or not goes_on_soon(job) and job.get(RESYNC_STATUS, "NONE") not in ["COMPLETED", "NONE", "IN_PROGRESS"]
            or job.get(HASH_WARNINGS, False)
            or job.get(RESYNC_REASON) and not job.get(CUT_OFF) and not goes_on_soon(job)
            for job in sync_jobs.values()
        )
        or bool(status.get(SYNC_ERRORS))
    )


def status_to_display_state(status: StatusResponse | None, daemon_start_error: str | None = None) -> DaemonState:
    """Map status dict (or None) to DaemonState. Pure function; caller sets daemon_start_error when FAILED."""
    if daemon_start_error:
        return DaemonState.FAILED
    if status is None:
        return DaemonState.OFFLINE
    if not isinstance(status, dict):
        return DaemonState.FAILED
    if status.get(STATUS) == "error":
        return DaemonState.FAILED
    if status.get(ERROR):
        return DaemonState.FAILED
    if status.get(SHUTTING_DOWN):
        return DaemonState.SHUTTING_DOWN
    # "Sync in progress" overrides attention states so user sees blue during retries/scheduled syncs
    if status.get(CURRENTLY_SYNCING):
        return DaemonState.SYNCING
    if status.get(IN_LIMBO):
        return DaemonState.LIMBO
    if status.get(CONFIG_INVALID):
        return DaemonState.CONFIG_INVALID
    if _has_sync_issues(status):
        return DaemonState.SYNC_ISSUES
    if status.get(PAUSED):
        return DaemonState.PAUSED
    if status.get(CONFIG_CHANGED_ON_DISK) or status.get(CONFIG_REFUSED):
        return DaemonState.CONFIG_CHANGED
    if any(goes_on_soon(job) or job.get(KEPT_TWICE) or job.get(MOVED) or job.get(DRY_RUN) or job.get(RESYNC_STATUS, "NONE") in ("NONE", "IN_PROGRESS") for job in (status.get(SYNC_JOBS) or {}).values()):
        return DaemonState.WAITING
    if SYNC_JOBS in status and not status[SYNC_JOBS]:       # nothing to sync yet
        return DaemonState.WAITING
    if status.get(RUNNING, False):
        return DaemonState.RUNNING
    return DaemonState.OFFLINE
