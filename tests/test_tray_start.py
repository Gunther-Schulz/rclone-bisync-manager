"""What the window program says where Qt cannot start. Qt itself ends the process and names one package, also when that is there."""

import ctypes

import pytest

from rclone_bisync_manager import system_tray


def missing(monkeypatch, name):
    def load(path, *_a, **_k):
        raise OSError(f"{name}: cannot open shared object file: No such file or directory")
    monkeypatch.setattr(ctypes, "CDLL", load)


def test_a_library_that_is_not_there_is_named(monkeypatch):
    for k in ("WAYLAND_DISPLAY", "QT_QPA_PLATFORM"):
        monkeypatch.delenv(k, raising=False)
    missing(monkeypatch, "libxcb-icccm.so.4")
    said = system_tray.not_startable("/some/libqxcb.so")
    assert "libxcb-icccm.so.4" in said and "libxcb-icccm4" in said and "PySide6" not in said


@pytest.mark.parametrize("name,value", [("WAYLAND_DISPLAY", "wayland-0"), ("QT_QPA_PLATFORM", "offscreen")])
def test_where_qt_does_not_need_it_nothing_is_said(monkeypatch, name, value):
    for k in ("WAYLAND_DISPLAY", "QT_QPA_PLATFORM"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv(name, value)
    missing(monkeypatch, "libxcb-icccm.so.4")
    assert system_tray.not_startable("/some/libqxcb.so") is None


def test_an_import_that_fails_over_a_library_does_not_send_for_pyside():
    said = system_tray.no_window(ImportError("libEGL.so.1: cannot open shared object file: No such file or directory"))
    assert "libEGL.so.1" in said and "libegl1" in said and "needs PySide6" not in said
    assert "needs PySide6" in system_tray.no_window(ModuleNotFoundError("No module named 'PySide6'"))
