import json
import os
import signal
import socket
import sys
import threading
import time
import traceback
import uuid
from rclone_bisync_manager.status_server import owed_reason, start_status_server
from rclone_bisync_manager.sync_state_store import get_sync_state_store
from rclone_bisync_manager.logging_utils import log_message, log_error, setup_loggers
from rclone_bisync_manager.subprocess_executor import terminate_current_child

# How long a sync in flight gets to finish on its own before shutdown stops rclone.
SHUTDOWN_SYNC_GRACE_SECONDS = 20
from rclone_bisync_manager.utils import check_and_create_lock_file, handle_filter_changes, release_start_guard, rules_file_problem
from rclone_bisync_manager import locks, resync_plan
from rclone_bisync_manager.reasons import kind_of
from rclone_bisync_manager.preview import NAMES, look, missing_drive, mounted_at, run_quietly
from rclone_bisync_manager.sync import (
    HOLD, RESYNC_DEFAULT_MODE, SAID, STOP_ASKED, backup_folder, in_words, note_run, perform_sync_operations, record_failure, notify_user, tell_failure, tell_once, tell_withheld,
)
from rclone_bisync_manager.sync_context import build_sync_context
from rclone_bisync_manager.config import options_for, signal_handler
from rclone_bisync_manager import pause as pauses
from rclone_bisync_manager import status_protocol as sp
from rclone_bisync_manager.daemon_state import DaemonRuntimeState
import rclone_bisync_manager.daemon_state as state_module
from rclone_bisync_manager.runtime_paths import (
    clear_crash_log,
    get_add_sync_socket_path,
    get_lock_file_path,
    write_crash_log,
)
from rclone_bisync_manager.daemon_client import request_stop, request_status
import threading
from datetime import datetime, timedelta
import fcntl
from types import SimpleNamespace
from croniter import croniter

# Injected by run_daemon_start before DaemonContext; used by daemon_main and helpers.
_daemon_config = None
_daemon_scheduler = None

# Daemon child process uses sys.exit(1) on failure so "daemon start" fails and CLI/tray see the exit code.


def _sync_worker(state):
    """Run queued syncs on their own thread.

    Syncs used to run inline in the main loop, so a long sync froze the daemon: while a multi-hour
    resync ran, nothing evaluated the schedule (other jobs were not even queued, and their cron
    times silently passed), the config-change check stopped, and shutdown could not proceed.
    """
    while state.running and not state.shutting_down:
        if not state.in_limbo and not state.config_invalid:
            try:
                process_sync_queue()
            except Exception as e:
                log_error(f"Sync worker error: {e}\n{traceback.format_exc()}")
        time.sleep(1)


def _run_main_loop(state, status_thread):
    """Run the main daemon loop and graceful shutdown. Uses state_module.daemon_state, _daemon_config, _daemon_scheduler."""
    last_config_check = time.time()
    config_check_interval = 1
    last_lock_look = last_reload = 0
    clock = time.time() - time.monotonic()

    worker = threading.Thread(target=_sync_worker, args=(state,), name="sync-worker", daemon=True)
    worker.start()

    while state.running:
        current_time = time.time()
        if current_time - last_config_check >= config_check_interval:
            _daemon_config.check_config_changed()
            if (state.config_invalid or state.config_refused) and _daemon_config.settled_change():
                log_message("The config file was changed after the error. Reading it again.")
                reload_config()
            elif state.config_invalid and state.reload_again and current_time - last_reload > 60:
                last_reload = current_time
                reload_config()
            last_config_check = current_time
        if current_time - last_lock_look >= LOCK_LOOK:
            last_lock_look = current_time
            try:
                if not state.in_limbo and not state.config_invalid:
                    go_on_after_locks(state)
            except Exception as e:
                log_error(f"The locks of earlier runs could not be looked at: {e}")
        if pauses.is_over(state.pause):
            log_message(resume()[1])

        if not state.in_limbo and not state.config_invalid:
            # Scheduling only; the worker thread runs the syncs.
            try:
                clock = plan_after_clock_change(clock)
                try_again(state)
                go_on_after_cut(state)
                check_scheduled_tasks()
            except OSError as e:
                # The run is queued and scheduled by then; only its next time could not be saved.
                log_error(f"Could not save the schedule: {e}")
                tell_once("(daemon)", "Bisync: the state cannot be saved",
                          f"{e}. Jobs may fail until this is repaired. Is the disk full?")

        time.sleep(1)
        if state.shutting_down:
            print("Shutdown signal received, initiating graceful shutdown")
            log_message(
                "Shutdown signal received, initiating graceful shutdown")
            break

    print("Exiting main daemon loop")

    # Graceful shutdown
    log_message('Daemon shutting down...')

    # Give a sync in flight a moment to finish on its own, then stop rclone outright. Waiting it
    # out is not an option: a resync of a large remote runs for hours, and `daemon stop` used to
    # block for exactly that long. Aborting is safe -- the job re-enters the resync branch on its
    # next run rather than being left broken.
    shutdown_start = time.time()
    while state.currently_syncing and time.time() - shutdown_start < SHUTDOWN_SYNC_GRACE_SECONDS:
        log_message(f"Waiting for current sync to finish: {state.currently_syncing}")
        time.sleep(2)

    if state.currently_syncing:
        log_message(
            f"Sync '{state.currently_syncing}' still running after "
            f"{SHUTDOWN_SYNC_GRACE_SECONDS}s; stopping rclone so the daemon can exit."
        )
        terminate_current_child()

    worker.join(timeout=30)
    if worker.is_alive():
        log_error("Sync worker did not exit; shutting down anyway.")

    # Clean up sync queue on shutdown - remove excess items
    queue_cleanup_count = 0
    while not state.sync_queue.empty() and state.sync_queue.qsize() > MAX_QUEUE_SIZE:
        try:
            state.sync_queue.get_nowait()
            queue_cleanup_count += 1
        except:
            break

    if queue_cleanup_count > 0:
        log_message(f"Cleaned up {queue_cleanup_count} excess jobs from sync queue during shutdown")

    if state.queued_paths:
        waiting = list(state.sync_queue.queue)
        # A resync, a lifted limit and approved deletions were a yes to what was shown then: they are asked for again.
        later = [k for k, force, resync in waiting if not force and not resync and k not in state.approved]
        rest = [k for k, *_ in waiting if k not in later]
        log_message("Not run any more: " + (", ".join(rest) or "none") + f". After the next start: {', '.join(later) or 'none'}")
        try:
            get_sync_state_store().sync_state.waiting = later
            get_sync_state_store().save()
        except OSError as e:
            log_error(f"Could not write down which jobs were waiting: {e}")
    state.queued_paths.clear()
    state.shutdown_complete = True
    log_message('Daemon shutdown complete.')
    status_thread.join(timeout=5)


def daemon_main():
    """Run loop entry (child after fork): acquire lifecycle lock, state, signals, threads, config load, main loop, shutdown."""
    print("Entering daemon_main()")
    if _daemon_config is None or _daemon_scheduler is None:
        log_error("daemon_main called without injected config/scheduler (must be started via run_daemon_start).")
        sys.exit(1)

    # --- Acquire lifecycle lock (child; parent lock was for start serialization only) ---
    lock_fd, error_message = check_and_create_lock_file()
    release_start_guard()
    if error_message:
        log_error(f"Error starting daemon: {error_message}")
        print(f"Error starting daemon: {error_message}")
        sys.exit(1)

    # --- State setup ---
    state = DaemonRuntimeState()
    state.args = _daemon_config.args
    state.lock_fd = lock_fd
    state.pause = pauses.load()
    state_module.daemon_state = state

    try:
        print("Daemon started in limbo state")
        log_message("Daemon started in limbo state")

        # --- Signal handlers ---
        print("Setting up signal handlers")
        signal.signal(signal.SIGTERM, signal_handler)
        signal.signal(signal.SIGINT, signal_handler)

        # --- Threads: status server, add-sync handler ---
        print("Starting status server thread")
        status_thread = threading.Thread(
            target=start_status_server,
            kwargs={
                "handlers": {"RELOAD": reload_config, "PREVIEW": preview_job, "PAUSE": pause, "RESUME": resume},
                "state": state,
                "config": _daemon_config,
                "max_connections": 10
            },
            daemon=True,
        )
        status_thread.start()

        print("Starting add-sync request handler thread")
        add_sync_thread = threading.Thread(
            target=handle_add_sync_request, daemon=True)
        add_sync_thread.start()

        # --- Config load (exit limbo on success) ---
        print("Attempting to load and validate config")
        try:
            _daemon_config.load_and_validate_config(_daemon_config.args)
            print("Configuration loaded and validated successfully")
            log_message(
                "Configuration loaded and validated successfully. Exiting limbo state.")
            state.in_limbo = False
            state.config_invalid = False
            state.config_error_message = None
            clear_crash_log()
            print("Scheduling tasks")
            read_retries(state)
            _keep_what_the_pause_holds(state)
            _daemon_scheduler.schedule_tasks(_daemon_config._config.sync_jobs, _daemon_config._config.run_missed_jobs)
            if _daemon_config._config.run_initial_sync_on_startup:
                for key, job in _daemon_config._config.sync_jobs.items():
                    if getattr(job, "active", True):
                        log_message(f"run_initial_sync_on_startup: queueing {key}.")
                        if not add_to_sync_queue(key):
                            _daemon_scheduler.schedule_task(key, datetime.now())
        except Exception as e:
            error_trace = traceback.format_exc()
            error_message = f"Configuration error: {str(e)}\n{error_trace}"
            print(f"Configuration error: {str(e)}")
            print(f"Full traceback:\n{error_trace}")
            log_error(f"Configuration error: {str(e)}\n{error_trace}")
            state.in_limbo = True
            state.config_invalid = True
            state.config_error_message = str(e)
            write_crash_log(error_message)  # So tray can show "Show Full Error" when daemon exits
            sys.exit(1)  # Child exit with failure code so "daemon start" fails

        # --- Main loop + graceful shutdown ---
        _run_main_loop(state, status_thread)

    except Exception as e:
        error_message = f"Daemon crashed unexpectedly: {str(e)}\n{traceback.format_exc()}"
        log_error(error_message)
        write_crash_log(error_message)
        sys.exit(1)  # Child exit with failure code so "daemon start" / crash is reported as failure
    finally:
        state_module.daemon_state = None
        if lock_fd is not None:
            try:
                fcntl.lockf(lock_fd, fcntl.LOCK_UN)
                os.close(lock_fd)
            except IOError:
                pass  # Ignore errors during shutdown
            try:
                os.unlink(get_lock_file_path())
            except OSError:
                pass  # Ignore if the file is already gone


def process_sync_queue():
    """Process items in the sync queue with proper error handling."""
    state = state_module.daemon_state
    if state is None:
        return
    if not getattr(_daemon_config, "_config", None):
        return
    while not state.sync_queue.empty() and not state.shutting_down:
        key = None
        force_bisync = False
        force_resync = False
        approved = may_be_empty = resync_mode = None
        by_hand = False
        chosen_for = []
        with state.sync_lock:
            if state.currently_syncing is None:
                key, force_bisync, force_resync = state.sync_queue.get_nowait()
                state.currently_syncing = key
                state.queued_paths.discard(key)
                by_hand = key not in state.automatic
                state.automatic.discard(key)
                approved = state.approved.pop(key, None)
                may_be_empty = state.may_be_empty.pop(key, None)
                resync_mode, *chosen_for = state.resync_modes.pop(key, None) or [None]
                state.current_sync_start_time = datetime.now()
            else:
                break

        if key is not None and key not in _daemon_config._config.sync_jobs:
            log_message(f"Skipping queued job '{key}': no longer in config.")
        elif key is not None and key in _daemon_config._config.sync_jobs and not state.shutting_down:
            SAID.discard(key)
            ctx = None
            if state.retries.get(key, (0,))[0] < len(RETRY_AFTER):
                HOLD.add(key)
            else:
                HOLD.discard(key)
            try:
                # A reload sets the new config a moment before it marks the owed resyncs.
                handle_filter_changes()
                if resync_mode and chosen_for != _folders(key):
                    log_message(f"{key} points to other folders than when its resync was asked for: an ordinary run instead.")
                    force_resync = False
                ctx = build_sync_context(
                    key,
                    _daemon_config,
                    force_bisync_override=force_bisync,
                    force_resync_override=force_resync,
                )
                ctx.approved, ctx.may_be_empty, ctx.resync_mode = approved, may_be_empty, resync_mode if force_resync else None
                perform_sync_operations(key, context=ctx)
                _daemon_config._last_log_position = ctx.log_state.last_log_position
            except Exception as e:
                log_error(f"Sync failed for job '{key}': {e}\n{traceback.format_exc()}")
                tell_failure(key, e)
                if ctx is None:         # not even begun, by a full disk for example: else the window goes on saying "In sync"
                    record_failure(key, SimpleNamespace(state_store=None, dry_run=False, job=_daemon_config._config.sync_jobs[key],
                                                        local_base_path=str(_daemon_config._config.local_base_path)), in_words(e))
                # Continue processing other jobs instead of stopping
            if by_hand:             # the tries that go by themselves are not used up by it
                state.retries.pop(key, None)
            plan_retry(state, key)
            tell_withheld(key, soon=state.shutting_down or bool(state.retries.get(key, (0, None))[1]))
            if not state.shutting_down:
                note_run(key, ctx, begins=False)        # also where the run could not even begin
        if key is not None:
            with state.sync_lock:
                state.currently_syncing = None
                state.current_sync_start_time = None
                STOP_ASKED.discard(key)


def _keep_retries(state):
    """They outlive a restart. A try that was begun and cut off by the end of the daemon is still kept as due."""
    store = get_sync_state_store()
    store.sync_state.retries = {k: [n, at.isoformat() if at else None] for k, (n, at) in state.retries.items()}
    try:
        store.save()
    except OSError as e:
        log_error(f"When jobs are tried again could not be written down: {e}")


def read_retries(state):
    for key, kept in (get_sync_state_store().sync_state.retries or {}).items():
        try:
            state.retries[key] = (int(kept[0]), datetime.fromisoformat(kept[1]) if kept[1] else None)
        except (TypeError, ValueError, IndexError, KeyError):
            log_error(f"When {key} is tried again could not be read; it waits for its next planned time.")


def plan_retry(state, key):
    """After a run: where the other side was not to be reached, the job is tried again before its next planned time."""
    if state.shutting_down:
        return
    before = dict(state.retries)
    _plan_retry(state, key)
    if state.retries != before:
        _keep_retries(state)


def _plan_retry(state, key):
    error = _recorded(key) or {}
    # A resync that this very run made necessary waits for its planned time, so that the user can look at it before.
    owed = get_sync_state_store().sync_state.resync_reasons.get(key) and error.get("sync_type") != "Resync"
    if kind_of(error.get("message")) not in RETRY_KINDS or owed:
        state.retries.pop(key, None)
        return
    n = state.retries.get(key, (0,))[0]
    minutes = RETRY_AFTER[n] if n < len(RETRY_AFTER) else None
    state.retries[key] = (n + 1, datetime.now() + timedelta(minutes=minutes) if minutes else None)
    if minutes:
        log_message(f"{key} is tried again in {minutes} minutes.")


def try_again(state):
    if state.pause or not getattr(_daemon_config, "_config", None):
        return
    for key, (n, at) in list(state.retries.items()):
        if key not in _daemon_config._config.sync_jobs or not _daemon_config._config.sync_jobs[key].active:
            state.retries.pop(key)
        elif at and at <= datetime.now():
            state.retries[key] = (n, None)
            add_to_sync_queue(key)


def go_on_after_cut(state):
    """Queue the jobs whose last run was cut off. A resync that is owed for another reason waits for its planned time, so
    that the user can look at it before."""
    if state.pause or not getattr(_daemon_config, "_config", None):
        return
    now = get_sync_state_store().sync_state
    waiting, now.waiting = now.waiting, []
    for key in waiting:
        job = _daemon_config._config.sync_jobs.get(key)
        if job is not None and key not in now.unfinished and now.resync_reasons.get(key) in (None, "first"):
            log_message(f"{key} was waiting for its turn when the daemon was stopped. It runs now.")
            add_to_sync_queue(key)
    for key in list(now.unfinished):
        job = _daemon_config._config.sync_jobs.get(key)
        if job is None or not job.active or key in state.queued_paths or key == state.currently_syncing:
            continue
        if now.resync_reasons.get(key) not in (None, "first", "asked") and now.resync_status.get(key) != "IN_PROGRESS":
            continue
        log_message(f"The last run of {key} was cut off before its end. It is done again now.")
        add_to_sync_queue(key)


def _recorded(key):
    config = getattr(_daemon_config, "_config", None)
    if not config or key not in config.sync_jobs:
        return None
    error = get_sync_state_store().sync_errors.get(os.path.join(str(config.local_base_path), config.sync_jobs[key].local))
    return error if isinstance(error, dict) else None


def stop_run(key):
    """The user ends this run; the daemon and the other jobs go on. Returns (accepted, message)."""
    state = state_module.daemon_state
    with state.sync_lock:
        if key is None or state.currently_syncing != key:
            return False, f"{key} is not syncing any more."
        STOP_ASKED.add(key)
    log_message(f"The run of {key} is stopped, as asked.")
    threading.Thread(target=terminate_current_child, daemon=True).start()
    return True, f"The run of {key} is being stopped. That can take half a minute."


def plan_after_clock_change(before):
    """A clock that was set back (it was wrong when the computer started) leaves plans far in the future: plan anew.
    `before` and the result: how far the clock is ahead of the one that nobody can set."""
    now = time.time() - time.monotonic()
    if now < before - 60 and getattr(_daemon_config, "_config", None):
        log_message(f"The clock was set back by {before - now:.0f} seconds. The schedule is planned anew.")
        _daemon_scheduler.clear_tasks()
        _keep_what_the_pause_holds(state_module.daemon_state)
        _daemon_scheduler.schedule_tasks(_daemon_config._config.sync_jobs, False)
    return now


def check_scheduled_tasks():
    state = state_module.daemon_state
    if state is None:
        return
    if not getattr(_daemon_config, "_config", None):
        return
    while not state.pause and state.sync_queue.qsize() < MAX_QUEUE_SIZE:     # what is due stays due
        next_task = _daemon_scheduler.get_next_task()
        if next_task and not state.shutting_down:
            now = datetime.now()
            if now >= next_task.scheduled_time:
                task = _daemon_scheduler.pop_next_task()
                if task is None:
                    continue  # A concurrent reload cleared the heap between peek and pop.
                if task.path_key not in _daemon_config._config.sync_jobs:
                    log_message(f"Skipping scheduled task: job '{task.path_key}' no longer in config.")
                    continue
                if not add_to_sync_queue(task.path_key):       # paused in this moment
                    _daemon_scheduler.schedule_task(task.path_key, task.scheduled_time)
                    return
                job_config = _daemon_config._config.sync_jobs[task.path_key]
                schedule = getattr(job_config, "schedule", None)
                if schedule and str(schedule).strip():
                    cron = croniter(schedule, now)
                    next_run = cron.get_next(datetime)
                    _daemon_scheduler.schedule_task(task.path_key, next_run)
            else:
                break
        else:
            break


MAX_QUEUE_SIZE = 50
RETRY_AFTER = (5, 15, 60)       # minutes
RETRY_KINDS = ("network", "server")
LOCK_LOOK = 5           # seconds between two looks at the locks of earlier runs
MAX_LOOKS = 3


def add_to_sync_queue(key, force_bisync=False, resync=False):
    """Queue a run nobody asked for in person (schedule, start of the daemon). One that is already due or
    running is enough then. False only when everything is paused: then it is to be planned for later."""
    state = state_module.daemon_state
    if state is None:
        return True
    if not getattr(_daemon_config, "_config", None) or key not in _daemon_config._config.sync_jobs:
        log_message(f"Skipping add_to_sync_queue: job '{key}' not in config.")
        return True
    # Under the lock: the main loop queues while the worker thread consumes, so an unguarded
    # check-then-put could queue the same job twice.
    with state.sync_lock:
        if state.pause:
            return False
        if state.shutting_down or key in state.queued_paths or key == state.currently_syncing:
            return True
        if state.sync_queue.qsize() >= MAX_QUEUE_SIZE:
            log_message(f"Sync queue at maximum size ({MAX_QUEUE_SIZE}), skipping job '{key}'")
            return True
        state.sync_queue.put_nowait((key, force_bisync, resync))
        state.queued_paths.add(key)
        state.automatic.add(key)
        return True


def _folders(key):
    """The two folders of a job, as the sync names them."""
    config = _daemon_config._config
    job = config.sync_jobs[key]
    return [f"{job.rclone_remote}:{job.remote}", os.path.join(config.local_base_path, job.local)]


def request_sync(key, force_bisync=False, resync=False, approved=None, looked=None, mode=None):
    """A run somebody asked for (tray, `add-sync`). Never dropped without saying so: asked for while the job
    runs, it runs once more afterwards. A resync replaces what waits, forced or not; force is never added to
    a waiting resync. `looked`: the look at both sides that the user was asked with. Returns (accepted, what happens, in words)."""
    state = state_module.daemon_state
    config = getattr(_daemon_config, "_config", None)
    if state is None or state.shutting_down:
        return False, "The daemon is shutting down."
    if state.in_limbo or state.config_invalid or not config:
        return False, "The config file has an error. Nothing is synced until it is repaired and reloaded."
    if key not in config.sync_jobs:
        return False, f"There is no job {key} in the config."
    if resync:
        local = os.path.join(config.local_base_path, config.sync_jobs[key].local)
        drive = missing_drive(local)
        if drive:
            return False, (f"No drive is mounted at {drive}. A resync would write the files of {key} onto the disk "
                           f"below it. Mount the drive first.")
    if mode is not None and mode not in resync_plan.WINNERS:
        return False, f"{mode} is not a way to choose the version that wins."
    with state.sync_lock:
        shown = state.previews.get(key) if approved else None
        if approved and (shown is None or shown.id != approved):
            return False, "This was looked up too long ago. Look at the deletions again."
        look_id, empty = state.looks.get(key, (None, None))
        if resync and looked and looked != look_id:
            return False, "This was looked up too long ago. Ask for it again."
        if resync:
            state.may_be_empty.pop(key, None)
            state.resync_modes.pop(key, None)
            if mode and (key in state.queued_paths or state.sync_queue.qsize() < MAX_QUEUE_SIZE):
                state.resync_modes[key] = [mode, *_folders(key)]
        kind = "resync" if resync else "run"
        if key in state.queued_paths:
            state.automatic.discard(key)        # wanted by a person now, so a pause leaves it
            queue = state.sync_queue.queue
            place = next((i for i, item in enumerate(queue) if item[0] == key), None)
            if place is not None:
                _, had_force, had_resync = queue[place]
                if resync:
                    queue[place] = (key, False, True)
                    if looked:
                        state.may_be_empty[key] = empty or set()
                    state.approved.pop(key, None)
                    return True, f"{key} was waiting already; it is a resync now."
                if had_resync:
                    if force_bisync or shown:
                        return False, f"A resync of {key} is waiting. Let it finish first."
                elif shown:
                    queue[place] = (key, False, False)
                    state.approved[key] = shown
                elif force_bisync:
                    queue[place] = (key, True, False)
                return True, f"{key} is waiting already and runs next in its turn."
        if state.sync_queue.qsize() >= MAX_QUEUE_SIZE:
            return False, f"{MAX_QUEUE_SIZE} runs are waiting already. Try again later."
        state.sync_queue.put_nowait((key, force_bisync and not resync and not shown, resync))
        state.queued_paths.add(key)
        if resync and looked:
            state.may_be_empty[key] = empty or set()
        if shown and not resync:
            state.approved[key] = shown
        if state.currently_syncing == key:
            return True, f"{key} is syncing at the moment. The {kind} you asked for comes right after."
        if state.currently_syncing:
            return True, f"The {kind} of {key} starts when {state.currently_syncing} is done."
        return True, f"The {kind} of {key} was started at {datetime.now():%H:%M}."


def _lock_of(key):
    """(path of the lock file, what is true about it now) for a job whose last run was refused because of it, else None."""
    error = _recorded(key)
    if not error or kind_of(error.get("message")) != "lock":
        return None
    path = locks.named_in(error["message"])
    return (path, locks.look(path, _folders(key))) if path else None


def clear_lock(key, seen):
    """The user says that the lock may go: the one they were shown, and only while no rclone of it runs here.
    Returns why not, or None."""
    path, lock = _lock_of(key) or (None, None)
    if lock is None or lock.state == locks.GONE:
        return None
    if lock.state == locks.RUNNING:
        return f"An earlier run is still working (process {lock.pid}). Nothing was cleared; the job runs when it has ended."
    if lock.id != seen or not locks.clear(path, seen):
        return "The lock has changed meanwhile, or could not be cleared. Look at it again."
    log_message(f"The lock of {key} was cleared as asked ({path}).")
    return None


def go_on_after_locks(state):
    """Queue the jobs whose earlier rclone has ended meanwhile. Each lock is tried once."""
    if state.pause or not _daemon_config._config:
        return
    for key, job in _daemon_config._config.sync_jobs.items():
        if not job.active or key in state.queued_paths or key == state.currently_syncing:
            continue
        path, lock = _lock_of(key) or (None, None)
        if lock is None:
            continue
        error = get_sync_state_store().sync_errors.get(os.path.join(str(_daemon_config._config.local_base_path), job.local)) or {}
        this = (lock.state, lock.id or error.get("timestamp"))
        if lock.state in locks.ENDED and state.locks_tried.get(key) != this:
            state.locks_tried[key] = this
            log_message(f"The earlier run of {key} has ended. The job runs now.")
            add_to_sync_queue(key)


def pause(until=None):
    """No job starts by itself until then. The run that is going on finishes, and what a person asks for runs; what
    the schedule has queued goes back to it. Returns (accepted, what happens, in words)."""
    state, now = state_module.daemon_state, datetime.now()
    if state is None or state.shutting_down:
        return False, "The daemon is shutting down."
    try:
        end = datetime.fromisoformat(until) if until else None
        if end and end <= now:
            return False, "That time has passed already."
    except (TypeError, ValueError):
        return False, f"{until} is not a time."
    trouble = ""
    with state.sync_lock:
        state.pause = {"since": state.pause["since"] if state.pause else now, "until": end}
        try:
            pauses.save(state.pause)
        except OSError as e:
            trouble = f" It could not be written down ({e}), so it ends when the daemon ends."
        back = [item for item in state.sync_queue.queue if item[0] in state.automatic]
        for item in back:
            state.sync_queue.queue.remove(item)
            state.queued_paths.discard(item[0])
        state.automatic.clear()
    for item in back:
        try:
            _daemon_scheduler.schedule_task(item[0], now)
        except OSError as e:
            log_error(f"Could not save the schedule: {e}")
    said = (f"Paused until {end:%d %b %H:%M}." if end else "Paused until you resume.") + (
        f" {state.currently_syncing} still finishes." if state.currently_syncing else "") + trouble
    log_message(said)
    return True, said


def resume():
    """The schedule goes on; each job that was due meanwhile runs once."""
    state = state_module.daemon_state
    if state is None or state.shutting_down:
        return False, "The daemon is shutting down."
    trouble = ""
    with state.sync_lock:
        if not state.pause:
            return True, "Nothing was paused."
        state.pause = None
        try:
            pauses.save(None)
        except OSError as e:
            trouble = f" The file of the pause cannot be removed ({e}), so it comes back when the daemon starts again."
    due = len(_daemon_scheduler.due())
    said = "The pause is over." + (f" {due} job{'s' if due > 1 else ''} that {'were' if due > 1 else 'was'} due meanwhile "
                                   f"{'run' if due > 1 else 'runs'} now." if due else "") + trouble
    log_message(said)
    return True, said


def _keep_what_the_pause_holds(state):
    """Before the plan is made anew (start, reload). A pause can also have ended while the daemon was not running."""
    if state.pause:
        now = datetime.now()
        # A job that came due in the second before the pause may not have been queued any more.
        _daemon_scheduler.keep_due(_daemon_config._config.sync_jobs, state.pause["since"] - timedelta(minutes=1),
                                   min(now, state.pause["until"] or now))


def preview_job(key, resync=False):
    """What the tray shows before it asks for a yes: files missing on one side, and where a resync would write."""
    job_state = get_sync_state_store().sync_state.get_job_state(key)
    state = state_module.daemon_state
    config = getattr(_daemon_config, "_config", None)
    if state is None or not config or key not in config.sync_jobs:
        raise ValueError(f"There is no job {key} in the config, or the config has an error.")
    ctx = build_sync_context(key, _daemon_config)
    local = os.path.join(ctx.local_base_path, ctx.job.local)
    options = options_for('resync', ctx, ctx.job)
    there = f"{ctx.job.rclone_remote}:{ctx.job.remote}"
    said = _recorded(key) or {}
    if said.get("remote") not in (None, there):     # the job's folders were changed since: that run was about others
        said = {}
    answer = {
        "local": local, "remote": there,
        "mounted_at": mounted_at(local), "missing_drive": missing_drive(local),
        "resync_mode": options.get("resync_mode") or RESYNC_DEFAULT_MODE,
        "reason": owed_reason(job_state), "chosen": get_sync_state_store().sync_state.chosen(
            key, f"{ctx.job.rclone_remote}:{ctx.job.remote}", local),
        "state": "new" if job_state["last_good"] is None else "well" if job_state["sync_status"] == "COMPLETED"
                 and job_state["resync_status"] == "COMPLETED" else "trouble",
        "kind": kind_of(said.get("message")), "said": said.get("message"), "conf": options.get("config"),
        "backup": (options.get("backup_dir2") if options.get("backup_dir1") else None) or backup_folder(key, local, ctx),
    }
    empty, found = None, f"{key} is syncing at the moment"
    if state.currently_syncing != key:
        # Few at a time: each keeps a place at the status socket, and STOP and STATUS need theirs.
        with state.sync_lock:
            if key in state.looking or len(state.looking) >= MAX_LOOKS:
                raise ValueError(f"{', '.join(sorted(state.looking))}: being compared already. Wait for that.")
            state.looking.add(key)
        try:
            def plan(here, there):
                try:
                    answer["plan"] = resync_plan.make(answer["remote"], local, options, here, there,
                                                          lambda args: run_quietly(args, 30), RESYNC_DEFAULT_MODE)
                except Exception as e:
                    answer["plan_problem"] = str(e)
                    answer["no_dates"] = resync_plan.keeps_dates(answer["remote"], options, run_quietly) is False
            empty, found = look(key, config, plan if resync else None)
        except Exception as e:
            found = str(e)
        finally:
            with state.sync_lock:
                state.looking.discard(key)
    answer["look"] = uuid.uuid4().hex
    with state.sync_lock:
        state.looks[key] = (answer["look"], empty)
        if not isinstance(found, str):
            state.previews[key] = found
    if isinstance(found, str):
        return {**answer, "problem": found}
    return {**answer, "id": found.id, "total": found.total, "all_gone": found.all_gone(),
            "here": found.here[:NAMES], "here_count": len(found.here),
            "there": found.there[:NAMES], "there_count": len(found.there)}


def stop_daemon():
    if not os.path.exists(get_lock_file_path()):
        print("Daemon is not running.")
        return
    result = request_stop()
    if result is None:
        print("Daemon is not running (no response from socket).")
        return
    if isinstance(result, dict) and result.get(sp.STATUS) == "success":
        print("Daemon is shutting down. Use 'daemon status' to check progress.")
    else:
        msg = result.get(sp.MESSAGE, result) if isinstance(result, dict) else result
        if "Connection refused" in str(msg):
            print("Daemon is not running: it has ended without clearing up. The next start does that.")
        else:
            print(f"Error stopping daemon: {msg}")


def print_daemon_status():
    status_dict = request_status(timeout=5)
    if status_dict is None:
        print("Daemon is not running.")
        return
    if not isinstance(status_dict, dict):
        print("Unexpected status response from daemon.")
        return
    if status_dict.get(sp.SHUTTING_DOWN, False):
        print("Daemon is shutting down. Current status:")
    print(json.dumps(status_dict, ensure_ascii=False, indent=2))


def _answer_add_sync(conn):
    """One client on a thread of its own, so that one that says nothing keeps nobody else waiting."""
    plain = True
    try:
        conn.settimeout(5)
        try:
            asked = json.loads(conn.recv(65536).decode('utf-8', errors='replace'))
        except ValueError:
            asked = None
        if not isinstance(asked, dict):
            conn.sendall(b"ERROR: invalid JSON or non-object payload")
            return
        plain = not asked.get('explain')        # a tray of 0.4.0b5 knows only "OK" or something else
        job = asked.get('job_key')
        force, resync = bool(asked.get('force_bisync')), bool(asked.get('resync'))
        if not isinstance(job, str):
            accepted, message = False, "missing job_key"
        elif asked.get("stop_run"):
            accepted, message = stop_run(job)
        else:
            refused = clear_lock(job, asked["unlock"]) if asked.get("unlock") else None
            accepted, message = (False, refused) if refused else request_sync(job, force, resync, asked.get('approved'), asked.get('looked'), asked.get('mode'))
            log_message(f"Asked for {job} (force: {force}, resync: {resync}, approved deletions: "
                        f"{bool(asked.get('approved'))}): {message}")
        if plain:
            conn.sendall(b"OK" if accepted else f"ERROR: {message}".encode())
        else:
            conn.sendall(json.dumps({sp.STATUS: "success" if accepted else "error", sp.MESSAGE: message}).encode())
    except socket.timeout:
        log_message("Add-sync request: a client connected and sent nothing.")
    except Exception as e:
        log_error(f"Error handling add-sync request: {str(e)}")
        try:
            conn.sendall(b"ERROR: invalid request")
        except OSError:
            pass
    finally:
        conn.close()


def handle_add_sync_request():
    socket_path = get_add_sync_socket_path()
    if os.path.exists(socket_path):
        os.unlink(socket_path)

    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(socket_path)
    server.listen(10)
    server.settimeout(1)

    state = state_module.daemon_state
    while state is not None and state.running and not state.shutting_down:
        try:
            conn, _ = server.accept()
        except socket.timeout:
            continue
        except OSError as e:
            log_error(f"Error accepting an add-sync request: {e}")
            time.sleep(1)
            continue
        threading.Thread(target=_answer_add_sync, args=(conn,), daemon=True).start()

    server.close()
    try:
        os.unlink(socket_path)
    except OSError:
        pass


def _keep_old_settings(state, error):
    """A changed file with an error stops nothing: the settings from before go on, and the user hears what is not in force."""
    changes = _daemon_config.not_in_force()
    if not os.path.exists(_daemon_config.config_file):
        changes, error = [], f"The config file is gone: {_daemon_config.config_file}. Put it back, or restart without it to have an example written."
    state.config_refused = {"error": error, "changes": changes}
    log_error(f"The changed config file has an error, so the settings from before still run. Not in force: {'; '.join(changes) or 'the file'}. "
              f"Error: {error}")
    notify_user("The changed config has an error", "The settings from before still run. Not in force: "
                f"{'; '.join(changes) or 'what was changed in the file'}. Error: {error[:300]}")
    return False


def reload_config():
    state = state_module.daemon_state
    if state is None:
        return False
    args = state.args if state.args is not None else _daemon_config.args
    state.reload_again = False
    try:
        log_before = getattr(_daemon_config, "log_file_path", None)
        try:
            _daemon_config.load_and_validate_config(args)
        except Exception as e:
            if state.in_limbo or not getattr(_daemon_config, "_config", None):
                raise
            return _keep_old_settings(state, str(e))
        _daemon_config.reset_config_changed_flag()  # Only clear after successful load so status never briefly reports False before apply
        if log_before and getattr(_daemon_config, "log_file_path", None) != log_before:
            log_message(f"The log goes on in {_daemon_config.log_file_path}.")
            setup_loggers(getattr(args, "console_log", False))
        log_message("Config reloaded successfully.")
        # A reload is the usual moment a changed filter file first gets noticed.
        handle_filter_changes()
        _daemon_scheduler.clear_tasks()
        _keep_what_the_pause_holds(state)
        # run_missed_jobs=False: a reload is not a restart. Re-running the missed-job scan here
        # makes editing the config start transfers -- tightening a schedule replays every
        # occurrence since the last sync. Missed jobs are caught on daemon start.
        _daemon_scheduler.schedule_tasks(_daemon_config._config.sync_jobs, False)
        state.config_invalid = False
        state.in_limbo = False
        state.config_error_message = state.config_refused = None
        problem = rules_file_problem(getattr(_daemon_config._config, "exclusion_rules_file", None))
        if problem:
            notify_user("No job is synced: the exclusion file is missing", f"{problem}. What it excludes would be synced too.")
        return True
    except Exception as e:
        error_message = f"Error reloading config: {in_words(e)}"
        state.reload_again = isinstance(e, OSError) and not isinstance(e, FileNotFoundError)
        log_error(error_message)
        state.config_invalid = True
        state.in_limbo = True
        state.config_error_message = error_message
        log_message("Daemon entering limbo state due to invalid configuration.")
        return False
