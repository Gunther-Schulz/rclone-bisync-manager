"""Command layer: one entry point per CLI command. Main dispatches here."""

import json
import os
import signal
import sys
import traceback
from datetime import datetime, timedelta

import daemon

from rclone_bisync_manager.config import signal_handler
from rclone_bisync_manager.daemon_client import request_add_sync, request_pause, request_reload, request_resume, request_status
import rclone_bisync_manager.daemon_functions as daemon_functions
from rclone_bisync_manager.daemon_functions import daemon_main, print_daemon_status, stop_daemon
from rclone_bisync_manager.scheduler import SyncScheduler
from rclone_bisync_manager.logging_utils import (
    ensure_log_file_path,
    log_config_file_location,
    log_error,
    log_files_to_preserve,
    log_message,
    set_config,
    setup_loggers,
)
from rclone_bisync_manager.env_helpers import env_dir
from rclone_bisync_manager.runtime_paths import get_lock_file_path
from rclone_bisync_manager import status_protocol as sp
from rclone_bisync_manager.sync import perform_sync_operations
from rclone_bisync_manager.sync_context import build_sync_context
from rclone_bisync_manager.utils import (
    check_and_create_lock_file,
    start_guard_files,
    ensure_rclone_dir,
    handle_filter_changes,
    acquire_sync_lock,
    daemon_is_running,
    release_sync_lock,
)
from rclone_bisync_manager.subprocess_executor import verify_required_tools


def _other_config(args):
    """--config with a command for the running daemon, which reads another file: it would be dropped without a word."""
    if not getattr(args, "config", None) or args.command == "sync" or getattr(args, "action", None) == "start":
        return None
    theirs = (request_status() or {}).get("config_file_location")
    if not theirs or os.path.realpath(theirs) == os.path.realpath(os.path.expanduser(args.config)):
        return None
    return f"Error: the running daemon uses {theirs}, not {args.config}, and it keeps the file it was started with. Nothing was done."


def run_command(args, config_obj):
    """Dispatch by (command, action). Returns exit code 0 or 1, or never returns (daemon start)."""
    problem = _other_config(args)
    if problem:
        print(problem)
        return 1
    if args.command == "daemon":
        if args.action == "start":
            return run_daemon_start(args, config_obj)
        if args.action == "stop":
            return run_daemon_stop()
        if args.action == "status":
            return run_daemon_status()
        if args.action == "reload":
            return run_daemon_reload(args)
        if args.action in ("pause", "resume"):
            return run_daemon_pause(args)
    if args.command == "sync":
        return run_sync(args, config_obj)
    if args.command == "add-sync":
        return run_add_sync(args)
    return 1


def _bootstrap_for_daemon(args, config_obj):
    """Setup logging, tools, dirs before daemonize. Raises on failure."""
    config_obj.initialize_config(args)
    set_config(config_obj)
    ensure_log_file_path()
    setup_loggers(getattr(args, 'console_log', False))
    log_config_file_location(config_obj.config_file)
    log_message("Daemon initialization started")
    log_path = getattr(config_obj, "log_file_path", None)
    if log_path:
        print(f"Using log file: {log_path}")
    else:
        print("Warning: Log file path not set or configuration not loaded properly.")
    print("Checking tools and directories...")
    verify_required_tools(["rclone"])
    ensure_rclone_dir()
    if not env_dir("HOME", ""):
        raise ValueError("Unable to determine home directory")


def is_systemd_service():
    """Whether systemd started this very process as a service. INVOCATION_ID alone does not say so: desktop programs and
    terminals of a systemd session have it too and hand it down. SYSTEMD_EXEC_PID (systemd 248 and newer) names the process
    systemd started; without it, the parent has to be systemd."""
    named = os.environ.get("SYSTEMD_EXEC_PID")
    if named:
        return named == str(os.getpid())
    if not os.environ.get("INVOCATION_ID"):
        return False
    try:
        with open(f"/proc/{os.getppid()}/comm") as f:
            return f.read().strip() == "systemd"
    except OSError:
        return False


def run_daemon_start(args, config_obj):
    """Bootstrap, lock, then run under DaemonContext. Never returns on success; returns 1 on failure."""
    try:
        # --- Bootstrap: logging, tools, dirs (no lock yet) ---
        print("Initializing daemon...")
        _bootstrap_for_daemon(args, config_obj)

        # --- Acquire start lock (parent; serializes "daemon start") ---
        print("Creating lock file...")
        lock_fd, error_message = check_and_create_lock_file()
        if error_message:
            raise ValueError(f"Error: {error_message}")
        # Only now: it writes the state, and a start that is refused would write into the running daemon's.
        handle_filter_changes()

        # --- Daemonize: child runs run loop; parent exits ---
        print("Starting daemon process...")
        log_message("Starting daemon in limbo state...")
        daemon_functions._daemon_config = config_obj
        daemon_functions._daemon_scheduler = SyncScheduler()
        set_config(config_obj)
        # Don't detach when systemd is supervising us. python-daemon only skips the double-fork
        # when the parent is PID 1, which is true for a SYSTEM unit but not a `systemctl --user`
        # one (whose parent is `systemd --user`). There we would fork away, the process systemd
        # tracks would exit 0, systemd would call the service dead and kill the real daemon -- and
        # since the exit was clean, Restart=on-failure wouldn't even bring it back.
        under_systemd = is_systemd_service()
        with daemon.DaemonContext(
            working_directory="/",
            umask=0o002,
            detach_process=False if under_systemd else None,
            signal_map={
                signal.SIGTERM: signal_handler,
                signal.SIGINT: signal_handler,
            },
            stdout=sys.stdout,
            stderr=sys.stderr,
            # Keep the open log file fd(s) alive across daemonization; otherwise
            # python-daemon closes them and all post-fork logging is silently lost.
            files_preserve=log_files_to_preserve() + start_guard_files(),
        ):
            config_obj.args = args
            # --- Run loop: acquire lifecycle lock, state, threads, config load, main loop, shutdown ---
            print("Daemon process started. Calling daemon_main()...")
            daemon_main()
    except Exception as e:
        error_trace = traceback.format_exc()
        log_error(f"Error starting daemon: {str(e)}\n{error_trace}")
        print(f"Error starting daemon: {str(e) or type(e).__name__}")
        return 1


def run_daemon_stop():
    """Stop daemon via socket. Returns 0."""
    stop_daemon()
    return 0


def run_daemon_status():
    """Print daemon status. Returns 0."""
    print_daemon_status()
    return 0


def run_daemon_pause(args):
    """Pause or resume the schedule. Returns 0 on success, 1 otherwise."""
    if args.action == "resume":
        answer = request_resume()
    else:
        hours = getattr(args, "hours", None)
        try:
            until = (datetime.now() + timedelta(hours=hours)).isoformat(timespec="seconds") if hours is not None else None
        except (OverflowError, ValueError):
            print("--hours: that is no useful number.")
            return 1
        answer = request_pause(until)
    print(answer.get(sp.MESSAGE))
    return 0 if answer.get(sp.STATUS) == "success" else 1


def run_daemon_reload(args):
    """Reload daemon config via socket. Returns 0 on success, 1 otherwise."""
    result = request_reload()
    if result is None:
        print("Daemon is not running.")
        return 1
    print(json.dumps(result, indent=2))
    if not isinstance(result, dict):
        return 1
    return 0 if result.get(sp.STATUS) == "success" else 1


def run_sync(args, config_obj):
    """Run sync jobs (one-off, non-daemon). Returns 0 on success, 1 on error."""
    if daemon_is_running():
        print("Error: Daemon is running. Use 'daemon stop' to stop it before running sync manually.")
        return 1

    if not getattr(config_obj, "_config", None):
        print("Error: Configuration not loaded.")
        return 1

    lock_fd, error_message = acquire_sync_lock()
    if error_message:
        print(f"Error: {error_message}")
        return 1

    # A one-off sync must notice a changed filter file too; only the daemon bootstrap did.
    handle_filter_changes()

    try:
        specific = getattr(config_obj, "specific_sync_jobs", None)
        paths_to_sync = specific or [
            key for key, value in config_obj._config.sync_jobs.items() if value.active
        ]
        if specific:
            invalid_jobs = [job for job in specific if job not in config_obj._config.sync_jobs]
            if invalid_jobs:
                print(f"Error: The following sync job(s) do not exist: {', '.join(invalid_jobs)}")
                return 1

        resync_jobs = getattr(args, "resync", None)
        if resync_jobs == [] and specific:
            resync_jobs = specific      # `sync JOB --resync`: the job is named already
        resync_jobs = set(resync_jobs or [])
        dropped = sorted(resync_jobs - set(paths_to_sync))
        if dropped:
            known = [job for job in dropped if job in config_obj._config.sync_jobs]
            print(f"Error: --resync names {', '.join(dropped)}, "
                  + ("not among the jobs of this command" if known else "which the config does not have") + ". Nothing was synced.")
            return 1
        force_bisync_global = getattr(args, "force_operation", False) or getattr(args, "force_bisync", False)
        # None, not False, without the flag: False would overrule `dry_run: true` in the config and sync for real.
        dry_run_override = getattr(args, "dry_run", False) or None
        failed = []
        for key in paths_to_sync:
            force_resync = (key in resync_jobs) or getattr(args, "force_resync", False)
            ctx = build_sync_context(
                key,
                config_obj,
                dry_run_override=dry_run_override,
                force_bisync_override=force_bisync_global,
                force_resync_override=force_resync,
            )
            try:
                if not perform_sync_operations(key, context=ctx):
                    failed.append(key)
                config_obj._last_log_position = ctx.log_state.last_log_position
            except Exception as e:
                print(f"Error syncing job '{key}': {e}")
                failed.append(key)
        if failed:
            print(f"Error: not synced: {', '.join(failed)}")
            return 1
        return 0
    finally:
        release_sync_lock(lock_fd)


def run_add_sync(args):
    """Add sync jobs to daemon queue. Returns 0 if all OK, 1 if any failed."""
    sync_jobs = getattr(args, "sync_jobs", [])
    errors = []
    for job in sync_jobs:
        response = request_add_sync(job)
        if response != "OK":
            errors.append(f"{job}: {response}")
    if errors:
        print(f"Error adding sync job(s): {'; '.join(errors)}")
        return 1
    print(f"Successfully added sync job(s): {', '.join(sync_jobs)}")
    return 0
