"""Centralized subprocess execution module for consistent command execution.

This module provides a unified interface for subprocess operations,
standardizing error handling, logging, and execution patterns across
the codebase.
"""

import logging
import os
import re
import shlex
import shutil
import signal
import subprocess
import threading
from typing import Any, Dict, List, Optional, Tuple, Union

from rclone_bisync_manager.env_helpers import rclone_env
from rclone_bisync_manager.logging_utils import log_error, log_message


_logger = logging.getLogger(__name__)

# The rclone process currently running a sync, so shutdown can actually stop it. Nothing held a
# handle before: rclone was launched with a blocking subprocess.run, so `daemon stop` could only
# wait for it to finish on its own -- hours, for a large resync.
_current_child_lock = threading.Lock()
_current_child: Optional[subprocess.Popen] = None


def _listen(proc, listen):
    """communicate(), with each line of stderr handed to `listen` as it comes."""
    out, err = [], []
    reader = threading.Thread(target=lambda: out.append(proc.stdout.read()), daemon=True)
    reader.start()
    for line in proc.stderr:
        err.append(line)
        listen(line)
    reader.join()
    proc.wait()
    proc.stdout.close()
    proc.stderr.close()
    return "".join(out), "".join(err)


def _run_tracked(command: List[str], timeout: Optional[float] = None,
                 cpulimit_percent: Optional[int] = None, listen=None, started=None) -> subprocess.CompletedProcess:
    """Run a command as a tracked child in its own process group.

    Its own session means terminate_current_child() can signal the whole group.

    cpulimit watches the running process instead of starting it: some builds (Debian's) print into the
    output of a command they start and always exit 0, so an aborted sync looked like a good one.
    """
    global _current_child
    proc = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        # Names of files in the output can be in any encoding.
        encoding="utf-8",
        errors="replace",
        start_new_session=True,
        env=rclone_env(),
    )
    with _current_child_lock:
        _current_child = proc
    if started:
        started(proc.pid)
    limiter = None
    if cpulimit_percent:
        try:
            limiter = subprocess.Popen(
                ["cpulimit", "-z", "-l", str(cpulimit_percent), "-p", str(proc.pid)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        except OSError as e:
            log_error(f"cpulimit did not start, running without CPU limiting: {e}")
    try:
        stdout, stderr = _listen(proc, listen) if listen else proc.communicate(timeout=timeout)
    finally:
        with _current_child_lock:
            _current_child = None
        if limiter is not None:
            limiter.kill()
            limiter.wait()
            if proc.poll() is None:
                # Ctrl-C got here first. cpulimit works by pausing the process; do not leave it paused.
                os.killpg(proc.pid, signal.SIGCONT)
    return subprocess.CompletedProcess(command, proc.returncode, stdout, stderr)


def current_pid() -> Optional[int]:
    """The rclone that works for a sync now, if any."""
    with _current_child_lock:
        return _current_child.pid if _current_child is not None and _current_child.returncode is None else None


def terminate_current_child(grace_seconds: float = 30) -> bool:
    """Terminate the running rclone, if any. Returns True if one was signalled.

    Aborting a bisync is safe to do: rclone leaves the prior listings intact, and a job left
    needing repair re-enters the resync branch on its next run (see sync.RESYNC_PENDING_STATES).
    """
    with _current_child_lock:
        proc = _current_child
    if proc is None or proc.poll() is not None:
        return False
    try:
        pgid = os.getpgid(proc.pid)
    except OSError:
        return False

    log_message(f"Stopping rclone (pid {proc.pid}) so the daemon can shut down.", logging.WARNING)
    try:
        os.killpg(pgid, signal.SIGTERM)
    except OSError:
        return False
    try:
        proc.wait(timeout=grace_seconds)
    except subprocess.TimeoutExpired:
        log_message(f"rclone ignored SIGTERM for {grace_seconds}s; killing it.", logging.WARNING)
        try:
            os.killpg(pgid, signal.SIGKILL)
        except OSError:
            pass
    return True


class SubprocessError(Exception):
    """Base exception for subprocess execution errors."""
    
    def __init__(self, message: str, returncode: int = None, stdout: str = None, stderr: str = None):
        super().__init__(message)
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def run_command(
    command: List[str],
    capture_output: bool = True,
    text: bool = True,
    check: bool = False,
    env: Optional[Dict[str, str]] = None,
    timeout: Optional[float] = None,
) -> subprocess.CompletedProcess:
    """Run a subprocess command with standardized error handling.
    
    Args:
        command: List of command arguments
        capture_output: Capture stdout and stderr (default: True)
        text: Use text mode (default: True)
        check: Raise exception if returncode != 0 (default: False)
        env: Optional environment variables (overrides default)
    
    Returns:
        CompletedProcess object with stdout, stderr, and returncode
    
    Raises:
        SubprocessError: If command fails and check=True
    """
    try:
        result = subprocess.run(
            command,
            capture_output=capture_output,
            text=text,
            check=check,
            env=env,
            timeout=timeout,
        )
        return result
    except subprocess.CalledProcessError as e:
        log_error(f"Command failed: {' '.join(shlex.quote(str(arg)) for arg in command)}")
        log_error(f"Return code: {e.returncode}")
        log_error(f"Stdout: {e.stdout}")
        log_error(f"Stderr: {e.stderr}")
        raise SubprocessError(
            f"Command failed: {' '.join(shlex.quote(str(arg)) for arg in command)}",
            returncode=e.returncode,
            stdout=e.stdout,
            stderr=e.stderr,
        ) from e


def check_command_exists(command: str) -> bool:
    """Check if a command exists on the system PATH.
    
    Args:
        command: Command name to check
    
    Returns:
        True if command exists, False otherwise
    """
    return shutil.which(command) is not None


def check_command_output(
    command: List[str],
    expected_content: Optional[str] = None,
    ignore_patterns: Optional[List[str]] = None,
) -> Tuple[bool, str, str]:
    """Run a command and check its output.
    
    Args:
        command: List of command arguments
        expected_content: Optional string that should be in output
        ignore_patterns: Optional list of regex patterns to ignore in output
    
    Returns:
        Tuple of (success, stdout, stderr)
    """
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            check=False,
        )
        
        success = result.returncode == 0
        
        # Check for expected content
        if expected_content and success:
            stdout_str = result.stdout
            if expected_content not in stdout_str:
                log_message(f"Expected content not found in output: {expected_content}")
                success = False
        
        # Check for ignored patterns
        if ignore_patterns and success and result.stdout:
            import re
            for pattern in ignore_patterns:
                if re.search(pattern, result.stdout, re.IGNORECASE):
                    log_message(f"Ignored pattern found in output: {pattern}")
                    success = False
        
        return success, result.stdout or "", result.stderr or ""
    
    except Exception as e:
        log_error(f"Error running command: {e}")
        return False, "", str(e)


def get_command_output(
    command: List[str],
    timeout: Optional[float] = None,
) -> str:
    """Run a command and return its stdout.
    
    Args:
        command: List of command arguments
        timeout: Optional timeout in seconds
    
    Returns:
        Command stdout as string
    
    Raises:
        SubprocessError: If command fails
    """
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            check=True,
            timeout=timeout,
        )
        return result.stdout or ""
    
    except subprocess.TimeoutExpired:
        error_msg = f"Command timed out: {' '.join(shlex.quote(str(arg)) for arg in command)}"
        log_error(error_msg)
        raise SubprocessError(error_msg)
    
    except subprocess.CalledProcessError as e:
        error_msg = f"Command failed: {' '.join(shlex.quote(str(arg)) for arg in command)}"
        log_error(error_msg)
        raise SubprocessError(error_msg) from e


def run_with_cpulimit(
    command: List[str],
    cpulimit_percent: int,
    timeout: Optional[float] = None,
    **following,
) -> subprocess.CompletedProcess:
    """Run a command with cpulimit watching it, to limit CPU usage.
    
    Args:
        command: List of command arguments
        cpulimit_percent: CPU limit percentage (0-100)
        timeout: Optional timeout in seconds
    
    Returns:
        CompletedProcess object
    
    Raises:
        SubprocessError: If cpulimit is not installed or command fails
    """
    if not check_command_exists("cpulimit"):
        error_msg = "cpulimit is not installed or not in PATH. CPU limiting will not be enabled."
        log_error(error_msg)
        raise SubprocessError(error_msg)
    
    try:
        result = _run_tracked(command, timeout=timeout, cpulimit_percent=cpulimit_percent, **following)

        # Return the CompletedProcess whatever the exit code: it is rclone's, and only the
        # caller can classify it. Raising here skipped handle_rclone_exit_code entirely, so a
        # failed sync kept its previous "COMPLETED" status and never reached sync_errors --
        # and exit 9 ("nothing transferred", a SUCCESS under --error-on-no-transfer) looked
        # like a failure, leaving resync_status IN_PROGRESS and resyncing forever.
        return result
    
    except subprocess.TimeoutExpired:
        error_msg = f"Command timed out: {' '.join(shlex.quote(str(arg)) for arg in command)}"
        log_error(error_msg)
        raise SubprocessError(error_msg)
    
    except Exception as e:
        error_msg = f"Error running cpulimit: {e}"
        log_error(error_msg)
        raise SubprocessError(error_msg) from e


# The first rclone whose bisync knows --resync-mode and --backup-dir2, without which a resync may lose files.
MIN_RCLONE = (1, 66)
_rclone_problem = {}
rclone_seen = ""        # "rclone v1.76.1", once rclone_problem has looked


def rclone_problem() -> Optional[str]:
    """Why the installed rclone cannot be used, or None. Several distros ship one that is too old. Asked
    again only when the program file has changed."""
    global rclone_seen
    path = shutil.which("rclone")
    if not path:
        return None         # execute_rclone_command says so
    key = (path, os.stat(path).st_mtime_ns)
    if key not in _rclone_problem:
        try:
            out = subprocess.run([path, "version"], capture_output=True, text=True, timeout=30).stdout
        except (OSError, subprocess.SubprocessError):
            return None
        found = re.search(r"rclone v(\d+)\.(\d+)\S*", out or "")
        rclone_seen = found[0] if found else ""
        _rclone_problem[key] = None if not found or (int(found[1]), int(found[2])) >= MIN_RCLONE else (
            f"{found[0]} ({path}) is too old: version {MIN_RCLONE[0]}.{MIN_RCLONE[1]} or newer is needed. If your "
            f"distribution has none, install it from https://rclone.org/install/")
    return _rclone_problem[key]


def execute_rclone_command(
    rclone_args: List[str],
    cpulimit_percent: Optional[int] = None,
    max_cpu_usage_percent: int = 100,
    timeout: Optional[float] = None,
    **following,
) -> subprocess.CompletedProcess:
    """Execute an rclone command with standardized options.
    
    Args:
        rclone_args: List of rclone arguments
        cpulimit_percent: Optional CPU limit percentage (overrides max_cpu_usage_percent)
        max_cpu_usage_percent: Maximum CPU usage percentage (default: 100)
        timeout: Optional timeout in seconds (not together with listen)
        following: `listen`, called with each line of stderr as it comes; `started`, called with the process id
    
    Returns:
        CompletedProcess object
    """
    if not check_command_exists("rclone"):
        error_msg = "rclone is not installed or not in PATH. Please install it and try again."
        log_error(error_msg)
        raise SubprocessError(error_msg)
    
    if cpulimit_percent is not None and not (0 <= cpulimit_percent <= 100):
        error_msg = f"CPU limit percentage must be between 0 and 100, got {cpulimit_percent}"
        log_error(error_msg)
        raise SubprocessError(error_msg)

    # 100 means "no limit", so don't pay for the wrapper -- the default of 100 used to route
    # every single run through cpulimit.
    if cpulimit_percent is not None and 0 < cpulimit_percent < 100:
        if check_command_exists("cpulimit"):
            return run_with_cpulimit(rclone_args, cpulimit_percent, timeout, **following)
        # cpulimit not installed: degrade gracefully and run without CPU limiting
        # rather than aborting the sync. Install cpulimit to enforce the limit.
        log_message(
            "cpulimit is not installed or not in PATH; running without CPU limiting.",
            logging.WARNING,
        )

    # No cpulimit (not requested, or not available), run directly -- still tracked, so shutdown
    # can stop it.
    return _run_tracked(rclone_args, timeout=timeout, **following)


def check_access_marker(path: str, test_file_name: str, options=(), env=None) -> Tuple[Optional[str], str]:
    """Look for the access-check file of rclone's --check-access in the top of path, before a run.

    Args:
        path: Local path, or remote in "remote:path" form
        test_file_name: Marker filename rclone expects (--check-filename)
        options: the job's options for rclone, without filters: one that hides the file is rclone's to report
        env: the environment for rclone

    Returns:
        (None, "") if the file is there. Else one of "unreadable" (with rclone's words: a server that is away,
        a refused login ...), "no_folder", "empty" (the folder holds nothing at all), "a_folder" (there is a
        folder of that name) or "no_file".
    """
    try:
        result = subprocess.run(["rclone", "lsf", path, *options], capture_output=True, text=True, errors="replace",
                                env=env, check=False)
    except OSError as e:
        return "unreadable", str(e)
    if result.returncode == 3:      # directory not found
        return "no_folder", ""
    if result.returncode != 0:
        return "unreadable", result.stderr.strip()

    # One entry per line, folders with a trailing slash. Whole entries only: RCLONE_TESTING.txt is not it.
    entries = result.stdout.split("\n")
    if test_file_name in entries:
        return None, ""
    if test_file_name + "/" in entries:
        return "a_folder", ""
    return ("no_file" if any(entries) else "empty"), ""


def verify_required_tools(tools: List[str]) -> None:
    """Verify required CLI tools are installed and on PATH.
    
    Args:
        tools: List of tool names to check
    
    Raises:
        SubprocessError: If any required tool is missing
    """
    for tool in tools:
        if not check_command_exists(tool):
            error_msg = f"{tool} is not installed or not in PATH. Please install it and try again."
            log_error(error_msg)
            raise SubprocessError(error_msg)
