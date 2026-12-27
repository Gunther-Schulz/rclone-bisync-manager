"""The line to the open window: a second start brings it to the front, and the daemon hands it what the user must
know, so that the notification gets a button. No toolkit in here: the daemon uses it too."""

import fcntl
import json
import os
import socket
import threading
import time

from rclone_bisync_manager.runtime_paths import get_window_socket_path


def send(message, timeout=2.0):
    """Hand a message to the window. False if there is none, or if it does not take it."""
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect(get_window_socket_path())
            s.sendall(json.dumps(message).encode() + b"\n")
            return s.recv(10) == b"OK"
    except (OSError, ValueError):
        return False


def tell(title, body, job=None):
    return send({"tell": {"title": title, "body": body, "job": job}})


class Line:
    """Held by the one window of this user. `take` is called in a thread with each message, and answers
    whether it was dealt with."""

    def __init__(self, take):
        self.take = take
        self.lock = None
        self.server = None

    def open(self):
        """False if another window holds the line."""
        path = get_window_socket_path()
        self.lock = open(path + ".lock", "w")
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.lock.close()
            return False
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(path)
        os.chmod(path, 0o600)
        self.server.listen(8)
        threading.Thread(target=self._serve, daemon=True).start()
        return True

    def _serve(self):
        while True:
            try:
                client, _ = self.server.accept()
            except OSError:
                return      # closed
            threading.Thread(target=self._answer, args=(client,), daemon=True).start()

    def _answer(self, client):
        with client:
            try:
                client.settimeout(2)
                with client.makefile("rb") as f:
                    message = json.loads(f.readline(1_000_000))
                client.sendall(b"OK" if isinstance(message, dict) and self.take(message) else b"NO")
            except (OSError, ValueError):
                pass

    def close(self):
        if self.server:
            self.server.close()
            try:
                os.unlink(get_window_socket_path())
            except OSError:
                pass


def show_the_open_one(job=None, token=None, patience=5.0):
    """For the second start: the first may be starting itself."""
    end = time.monotonic() + patience
    while not send({"show": job, "token": token}):
        if time.monotonic() > end:
            return False
        time.sleep(0.2)
    return True
