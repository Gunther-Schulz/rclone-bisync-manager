"""Client for daemon status socket and add-sync socket. Single place for request/response protocol."""

import json
import os
import socket
import time

from rclone_bisync_manager.runtime_paths import (
    get_status_socket_path,
    get_add_sync_socket_path,
)
from rclone_bisync_manager import status_protocol as sp


def _recv_all(sock, timeout=5):
    """Read until connection closes (for variable-length JSON)."""
    sock.settimeout(timeout)
    chunks = []
    while True:
        chunk = sock.recv(4096)
        if not chunk:
            break
        chunks.append(chunk)
    return b"".join(chunks).decode('utf-8', errors='replace')


def _request_status_once(path, timeout=5):
    """Single attempt at STATUS. Returns (result, None) on success or (None, True) on error (retryable)."""
    client = None
    try:
        client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        client.settimeout(timeout)
        client.connect(path)
        client.sendall(b"STATUS")
        response = _recv_all(client)
        return (json.loads(response) if response else None, None)
    except (socket.error, json.JSONDecodeError):
        return (None, True)
    finally:
        if client is not None:
            try:
                client.close()
            except OSError:
                pass


def request_status(timeout=5, retries=0, retry_delay=0.5):
    """Request STATUS from daemon. Returns parsed dict or None on error.
    When retries > 0, retries on socket/JSON errors (e.g. daemon busy with another request)."""
    path = get_status_socket_path()
    if not path or not os.path.exists(path):
        return None
    for attempt in range(1 + max(0, retries)):
        if attempt > 0:
            time.sleep(retry_delay)
        result, _ = _request_status_once(path, timeout)
        if result is not None:
            return result
    return None


def request_reload(timeout=60):
    """Send RELOAD to daemon. Returns dict with 'status' and 'message', or None if daemon not running."""
    path = get_status_socket_path()
    if not path or not os.path.exists(path):
        return None
    client = None
    try:
        client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        client.settimeout(timeout)
        client.connect(path)
        client.sendall(b"RELOAD")
        response = client.recv(4096).decode('utf-8', errors='replace')
        return json.loads(response) if response else {"status": "error", "message": "No response"}
    except (socket.error, json.JSONDecodeError) as e:
        return {"status": "error", "message": str(e)}
    finally:
        if client is not None:
            try:
                client.close()
            except OSError:
                pass


def _request_stop_once(path, timeout=5):
    """Single attempt at STOP. Returns (result_dict, None) on success or (error_dict, True) on retryable error."""
    client = None
    try:
        client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        client.settimeout(timeout)
        client.connect(path)
        client.sendall(b"STOP")
        response = client.recv(4096).decode('utf-8', errors='replace')
        out = json.loads(response) if response else {"status": "error", "message": "No response"}
        return (out, None)
    except (socket.error, json.JSONDecodeError) as e:
        return ({"status": "error", "message": str(e)}, True)
    finally:
        if client is not None:
            try:
                client.close()
            except OSError:
                pass


def request_stop(timeout=5, retries=0, retry_delay=0.5):
    """Send STOP to daemon. Returns dict with 'status' and 'message', or None if daemon not running.
    When retries > 0, retries on socket/JSON errors (e.g. daemon busy with another request)."""
    path = get_status_socket_path()
    if not path or not os.path.exists(path):
        return None
    last_result = None
    for attempt in range(1 + max(0, retries)):
        if attempt > 0:
            time.sleep(retry_delay)
        result, retryable = _request_stop_once(path, timeout)
        last_result = result
        if result and result.get("status") == "success":
            return result
        if not retryable:
            return result
    return last_result


def _ask(path, payload, timeout):
    """Send one request, read the whole answer. Raises OSError."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(timeout)
        client.connect(path)
        client.sendall(payload)
        return _recv_all(client, timeout)


def _ask_json(path, payload, timeout):
    if not path or not os.path.exists(path):
        return {sp.STATUS: "error", sp.MESSAGE: "The daemon is not running."}
    try:
        said = _ask(path, payload, timeout)
        if said.strip() == "OK":        # a daemon that is still the older version
            return {sp.STATUS: "success", sp.MESSAGE: "The daemon has taken the request."}
        answer = json.loads(said)
        return answer if isinstance(answer, dict) else {sp.STATUS: "error", sp.MESSAGE: str(answer)}
    except socket.timeout:
        return {sp.STATUS: "error", sp.MESSAGE: f"The daemon did not answer within {timeout} seconds."}
    except (OSError, ValueError) as e:
        return {sp.STATUS: "error", sp.MESSAGE: f"The daemon did not answer ({e})."}


def request_preview(job_key, resync=False, timeout=4900):
    """What is missing on either side of a job, and what a resync would do. May take long: both sides are listed."""
    return _ask_json(get_status_socket_path(), f"PREVIEW{'-RESYNC' if resync else ''} {job_key}".encode(), timeout)


def request_pause(until=None, timeout=10):
    """No job starts by itself any more: until that time (ISO, local), or until request_resume."""
    return _ask_json(get_status_socket_path(), f"PAUSE {until or ''}".strip().encode(), timeout)


def request_resume(timeout=10):
    return _ask_json(get_status_socket_path(), b"RESUME", timeout)


def request_run(job_key, force_bisync=False, resync=False, approved=None, looked=None, mode=None, unlock=None, timeout=10):
    """Ask for a run. Returns {status: success|error, message: what happens now, in words}."""
    return _ask_json(get_add_sync_socket_path(), json.dumps({
        "job_key": job_key, "force_bisync": force_bisync, "resync": resync, "approved": approved, "looked": looked, "mode": mode, "unlock": unlock,
        "explain": True,
    }).encode(), timeout)


def request_stop_run(job_key, timeout=10):
    """End the run of this job that is going on; the daemon goes on. Answer as request_run."""
    return _ask_json(get_add_sync_socket_path(), json.dumps({"job_key": job_key, "stop_run": True, "explain": True}).encode(), timeout)


def request_add_sync(job_key, force_bisync=False, resync=False, timeout=10):
    """Add one job to daemon sync queue. Returns 'OK' or error string."""
    answer = request_run(job_key, force_bisync, resync, timeout=timeout)
    return "OK" if answer.get(sp.STATUS) == "success" else answer.get(sp.MESSAGE) or "No response"
