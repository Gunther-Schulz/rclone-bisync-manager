"""No test reaches the desktop, or the state and logs of an installed rclone-bisync-manager."""

import os

import pytest

from rclone_bisync_manager import runtime_paths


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
    monkeypatch.delenv("DBUS_SESSION_BUS_ADDRESS", raising=False)
