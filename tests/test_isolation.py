"""The unit tests must not reach a running program of the user: its sockets start real syncs and show real notifications."""

import conftest
import pytest

from rclone_bisync_manager import runtime_paths, tray_link


def test_every_socket_is_in_the_folder_of_the_test():
    for path in (runtime_paths.get_status_socket_path(), runtime_paths.get_add_sync_socket_path(),
                 runtime_paths.get_window_socket_path(), runtime_paths.get_lock_file_path()):
        conftest.refuse_foreign(path)


@pytest.mark.parametrize("name", ["get_status_socket_path", "get_add_sync_socket_path", "get_window_socket_path"])
def test_a_socket_elsewhere_is_refused(name, monkeypatch):
    monkeypatch.setattr(runtime_paths, "_runtime_base", runtime_paths.Path("/run/user/none"))
    with pytest.raises(AssertionError):
        conftest.refuse_foreign(getattr(runtime_paths, name)())
    monkeypatch.setattr(tray_link, "get_window_socket_path", getattr(runtime_paths, name))
    with pytest.raises(AssertionError):
        tray_link.tell("t", "b")
    conftest.FOREIGN.clear()
