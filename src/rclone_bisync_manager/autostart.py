"""Start at login: the desktop starts what lies in ~/.config/autostart. The window starts the daemon."""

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
