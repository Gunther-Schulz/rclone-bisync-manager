"""Sync state and sync_errors persistence. Separate from Config (loaded YAML, paths)."""

import json
import os
import threading
from datetime import datetime

from rclone_bisync_manager.logging_utils import log_error, log_message


# Held wherever a job's owed resync and its filter fingerprint are read or written together: a reload
# does so on the status server's thread while the sync worker records its result.
STATE_LOCK = threading.RLock()


class SyncState:
    def __init__(self):
        self.sync_status = {}
        self.resync_status = {}
        self.last_sync_times = {}
        self.next_run_times = {}
        # job_key -> end of the last run that worked. last_sync_times is the last attempt.
        self.last_good_times = {}
        # job_key -> start (ISO) of that run. rclone's record of the job is not older. Not recorded before 0.4.0b8.
        self.good_starts = {}
        # job_key -> hash of everything that affects which files are filtered out. When this
        # changes, previously-synced files drop out of rclone's listings and bisync would read
        # them as deletions -- so the job must resync before it syncs again.
        self.filter_fingerprints = {}
        # job_key -> did the job have files after its last successful run? Tells a drive that is not
        # mounted from a job that was always empty. Not recorded by older versions.
        self.had_files = {}
        # job_key -> why a resync is owed (sync.py, resync_reason): for the window only.
        self.resync_reasons = {}
        # job_key -> [the --resync-mode the user chose for a resync that has not come through yet, remote, local folder].
        self.resync_choices = {}
        # job_key -> [how many tries in a row could not reach the other side, when it is tried again (ISO) or None].
        self.retries = {}
        # job_key -> start (ISO) of a run that has not come to its end. Still there at the next start: it was cut off.
        self.unfinished = {}
        # job_key -> [remote, local folder] of the last run that worked. Not recorded by older versions.
        self.folders = {}
        # job_key -> the filters' fingerprint of the last good run, while a resync is owed only because they were changed since.
        self.filters_before = {}
        # Jobs whose run was still waiting when the daemon was stopped.
        self.waiting = []

    def chosen(self, job_key, remote_path, local_path):
        """That mode, if it was chosen for these two folders."""
        mode, *pair = self.resync_choices.get(job_key) or [None]
        # Without folders: written by an older version. It counts for those the job has at the update.
        return mode if pair in ([], [remote_path, local_path]) else None

    def update_job_state(self, job_key, sync_status=None, resync_status=None, last_sync=None, next_run=None):
        if sync_status is not None:
            self.sync_status[job_key] = sync_status
        if resync_status is not None:
            self.resync_status[job_key] = resync_status
        if last_sync is not None:
            self.last_sync_times[job_key] = last_sync
            if sync_status == "COMPLETED":
                self.last_good_times[job_key] = last_sync
        if next_run is not None:
            self.next_run_times[job_key] = next_run

    def get_job_state(self, job_key):
        return {
            "sync_status": self.sync_status.get(job_key, "NONE"),
            "resync_status": self.resync_status.get(job_key, "NONE"),
            "last_sync": self.last_sync_times.get(job_key),
            # Written since 0.4.0; before the first good run after the update a good last run still says it.
            "last_good": self.last_good_times.get(job_key) or (
                self.last_sync_times.get(job_key) if self.sync_status.get(job_key) == "COMPLETED" else None),
            "next_run": self.next_run_times.get(job_key),
            "resync_reason": self.resync_reasons.get(job_key)
        }


class SyncStateStore:
    """Holds sync_state and sync_errors; loads/saves to cache_dir."""

    def __init__(self, cache_dir):
        self.cache_dir = cache_dir
        self.sync_state = SyncState()
        self.remotes = {}       # local folder: the remote it is synced with now
        self.sync_errors = {}
        self._sync_errors_file = os.path.join(cache_dir, 'sync_errors.json')

    def load(self):
        os.makedirs(self.cache_dir, exist_ok=True)
        state_file = os.path.join(self.cache_dir, 'sync_state.json')
        if os.path.exists(state_file) and os.path.getsize(state_file) > 0:
            try:
                with open(state_file, 'r', encoding='utf-8', errors='replace') as f:
                    state = json.load(f)
                    if not isinstance(state, dict):
                        raise ValueError("no table")
                    self.sync_state.sync_status = state.get("sync_status", {})
                    self.sync_state.resync_status = state.get("resync_status", {})
                    def parse_dt(mapping):
                        out = {}
                        for k, v in (mapping or {}).items():
                            try:
                                out[k] = datetime.fromisoformat(v) if isinstance(v, str) else v
                            except (ValueError, TypeError):
                                pass
                        return out
                    self.sync_state.last_sync_times = parse_dt(state.get("last_sync_times"))
                    self.sync_state.next_run_times = parse_dt(state.get("next_run_times"))
                    self.sync_state.last_good_times = parse_dt(state.get("last_good_times"))
                    for key, end in self.sync_state.last_sync_times.items():     # of a version that did not keep it apart
                        if self.sync_state.sync_status.get(key) == "COMPLETED":
                            self.sync_state.last_good_times.setdefault(key, end)
                    self.sync_state.filter_fingerprints = state.get("filter_fingerprints", {})
                    self.sync_state.had_files = state.get("had_files", {})
                    self.sync_state.resync_reasons = state.get("resync_reasons", {})
                    self.sync_state.retries = state.get("retries", {})
                    self.sync_state.unfinished = state.get("unfinished") or {}
                    self.sync_state.folders = state.get("folders") or {}
                    self.sync_state.filters_before = state.get("filters_before") or {}
                    self.sync_state.good_starts = state.get("good_starts") or {}
                    self.sync_state.waiting = list(state.get("waiting") or [])
                    self.sync_state.resync_choices = state["resync_choices"] if "resync_choices" in state else {
                        k: [mode] for k, mode in state.get("resync_modes", {}).items()}
            except (ValueError, AttributeError):
                log_error("Error decoding sync_state.json. Initializing with empty state.")
                self._initialize_empty_sync_state()
        else:
            log_message("sync_state.json is empty or doesn't exist. Initializing with empty state.")
            self._initialize_empty_sync_state()
        self._load_sync_errors()

    def _serialize_datetime_dict(self, d):
        """Serialize dict of datetime values; skip non-datetime or None to avoid AttributeError."""
        out = {}
        for k, v in (d or {}).items():
            if v is not None and hasattr(v, 'isoformat'):
                out[k] = v.isoformat()
        return out

    def save(self):
        """Save sync state atomically (write to temp file then rename)."""
        with STATE_LOCK:    # both threads save, through the same temp file
            self._save()

    def _save(self):
        os.makedirs(self.cache_dir, exist_ok=True)
        state_file = os.path.join(self.cache_dir, 'sync_state.json')
        tmp_file = state_file + '.tmp'
        try:
            with open(tmp_file, 'w', encoding='utf-8') as f:
                json.dump({
                    "sync_status": self.sync_state.sync_status,
                    "resync_status": self.sync_state.resync_status,
                    "last_sync_times": self._serialize_datetime_dict(self.sync_state.last_sync_times),
                    "next_run_times": self._serialize_datetime_dict(self.sync_state.next_run_times),
                    "last_good_times": self._serialize_datetime_dict(self.sync_state.last_good_times),
                    "filter_fingerprints": self.sync_state.filter_fingerprints,
                    "had_files": self.sync_state.had_files,
                    "resync_reasons": self.sync_state.resync_reasons,
                    "resync_choices": self.sync_state.resync_choices,
                    "retries": self.sync_state.retries,
                    "unfinished": self.sync_state.unfinished,
                    "folders": self.sync_state.folders,
                    "filters_before": self.sync_state.filters_before,
                    "good_starts": self.sync_state.good_starts,
                    "waiting": self.sync_state.waiting,
                    "resync_modes": {k: c[0] for k, c in self.sync_state.resync_choices.items()},     # for a way back,
                }, f)
            os.replace(tmp_file, state_file)
        except OSError:
            if os.path.exists(tmp_file):
                try:
                    os.unlink(tmp_file)
                except OSError:
                    pass
            raise
        self._save_sync_errors()

    def _initialize_empty_sync_state(self):
        self.sync_state.sync_status = {}
        self.sync_state.resync_status = {}
        self.sync_state.last_sync_times = {}
        self.sync_state.next_run_times = {}
        self.sync_state.last_good_times = {}
        self.sync_state.filter_fingerprints = {}
        self.sync_state.had_files = {}
        self.sync_state.resync_reasons = {}
        self.sync_state.retries = {}
        self.sync_state.unfinished = {}
        self.sync_state.folders = {}
        self.sync_state.filters_before = {}
        self.sync_state.good_starts = {}
        self.sync_state.waiting = []
        self.sync_state.resync_choices = {}

    def _save_sync_errors(self):
        """Save sync_errors atomically (write to temp file then rename)."""
        tmp_file = self._sync_errors_file + '.tmp'
        try:
            with open(tmp_file, 'w', encoding='utf-8') as f:
                json.dump(self.sync_errors, f, default=str)
            os.replace(tmp_file, self._sync_errors_file)
        except OSError:
            if os.path.exists(tmp_file):
                try:
                    os.unlink(tmp_file)
                except OSError:
                    pass
            raise

    def _load_sync_errors(self):
        if os.path.exists(self._sync_errors_file):
            try:
                with open(self._sync_errors_file, 'r', encoding='utf-8', errors='replace') as f:
                    self.sync_errors = json.load(f)
                if not isinstance(self.sync_errors, dict):
                    raise ValueError("no table")
            except ValueError:
                log_error("Error decoding sync_errors.json. Starting with empty sync_errors.")
                self.sync_errors = {}
        else:
            self.sync_errors = {}

    def update_sync_error(self, local_path, sync_type, error_code, message, commands=None):
        self.sync_errors[local_path] = {
            "sync_type": sync_type,
            "error_code": error_code,
            "message": message,
            "remote": self.remotes.get(local_path),
            "timestamp": datetime.now().isoformat(),
            **({"commands": commands} if commands else {}),     # for the window to show and copy
        }
        self._save_sync_errors()

    def error_of(self, local_path, remote_path):
        """What went wrong at the last run with these two folders; one with another remote says nothing about this one."""
        error = self.sync_errors.get(local_path)
        return None if isinstance(error, dict) and error.get("remote") not in (None, remote_path) else error

    def remove_sync_error(self, local_path):
        if local_path in self.sync_errors:
            del self.sync_errors[local_path]
            self._save_sync_errors()


# Mutable ref so get_sync_state_store can assign without global keyword
_store_ref = [None]


def get_sync_state_store():
    """Return the singleton SyncStateStore, creating and loading it on first use."""
    if _store_ref[0] is None:
        from rclone_bisync_manager.config import get_config
        _store_ref[0] = SyncStateStore(get_config().cache_dir)
        _store_ref[0].load()
    return _store_ref[0]
