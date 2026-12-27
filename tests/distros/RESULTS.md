# Does it install and run elsewhere? 2026-12-27, the version with the Qt window

`run.sh` installs the program in a container as the README says (an environment of its own, `pip install` with `[tray]`,
the packages the README names; on Arch the distro's PySide6) and runs `inside.sh` as an ordinary user without network:
start, first and second sync, daemon start, sync, stop, window. Made-up folders, remote of type alias.

| Distro | Python | rclone of the distro | Command line and daemon | Window opens |
|---|---|---|---|---|
| Arch | 3.14 | 1.76.1 | works | yes |
| Fedora 45 | 3.15 | 1.76.1 | works | yes |
| openSUSE Leap 16.1 | 3.13 | 1.75.1 | works | yes |
| openSUSE Tumbleweed | 3.13 | 1.76.1 | works | yes |
| Ubuntu 26.10 | 3.14 | 1.69.3 | works | yes |
| Debian 13 | 3.13 | 1.60.1, too old | says so | yes |
| Debian 12 | 3.11 | 1.60.1, too old | says so | yes |
| Ubuntu 24.04 LTS | 3.12 | 1.60.1, too old | says so | yes |
| Ubuntu 22.04 LTS | 3.10 | 1.53.3, too old | says so | yes |

With a newer rclone (1.76.1 from rclone.org) the last four worked in the run before this one (commit 1dd26d4); the sync
code has changed since, and this was not repeated.

**Not shown this way**
- What the window looks like: it was on a screen without a desktop (Xvfb, X11). `tests/tray` has it in GNOME on Wayland. KDE and other desktops were not tried.
- Which libraries a real desktop lacks: the container got what a desktop usually has, see `run.sh`.
- Desktop notifications, systemd user service, start at login.
- Real cloud remotes, ARM, distros with musl (Alpine) and immutable ones (Silverblue), and the package in the AUR.
- `pip install` from PyPI: the package is not there before the release, so it was installed from the source folder.
