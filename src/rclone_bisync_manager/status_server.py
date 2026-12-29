import os
import re
import socket
from queue import Queue
import json
import threading
import time
from pathlib import Path

from rclone_bisync_manager.runtime_paths import get_status_socket_path

from croniter import croniter
from pydantic import BaseModel
from rclone_bisync_manager.preview import missing_drive
from rclone_bisync_manager.reasons import describe, no_remote
from rclone_bisync_manager.sync_context import dry_run_in_options, rclone_log_path
from rclone_bisync_manager.utils import rules_file_problem
from rclone_bisync_manager.sync_state_store import get_sync_state_store
from typing import Any
from datetime import datetime, date

from rclone_bisync_manager.logging_utils import log_error, log_message
from rclone_bisync_manager.env_helpers import RUNNING_CODE
from rclone_bisync_manager import locks, pause, relogin, runs
from rclone_bisync_manager import status_protocol as sp
from rclone_bisync_manager.status_protocol import StatusResponse

# How long shutdown waits for in-flight client requests before ending their connections.
HANDLER_DRAIN_SECONDS = 2.0


def start_status_server(handlers=None, state=None, config=None, max_connections=10):
    """Run the status socket server.
    handlers: optional dict of command -> callable (e.g. {'RELOAD': reload_config}).
    state: daemon runtime state (running, shutting_down, in_limbo, config_invalid, etc.).
    config: config object (_config, paths, etc.). Sync state/errors come from get_sync_state_store().
    max_connections: maximum concurrent connections (default: 10).
    """
    from rclone_bisync_manager.config import get_config
    default_config = get_config()
    socket_path = get_status_socket_path()
    if handlers is None:
        handlers = {}
    s = state if state is not None else default_config
    c = config if config is not None else s

    if os.path.exists(socket_path):
        try:
            os.unlink(socket_path)
        except OSError:
            pass

    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(socket_path)
    server.listen(max_connections)
    server.settimeout(1)  # Set timeout to check running flag and handle connections

    # Track active connections for connection limiting
    active_connections = set()
    connections_lock = threading.Lock()
    handler_threads = []

    while getattr(s, "running", True) or not getattr(s, "shutdown_complete", False):
        try:
            conn, addr = server.accept()
            with connections_lock:
                if len(active_connections) >= max_connections:
                    # Reject if at max connections
                    log_message(f"Status server: rejected connection (max {max_connections} connections)")
                    try:
                        conn.sendall(json.dumps({
                            sp.STATUS: "error",
                            sp.MESSAGE: f"Server busy, max {max_connections} connections"
                        }).encode())
                    except OSError:
                        pass
                    conn.close()
                    continue
                active_connections.add(conn)
                handler = threading.Thread(
                    target=handle_client,
                    args=(conn, handlers, s, c, connections_lock, active_connections),
                    daemon=True
                )
                handler.start()
                handler_threads.append(handler)
                handler_threads[:] = [t for t in handler_threads if t.is_alive()]
        except socket.timeout:
            # Timeout allows us to check running flag and cleanup
            continue

    # A handler owns its connection and closes it itself. Closing it from here while the handler
    # is between recv and sendall (the tray polls STATUS every few seconds, so one is often in
    # flight at shutdown) made the handler log a spurious "Bad file descriptor" ERROR. Give the
    # handlers a moment to finish, then only shut down -- not close -- what is still open, so a
    # lingering handler sees an orderly end of stream.
    deadline = time.monotonic() + HANDLER_DRAIN_SECONDS
    for t in handler_threads:
        t.join(max(0.0, deadline - time.monotonic()))
    with connections_lock:
        for conn in active_connections:
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    server.close()
    try:
        os.unlink(socket_path)
    except OSError:
        pass


def _not_reloaded(s):
    refused = getattr(s, "config_refused", None)
    if refused:
        return (f"The settings from before still run. Not in force: {'; '.join(refused['changes']) or 'what was changed in the file'}. "
                f"Error: {refused['error']}")
    return f"Nothing is synced until this is repaired: {getattr(s, 'config_error_message', None) or 'unknown'}"


def handle_client(conn, handlers=None, state=None, config=None, connections_lock=None, active_connections=None):
    """Handle a single client connection with connection management and timeout."""
    from rclone_bisync_manager.config import get_config
    default_config = get_config()
    if handlers is None:
        handlers = {}
    s = state if state is not None else default_config
    c = config if config is not None else s

    # Set connection timeout (30 seconds) to prevent hanging
    conn.settimeout(30)

    try:
        data = conn.recv(4096).decode('utf-8', errors='replace').strip()

        if data == "RELOAD":
            if "RELOAD" in handlers:
                success = handlers["RELOAD"]()
            else:
                success = False
            response = json.dumps({
                sp.STATUS: "success" if success else "error",
                sp.MESSAGE: "Configuration reloaded successfully" if success else _not_reloaded(s)
            })
        elif data == "STOP":
            s.running = False
            s.shutting_down = True
            response = json.dumps({
                sp.STATUS: "success",
                sp.MESSAGE: "Shutdown signal sent to daemon"
            })
        elif data == "STATUS":
            response = generate_status_report(s, c)
        elif data.partition(" ")[0] in ("PAUSE", "RESUME") and "PAUSE" in handlers:
            command, _, until = data.partition(" ")
            good, said = handlers[command](*([until] if until else []))
            response = json.dumps({sp.STATUS: "success" if good else "error", sp.MESSAGE: said})
        elif data.startswith("PREVIEW-RESYNC ") and "PREVIEW" in handlers:
            response = json.dumps({sp.STATUS: "success", **handlers["PREVIEW"](data[len("PREVIEW-RESYNC "):], True)})
        elif data.startswith("PREVIEW ") and "PREVIEW" in handlers:
            response = json.dumps({sp.STATUS: "success", **handlers["PREVIEW"](data[len("PREVIEW "):])})
        else:
            response = json.dumps({
                sp.STATUS: "error",
                sp.MESSAGE: "Invalid command"
            })

        conn.sendall(response.encode())
    except socket.timeout:
        log_message(f"Status server: client connection timeout")
        response = json.dumps({sp.STATUS: "error", sp.MESSAGE: "Request timeout"})
        try:
            conn.sendall(response.encode())
        except OSError:
            pass
    except OSError as e:
        if getattr(s, "shutting_down", False):
            # A request still open after the shutdown drain: its connection was ended on purpose.
            log_message(f"Status server: client request ended by shutdown ({e})")
        else:
            log_error(f"Error handling client request: {str(e)}")
    except Exception as e:
        log_error(f"Error handling client request: {str(e)}")
        try:
            conn.sendall(json.dumps({sp.STATUS: "error", sp.MESSAGE: str(e)}).encode())
        except OSError:
            pass
    finally:
        conn.close()
        # Remove from active connections if tracking
        if connections_lock and active_connections:
            with connections_lock:
                if conn in active_connections:
                    active_connections.remove(conn)


def _get_version():
    try:
        from importlib.metadata import version
        return version("rclone-bisync-manager")
    except Exception:
        return "unknown"


STARTED_AS = _get_version()     # once: after an update the files on the disk tell of the new one


def generate_status_report(state=None, config=None):
    """state: runtime (running, shutting_down, currently_syncing, queued_paths, in_limbo, config_invalid). config: _config, paths, hash_warnings. sync_errors from get_sync_state_store().
    IMPORTANT: This function returns a lightweight status response for efficient polling.
    Runtime fields only are included here; the full config is in the config file."""
    from rclone_bisync_manager.config import get_config
    default_config = get_config()
    s = state if state is not None else default_config
    c = config if config is not None else default_config
    try:
        store = get_sync_state_store()
        c_config = getattr(c, "_config", None)
        status: StatusResponse = {
            sp.VERSION: STARTED_AS,
            sp.CODE: RUNNING_CODE,
            sp.PID: os.getpid(),
            sp.RUNNING: getattr(s, "running", False),
            sp.SHUTTING_DOWN: getattr(s, "shutting_down", False),
            sp.IN_LIMBO: getattr(s, "in_limbo", True),
            sp.CONFIG_INVALID: getattr(s, "config_invalid", False),
            sp.CONFIG_ERROR_MESSAGE: getattr(s, "config_error_message", None),
            sp.CURRENTLY_SYNCING: getattr(s, "currently_syncing", None),
            sp.QUEUED_PATHS: _in_turn(s),
            sp.PAUSED: pause.as_text(getattr(s, "pause", None)),
            sp.CONFIG_REFUSED: getattr(s, "config_refused", None),
            sp.CONFIG_WARNINGS: list(getattr(c, "warnings", None) or []),
            sp.CONFIG_CHANGED_ON_DISK: getattr(c, "config_changed_on_disk", False),
            sp.CONFIG_FILE_LOCATION: str(getattr(c, "config_file", "") or ""),
            sp.LOG_FILE_LOCATION: str(c_config.log_file_path) if c_config else None,
            sp.RCLONE_LOG_LOCATION: rclone_log_path(str(c_config.log_file_path)) if c_config else None,
            sp.SYNC_ERRORS: dict(store.sync_errors)
        }
        recorder = runs.CURRENT
        status[sp.PROGRESS] = recorder.progress() if recorder is not None and status[sp.CURRENTLY_SYNCING] else None
        started = getattr(s, "current_sync_start_time", None)
        status[sp.SYNC_STARTED] = started.isoformat() if started else None

        # Only include job runtime state, not full job definitions (for performance)
        def _iso_or_none(v):
            return v.isoformat() if v is not None and hasattr(v, "isoformat") else None

        if c_config and not getattr(s, "in_limbo", True) and not getattr(s, "config_invalid", False):
            status[sp.SYNC_JOBS] = {}
            hash_warnings = getattr(c, "hash_warnings", {}) or {}
            errors = {}     # of the jobs in the config only: one taken out of it has nothing to repair
            for key, value in c_config.sync_jobs.items():
                if value.active:
                    local = os.path.join(str(c_config.local_base_path), value.local)
                    error = store.error_of(local, f"{value.rclone_remote}:{value.remote}")
                    at = (getattr(s, "retries", None) or {}).get(key, (0, None))[1]
                    retry = _iso_or_none(at) if at and error else None
                    told = _job_error(error, local, f"{value.rclone_remote}:{value.remote}")
                    cannot = LATER.get(("cannot", key, value.rclone_remote), lambda v=value: _cannot_run(c_config, v))
                    if not cannot and told and told["kind"] == "no_remote":        # it has been set up since
                        error = told = None
                    if cannot:
                        told, retry = {**describe({"message": cannot, "sync_type": "Sync"}, local), "live": True}, None
                        error = error or {"message": cannot}
                    if told and told["kind"] == "login":
                        told["account"] = LATER.get(("account", key), lambda v=value: _account(c_config, v))
                    if error and not sp.goes_on_soon({sp.JOB_ERROR: told, sp.RETRY_AT: retry, sp.RESYNC_REASON: owed_reason(store.sync_state.get_job_state(key)),
                                                          sp.NEXT_RUN: value.schedule}):
                        errors[local] = error
                    job_state = store.sync_state.get_job_state(key)
                    status[sp.SYNC_JOBS][key] = {
                        sp.LAST_SYNC: _iso_or_none(job_state["last_sync"]),
                        sp.LAST_GOOD: _iso_or_none(job_state["last_good"]),
                        # The state keeps the last planned time, also of a job whose schedule is gone.
                        sp.NEXT_RUN: _iso_or_none(job_state["next_run"]) if str(value.schedule or "").strip() else None,
                        sp.LOCAL: local,
                        sp.REMOTE: f"{value.rclone_remote}:{value.remote}",
                        sp.JOB_ERROR: told,
                        sp.RETRY_AT: retry,
                        sp.MOVED: store.sync_state.folders.get(key) not in (None, [f"{value.rclone_remote}:{value.remote}", local]),
                        sp.DRY_RUN: bool(getattr(c_config, "dry_run", False) or getattr(value, "dry_run", False) or dry_run_in_options(c_config, value)),
                        sp.CUT_OFF: store.sync_state.unfinished.get(key) if key != status.get(sp.CURRENTLY_SYNCING) else None,
                        sp.BACKUPS: LATER.get(("backups", key), lambda k=key, b=str(c_config.local_base_path): _backups(k, b)),
                        sp.SYNC_STATUS: standardize_status(job_state["sync_status"]),
                        sp.RESYNC_STATUS: standardize_status(job_state["resync_status"]),
                        sp.RESYNC_REASON: owed_reason(job_state),
                        sp.DELETED: LATER.get(("deleted", key), lambda k=key: runs.deleted_lately(k)),
                        sp.BROUGHT_BACK: LATER.get(("back", key), lambda k=key: runs.brought_back(k)),
                        sp.MISSED: _iso_or_none(_missed(_since_start(s, key, value.schedule), job_state, getattr(s, "started", None))),
                        sp.KEPT_TWICE: LATER.get(("twice", key), lambda k=key, p=local: runs.kept_twice(k, p)) or [],
                        sp.NO_TIMES: runs.no_times(key),
                        sp.HASH_WARNINGS: hash_warnings.get(key, False)
                    }
            status[sp.SYNC_ERRORS] = errors

        return json.dumps(status, default=json_serializer, ensure_ascii=False)
    except Exception as e:
        error_message = f"Error generating status report: {str(e)}"
        log_error(error_message)
        return json.dumps({sp.STATUS: "error", sp.MESSAGE: error_message})


def model_to_dict(obj: Any) -> dict:
    return {k: v for k, v in obj.model_dump().items() if v is not None}


def json_serializer(obj: Any) -> Any:
    if isinstance(obj, BaseModel):
        return obj.model_dump()
    elif isinstance(obj, (datetime, date)):
        return obj.isoformat()
    elif isinstance(obj, Path):
        return str(obj)
    elif isinstance(obj, set):
        return list(obj)
    elif isinstance(obj, dict):
        return {k: json_serializer(v) for k, v in obj.items()}
    elif isinstance(obj, list):
        return [json_serializer(v) for v in obj]
    return str(obj)  # Convert any other types to strings


def owed_reason(job_state):
    if job_state["resync_status"] not in ("NONE", "IN_PROGRESS", "FAILED") or job_state["resync_reason"] == "first":
        return None
    if job_state["resync_status"] == "NONE" and job_state["sync_status"] == "NONE":
        return None     # never synced
    # Written since 0.4.0b6; before that, NONE after a good run came from changed filters only.
    return job_state["resync_reason"] or ("filters" if job_state["resync_status"] == "NONE" else "broken")


def _since_start(state, key, schedule):
    """A schedule that was written while the daemon ran cannot have missed anything before its start."""
    seen = getattr(state, "schedules", None)
    return schedule if seen is None or seen.setdefault(key, schedule) == schedule else None


def _missed(schedule, job_state, started):
    """The last planned time that passed after the job's last run and before the daemon was started."""
    last = job_state["last_sync"]
    if not str(schedule or "").strip() or not started or not isinstance(last, datetime) or last >= started:
        return None
    try:
        planned = croniter(schedule, started).get_prev(datetime)
        return planned if planned > last else None
    except (ValueError, TypeError, KeyError):
        return None


def _account(config, job):
    """{conf, remote}: where a login in the browser renews what the job was refused with; None: no such login."""
    path = relogin.conf_path({**config.rclone_options, **job.rclone_options}.get("config"))
    remote = relogin.account(path, job.rclone_remote)
    return {"conf": path, "remote": remote} if remote else None


_CONF = {}


def _cannot_run(config, job):
    """What keeps the job from running, seen in the config already: told at once, not only when its time has come."""
    problem = rules_file_problem(getattr(config, "exclusion_rules_file", None))
    if problem:
        return f"{problem}. Nothing is synced, because what it excludes would be synced too. If you need no rules, remove the line from the config."
    name = job.rclone_remote
    if not re.fullmatch(r"[\w+@. -]+", name) or any(k.startswith("RCLONE_CONFIG_") and k != "RCLONE_CONFIG_PASS" for k in os.environ):
        return None         # written out, or set up in the environment
    option = {**(getattr(config, "rclone_options", None) or {}), **(getattr(job, "rclone_options", None) or {})}.get("config")
    if not _CONF.get(option):
        _CONF[option] = relogin.conf_path(option)
    known = relogin.remotes(_CONF[option])
    return no_remote(name) if known is not None and name not in known else None


def _job_error(error, local, remote=None):
    if not isinstance(error, dict):
        return None
    found = describe(error, local)
    away = found["kind"] == "empty" and found["side"] == "local"
    if found["kind"] == "lock":         # what it says was true then; the window wants what is true now
        path = locks.named_in(found["message"])
        found["lock"] = vars(locks.look(path, [remote, local] if remote else ())) if path else None
    if away or found["kind"] == "base":
        found["back"] = bool(LATER.get(("back", local), lambda: any(files for _, _, files in os.walk(local)) if away else os.path.isdir(os.path.dirname(local))))
    return {**found, "missing_drive": LATER.get(("drive", local), lambda: missing_drive(local)) if away else None}


class _Later:
    """Looks at the synced folders happen on a thread of their own, and the status takes what the last look said:
    a network drive that hangs must not take the status, and with it `daemon stop`, along."""

    def __init__(self):
        self.known, self.asked, self.queue, self.thread = {}, set(), Queue(), None

    def get(self, name, look):
        if self.thread is None:
            self.thread = threading.Thread(target=self._work, daemon=True)
            self.thread.start()
        if name not in self.asked:
            self.asked.add(name)
            self.queue.put((name, look))
        return self.known.get(name)

    def _work(self):
        while True:
            name, look = self.queue.get()
            try:
                self.known[name] = look()
            except Exception as e:
                log_message(f"Status: could not look at {name}: {e}")
            self.asked.discard(name)


LATER = _Later()


def _in_turn(state):
    """The waiting jobs, the next one first."""
    waiting = getattr(state, "queued_paths", None) or ()
    queue = getattr(state, "sync_queue", None)
    order = [item[0] for item in list(queue.queue)] if queue is not None else []
    return [k for k in order if k in waiting] + [k for k in waiting if k not in order]


def _backups(key, base):
    from rclone_bisync_manager.config import get_state_dir
    from rclone_bisync_manager.sync import RESYNC_BACKUP_DIRNAME

    return next((p for p in (os.path.join(base, RESYNC_BACKUP_DIRNAME, key),
                             os.path.join(get_state_dir(), "backups", key)) if os.path.isdir(p)), None)


def standardize_status(status):
    """Normalize per-job sync/resync status for JSON. Expects str or dict; returns str."""
    if status is None:
        return "NONE"
    if isinstance(status, str):
        return status
    if isinstance(status, dict):
        return next((v for v in status.values() if v != "NONE"), "NONE")
    return "NONE"
