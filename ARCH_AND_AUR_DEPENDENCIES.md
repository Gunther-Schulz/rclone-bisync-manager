# AUR / Arch package dependencies

Reference for PKGBUILD: use these Arch native packages instead of PyPI wheels so installs use repo builds (e.g. for Python 3.12/3.13 that Arch ships).

**Python path:** The PKGBUILD does not hardcode `site-packages` or a Python version. It uses `python -m build` and `python -m installer --destdir="$pkgdir"` per [Arch Wiki Python package guidelines](https://wiki.archlinux.org/title/Python_package_guidelines#Using_site-packages), so the install path follows the build system’s default Python (works with 3.12, 3.13, etc.).

All package names were checked with `pacman -Ss` / Arch package database. Repo = **extra** unless noted.

## Runtime (from pyproject.toml)

| PyPI / project name | Arch package      | Repo  | Notes |
|---------------------|-------------------|-------|--------|
| croniter            | python-croniter-git | AUR   | Use AUR package `python-croniter-git` |
| pydantic            | python-pydantic  | extra | Pulls in python-pydantic-core |
| python_daemon       | python-daemon    | extra | |
| PyYAML              | python-yaml      | extra | Provides python-pyyaml |
| psutil              | python-psutil   | extra | |
| PySide6 (window)    | pyside6         | extra | with qt6-svg for the icon |

## Build (make deps for PKGBUILD)

| PyPI / usage      | Arch package        | Repo  |
|-------------------|---------------------|-------|
| setuptools, wheel | python-setuptools   | extra |
|                   | python-wheel        | extra |
| build             | python-build        | extra |
| installer         | python-installer    | extra |

## Window and tray icon

Qt 6 through PySide6. Qt brings the tray icon itself (StatusNotifierItem); no GTK and no libappindicator any more.

| Purpose           | Arch package    | Repo  | Notes |
|-------------------|-----------------|-------|--------|
| Window and icon   | pyside6         | extra | Qt for Python |
| Drawing the icon  | qt6-svg         | extra | |
| Wayland           | qt6-wayland     | extra | without it the window runs through XWayland |
| Notifications     | libnotify       | extra | `notify-send`, used by the daemon too |
| Open files        | xdg-utils       | extra | `xdg-open` |

## Other

| Purpose        | Arch package | Repo  | Notes |
|----------------|--------------|-------|--------|
| Sync backend   | rclone       | extra | Required |
| CPU limiting  | cpulimit     | AUR   | Optional |

## Example PKGBUILD dependency arrays

```bash
depends=(
  'python'
  'python-croniter-git'
  'python-daemon'
  'python-psutil'
  'python-pydantic'
  'python-yaml'
  'rclone'
)
makedepends=(
  'python-build'
  'python-installer'
  'python-setuptools'
  'python-wheel'
)
optdepends=(
  'cpulimit: limit CPU usage of rclone processes'
  'pyside6: window and tray icon'
  'qt6-svg: window and tray icon'
  'qt6-wayland: window and tray icon on Wayland'
  'libnotify: notifications'
  'xdg-utils: open folders and the config file'
)
```

Use `pacman -Ss <name>` to confirm package names on your mirror. Install croniter from AUR: `yay -S python-croniter-git` or `paru -S python-croniter-git`.
