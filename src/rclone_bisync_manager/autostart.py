"""Start at login: the desktop starts what lies in ~/.config/autostart. The window starts the daemon."""

import glob
import os

NAME = "rclone-bisync-manager-tray.desktop"


def path():
    return os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "autostart", NAME)


def is_on():
    try:
        with open(path(), encoding="utf-8", errors="replace") as f:
            lines = [line.strip().replace(" ", "").lower() for line in f]
    except OSError:
        return False
    return "hidden=true" not in lines and "x-gnome-autostart-enabled=false" not in lines


def daemon_is_a_service():
    """Is the daemon itself started at login, by systemd?"""
    place = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "systemd", "user")
    return bool(glob.glob(os.path.join(glob.escape(place), "*.wants", "rclone-bisync-manager.service")))


def _declined():
    from rclone_bisync_manager.config import get_state_dir
    return os.path.join(get_state_dir(), "not-at-login")


def to_ask():
    """Nothing starts it at login, and nobody has said that this is meant so."""
    return not (is_on() or daemon_is_a_service() or os.path.exists(_declined()))


def decline():
    os.makedirs(os.path.dirname(_declined()), exist_ok=True)
    open(_declined(), "w").close()


def _quoted(word):
    """By the rules of desktop files."""
    for sign in ("\\", '"', "`", "$"):
        word = word.replace(sign, "\\" + sign)
    return '"' + word.replace("\\", "\\\\").replace("%", "%%") + '"'


def switch(on, command, config=None):
    if not on:
        try:
            os.unlink(path())
        except FileNotFoundError:
            pass
        return
    os.makedirs(os.path.dirname(path()), exist_ok=True)
    words = [command, "--background"] + (["--config", config] if config else [])
    with open(path() + ".part", "w", encoding="utf-8") as f:
        f.write("[Desktop Entry]\nType=Application\nName=Rclone Bisync Manager\nComment=Syncs your folders in the background\n"
                f"Exec={' '.join(map(_quoted, words))}\nIcon=rclone-bisync-manager\nTerminal=false\n")
    os.replace(path() + ".part", path())
