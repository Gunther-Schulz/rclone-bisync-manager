# Does it install and run elsewhere? 2026-12-27, commit 1dd26d4

`run.sh` installs the program in a container as the README says (distro packages, an environment with
`--system-site-packages`, pip) and runs `inside.sh` as an ordinary user without network: start, first and second
sync, daemon start, sync, stop, tray. Made-up folders, remote of type alias. Unit tests: 189 pass on Python 3.10, 3.11, 3.13 and 3.14.

| Distro | Python | rclone of the distro | Command line and daemon | Tray starts |
|---|---|---|---|---|
| Arch | 3.14 | 1.76.1 | works | yes |
| Fedora 45 | 3.15 | 1.76.1 | works | yes |
| openSUSE Leap 16.1 | 3.13 | 1.75.1 | works | yes |
| Ubuntu 26.10 | 3.14 | 1.69.3 | works | yes |
| Debian 13 | 3.13 | 1.60.1, too old | says so; works with a newer rclone | yes |
| Debian 12 | 3.11 | 1.60.1, too old | says so; works with a newer rclone | yes |
| Ubuntu 24.04 LTS | 3.12 | 1.60.1, too old | says so; works with a newer rclone | yes |
| Ubuntu 22.04 LTS | 3.10 | 1.53.3, too old | says so; works with a newer rclone | yes |
| openSUSE Tumbleweed | | | **not tried:** its package server was out of step with itself that afternoon | |

*Newer rclone*: 1.76.1 from rclone.org put in place of the distro's.

**Not shown this way**
- What the tray looks like and whether its menu works: it ran for 12 seconds on a screen without a panel (Xvfb).
- Desktop notifications, systemd user service, start at login, the config editor.
- Real cloud remotes, ARM, distros with musl (Alpine) and immutable ones (Silverblue), and the package in the AUR.
- `pip install` from PyPI: the package is not there before the release, so it was installed from the source folder.
