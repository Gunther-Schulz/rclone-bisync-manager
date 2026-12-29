"""No test reaches the desktop, or the state and logs of an installed rclone-bisync-manager."""

import os
import socket
import tempfile

# Before anything of the program is imported: it reads this once, at the import.
os.environ["XDG_RUNTIME_DIR"] = tempfile.mkdtemp(prefix="rbm-unit-")
os.environ.pop("RCLONE_BISYNC_MANAGER_RUNTIME_DIR", None)

import pytest  # noqa: E402

from rclone_bisync_manager import runtime_paths  # noqa: E402

FOREIGN = []
REAL = socket.socket


def refuse_foreign(address):
    """Only sockets below pytest's own folders. AF_INET is not used by the program at all."""
    path = os.path.realpath(os.fsdecode(address)) if isinstance(address, (str, bytes)) else str(address)
    if not any(part.startswith(("pytest-", "rbm-unit-")) for part in path.split(os.sep)):
        FOREIGN.append(path)
        raise AssertionError(f"a test reached for a socket outside its folder: {path}")


class Socket(socket.socket):
    def connect(self, address):
        refuse_foreign(address)
        return super().connect(address)

    def bind(self, address):
        refuse_foreign(address)
        return super().bind(address)


@pytest.fixture(autouse=True)
def _away_from_the_real_thing(tmp_path_factory, monkeypatch):
    home = tmp_path_factory.mktemp("home")
    stub = home / "bin" / "notify-send"
    stub.parent.mkdir()
    stub.write_text("#!/bin/sh\nexit 0\n")
    stub.chmod(0o755)
    monkeypatch.setenv("PATH", f"{stub.parent}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("HOME", str(home))
    for name in ("XDG_STATE_HOME", "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_RUNTIME_DIR"):
        monkeypatch.setenv(name, str(home / name.lower()))
    # Read once at the import, so the environment alone does not keep a test from the sockets of a running program.
    (home / "xdg_runtime_dir").mkdir(mode=0o700)
    monkeypatch.setattr(runtime_paths, "_runtime_base", home / "xdg_runtime_dir")
    monkeypatch.delenv("RCLONE_BISYNC_MANAGER_RUNTIME_DIR", raising=False)
    monkeypatch.setattr(socket, "socket", Socket)
    monkeypatch.delenv("DBUS_SESSION_BUS_ADDRESS", raising=False)
    FOREIGN.clear()
    yield
    assert not FOREIGN, f"a test reached for a socket outside its folder: {FOREIGN}"     # also where the program caught the refusal


def pytest_unconfigure():
    import shutil
    shutil.rmtree(os.environ["XDG_RUNTIME_DIR"], ignore_errors=True)
