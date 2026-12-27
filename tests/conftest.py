"""No test reaches the desktop, or the state and logs of an installed rclone-bisync-manager."""

import os

import pytest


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
    monkeypatch.delenv("DBUS_SESSION_BUS_ADDRESS", raising=False)
