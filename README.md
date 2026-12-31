![RClone BiSync Manager](https://raw.githubusercontent.com/Gunther-Schulz/rclone-bisync-manager/main/desktop/rclone-bisync-manager.svg)

# RClone BiSync Manager

A daemon-based manager for automated, bidirectional file sync using [rclone bisync](https://rclone.org/commands/rclone_bisync/). Configure multiple jobs with cron schedules, global and per-job rclone options, and optional system-tray control.

**Note:** Beta — suitable for production use with backups; please report bugs. See [Disclaimer](#rclone-bisync-manager) below.

**Disclaimer:** Use at your own risk. Data loss is possible with any sync application—misconfiguration, bugs, or conflicts can affect your files. The risk is reduced because the actual sync is performed by [rclone](https://rclone.org/), which is mature and widely used; this app only schedules and invokes rclone. Still, keep backups of important data and test with non-critical paths first.

**Written with AI:** All of this program's code, from the first version in 2024 on, was written by AI (today Claude Code, earlier Cursor), directed by the maintainer. Because it handles your files, changes to the syncing are tried with the real rclone on made-up files, including lost drives, interrupted runs and conflicts. What was tried, and what was not: see [the table below](#what-it-was-tried-with).

**Version:** The app version is defined in `pyproject.toml` (single source of truth). Check it with `rclone-bisync-manager --version` or `pip show rclone-bisync-manager`. GitHub releases are tagged (e.g. `v0.1.0`).

---

## Contents

- [Features](#features)
- [What it was tried with](#what-it-was-tried-with)
- [Requirements](#requirements)
- [Installation](#installation)
- [Setting up rclone (fresh system)](#setting-up-rclone-fresh-system)
- [Quick start](#quick-start)
- [Configuration](#configuration)
- [Setting up a sync target](#setting-up-a-sync-target)
- [Usage (CLI)](#usage-cli)
- [System tray](#system-tray)
- [Paths and environment](#paths-and-environment)
- [Desktop integration](#desktop-integration)
- [Systemd service](#systemd-service)
- [Error handling and logging](#error-handling-and-logging)
- [Status server](#status-server)
- [Development](#development)
- [License](#license)

---

## Features

- **Daemon** – Runs in the background; schedules and runs sync jobs with cron-style timing.
- **Multiple jobs** – Each job has its own local path, remote, schedule, and optional overrides.
- **Cron schedules** – Use standard cron expressions (e.g. `*/30 * * * *` for every 30 minutes).
- **Global and per-job options** – Shared `rclone_options`, `bisync_options`, `resync_options`; override per job (most specific wins).
- **Missed jobs** – Optional run of missed jobs on daemon start; optional initial sync on startup.
- **CPU limit** – Optional cap on CPU usage for sync processes.
- **Filter rules** – Optional filter file (rclone `--filters-file` format). Any change to your filtering — the file, the `exclude`/`include` options, or a file that `exclude_from` and the like name — forces a resync of the affected jobs first, so newly-excluded files are never mistaken for deletions.
- **Access check** – Opt-in: set `check_access` and sync only runs when the `RCLONE_TEST` marker exists on both sides.
- **System tray** – Optional tray app: a window with the state of each job and what to do where one stands still, and an icon with the state at a glance.
- **Status server** – Unix socket used by tray and `daemon status` for live daemon and job status.

---

## Upgrading — behavior changes

If you ran an earlier version, four things changed on purpose:

- **Your filter file must be rewritten as an rclone filters file.** It is now passed as
  `--filters-file` instead of `--exclude-from`, so every rule needs a `-` (exclude) or `+`
  (include) prefix. The daemon refuses to start otherwise and tells you which lines to fix.

  ```diff
  - *.tmp          # old: bare pattern (--exclude-from)
  + - *.tmp        # new: an exclude rule (--filters-file)
  ```

  This buys a real guard: rclone hashes the filters file and **aborts** rather than sync if it
  changed without a resync. Under `--exclude-from` it tracked nothing, so editing your filters
  silently deleted the newly-excluded files on the other side. (rclone writes a `.md5` file next
  to your filters file — that's expected.)

- **The `RCLONE_TEST` marker file is no longer required by default.** It is now opt-in via
  `check_access` (matching rclone's own default). If you relied on the marker as a guard against
  syncing an unmounted drive, **add `check_access: null` to `rclone_options`** to keep it; your
  existing marker files are still valid. Deletions remain guarded by `max_delete` either way.
- **Adding a job no longer starts syncing it immediately.** A never-synced job is scheduled at its
  next cron time instead of being treated as a "missed" run. To start a new job's first (full,
  expensive) resync on purpose, set `run_initial_sync_on_startup: true`, or run
  `rclone-bisync-manager sync <job>`.
- **`dry_run` now actually works.** It was silently ignored — both globally and per job. If you
  have `dry_run: true` sitting in a config somewhere, that job will now genuinely dry-run rather
  than sync for real.

---

## What it was tried with

Trials on made-up files with rclone 1.76.1 (`tests/trials/`): first sync, changes and deletions on both sides, conflicts, resync, runs that were cut off, a side that is away.

| | Tried | Not tried |
|---|---|---|
| **Remote** | a local folder (alias), SFTP, WebDAV, S3, and crypt on a local folder, on S3 and on WebDAV; all servers were rclone's own, on the same computer. Most cases ran on the local folder; the others got the eight usual ones (`...-on-...` in `tests/trials/trials.py`) | the real servers of any provider: Google Drive, OneDrive, Dropbox, Nextcloud, AWS and all others |
| **Login run out** | *Log in again…* with a made-up login server | with a real provider |
| **Size** | 100,000 small files in a first sync | very large files, slow or metered lines |
| **System** | installed and synced in containers: Arch, Fedora 45, openSUSE Leap 16.1 and Tumbleweed, Ubuntu 26.10; with a newer rclone also Debian 12 and 13, Ubuntu 22.04 and 24.04 (all with an earlier state of this program) | ARM, Alpine, Silverblue; macOS and Windows |
| **Desktop** | the window and the icon in GNOME on Wayland (the icon needs an extension there) and in KDE Plasma 6 on Wayland; both hidden, in containers | other desktops; suspend, logout and restart of the computer |

Known weak spots are under [What it does not protect you from](#what-it-does-not-protect-you-from). Two that came up with these storages:

- **Crypt has no checksums**, and WebDAV with `vendor = other` has no file times. With both together a change that leaves the size as it was is not seen.
- **A server that does not answer in the middle of a run** is tried again by rclone for many minutes, and the job stands still for that long. The window then says since when, and after five to nine minutes there is one notification, which is taken back when the server can be reached again (with notify-send 0.8 or newer). `low_level_retries` in `rclone_options` makes the wait shorter.

**Do you use it with something in the right column?** Please [open an issue](https://github.com/Gunther-Schulz/rclone-bisync-manager/issues) and say what you use, your rclone version, and whether it works; that helps as much as a bug report.

---

## Requirements

- **Python** 3.10 or higher  
- **rclone** – Installed and configured (remotes set up via `rclone config`)  
- **Tray (optional)** – For the window and the icon: PySide6 (Qt 6) and libnotify (see [ARCH_AND_AUR_DEPENDENCIES.md](ARCH_AND_AUR_DEPENDENCIES.md) for Arch packages).

---

## Installation

### Arch Linux (AUR)

```bash
yay -S rclone-bisync-manager-git
```

### Other Linux

It needs **Python 3.10** and **rclone 1.66** or newer. Debian 12 and 13 and Ubuntu 22.04 and 24.04 ship an older rclone; there, install it [from rclone.org](https://rclone.org/install/). `rclone version` shows what you have.

**First the packages of your distro** that it needs, most of them for the window:

| Distro | Command |
|---|---|
| Debian, Ubuntu | `sudo apt install python3-venv libxcb-cursor0 libxcb-icccm4 libxcb-keysyms1 libxkbcommon-x11-0 libegl1 libnotify-bin xdg-utils` |
| Fedora | `sudo dnf install xcb-util-cursor xcb-util-wm xcb-util-keysyms libnotify xdg-utils` |
| openSUSE Leap 16 | `sudo zypper install python313 libxcb-cursor0 libxcb-icccm4 libxcb-keysyms1 libgthread-2_0-0 libnotify-tools xdg-utils` (and write `python3.13` in the first line below) |

**Then the program**, into an environment of its own (most distros refuse `pip install` outside one):

```bash
python3 -m venv ~/.local/share/rclone-bisync-manager-venv &&
~/.local/share/rclone-bisync-manager-venv/bin/pip install "rclone-bisync-manager[tray]" &&
mkdir -p ~/.local/bin &&
ln -sf ~/.local/share/rclone-bisync-manager-venv/bin/rclone-bisync-manager* ~/.local/bin/
```

**Log out and in once**, so that your terminal finds the new commands (Ubuntu and Debian look into `~/.local/bin` only if it was there at the login). Then start it with `rclone-bisync-manager-tray`; see [System tray](#system-tray) and [Desktop integration](#desktop-integration).

Nothing has to be compiled. Leave out `[tray]` for the daemon and the command line alone, on a server for example; the window and the tray icon need PySide6 (Qt), about 250 MB. `tests/distros/` holds the trials behind this section.

---

## Setting up rclone (fresh system)

The manager runs **rclone** for you; you only need rclone installed and at least one **remote** configured. This section is a short checklist for a fresh system. For backend-specific setup (OAuth, tokens, etc.), see the [rclone documentation](https://rclone.org/docs/).

### 1. Install rclone

- **Linux:** Use your distro package (e.g. `pacman -S rclone`, `dnf install rclone`) or, where that is older than 1.66 (Debian, Ubuntu LTS), the [official install script](https://rclone.org/install/).
- **Verify:** `rclone version`

### 2. Create a remote

- Run: `rclone config`
- Choose **n** (new remote), give it a **name** (e.g. `gdrive`, `mydrive`). This name is what you put in `rclone_remote` in the manager config.
- Choose the **backend** (Google Drive, S3, SFTP, local, etc.) and follow the prompts (OAuth, keys, paths — see [rclone backends](https://rclone.org/overview/) for your provider).
- When done, **q** to quit.

### 3. Where rclone stores config

- **Default:** `~/.config/rclone/rclone.conf` (or `$XDG_CONFIG_HOME/rclone/rclone.conf` if set).
- The manager runs rclone as the same user, so it uses this file automatically. You can override with the `RCLONE_CONFIG` environment variable if needed.

### 4. Verify the remote

```bash
rclone listremotes
```

You should see your remote name. Optionally list the root (or the path you will use) to confirm it’s writable:

```bash
rclone lsd myremote:
rclone lsd myremote:path/to/folder
```

### 5. Optional: security and env vars

- **Encrypted config:** rclone supports [config encryption](https://rclone.org/docs/#config-file); set a password when prompted in `rclone config` or use `RCLONE_CONFIG_PASS` for headless use.
- **Secrets in env:** Some backends allow passing credentials via environment variables instead of the config file; see the backend’s docs on [rclone.org](https://rclone.org/).

Once at least one remote exists, continue with [Quick start](#quick-start) and [Setting up a sync target](#setting-up-a-sync-target).

---

## Quick start

**With the window:** open "Rclone Bisync Manager" (after an installation with pip: `rclone-bisync-manager-tray` in a terminal). Without a config it offers to write an example: change its folder and remote, set `active: true`, press *Reload config*. A tick at *Start at login* (Program page) keeps the jobs running from then on. The remote itself is set up in a terminal, see [above](#setting-up-rclone-fresh-system).

**By hand:**

1. **Config file** – Create `~/.config/rclone-bisync-manager/config.yaml` (or set `XDG_CONFIG_HOME` / use `--config PATH`). The example is [`examples/config.yaml.example`](examples/config.yaml.example); the AUR package has it in `/usr/share/doc/rclone-bisync-manager-git/`. Only for the first setup: do not copy it over a config you have.
2. **Minimal config** – Set `local_base_path`, define at least one job in `sync_jobs` with `local`, `rclone_remote`, `remote`, and `schedule`. See [Configuration](#configuration) and `examples/config.yaml.example`.
3. **Rclone remote** – Ensure the remote exists (`rclone listremotes`) and the remote path is writable.
4. **Run** – Start the daemon: `rclone-bisync-manager daemon start`, or run the tray: `rclone-bisync-manager-tray` (it will start the daemon if needed).

**What you delete on one side is deleted on the other at the next run, and this program keeps no copy of it.** Your cloud may have a trash of its own; a server of your own mostly has none. With `max_delete: 5` in `rclone_options`, as in the example, you are asked first when more than 5 % of a job's files are gone; without that line rclone's own limit counts, 50 %.

That's all you need. If you want the stricter marker-file check on top, see [Setting up a sync target](#setting-up-a-sync-target).

---

## Configuration

### Config file location

- **Default:** `$XDG_CONFIG_HOME/rclone-bisync-manager/config.yaml` (if `XDG_CONFIG_HOME` is unset, `~/.config/...` is used).
- **Override:** `--config PATH` with `sync`, `daemon start` and the tray. A daemon that is already running keeps its own file: commands for it are refused where the two differ, and the window shows the daemon's.
- Empty or unset `XDG_CONFIG_HOME` is treated as “use default”; see [Paths and environment](#paths-and-environment).

### Structure overview

| Section | Purpose |
|--------|---------|
| **Global** | `local_base_path`, `exclusion_rules_file`, `max_cpu_usage_percent`, `redirect_rclone_log_output`, `run_missed_jobs`, `run_initial_sync_on_startup`, `dry_run`, `log_file_path`, `log_rotation_max_mb`, `log_rotation_backup_count` |
| **sync_jobs** | One entry per job: `local`, `rclone_remote`, `remote`, `schedule`, `active`, `dry_run`, `force_resync`, `force_operation`, `rclone_options`, `bisync_options`, `resync_options` |
| **rclone_options** | Applied to all jobs; can be overridden per job |
| **bisync_options** | Bisync-specific; can be overridden per job |
| **resync_options** | Resync-specific; can be overridden per job |

### Global options

| Option | Description |
|--------|-------------|
| `local_base_path` | Base directory for all local sync paths (required). |
| `exclusion_rules_file` | Optional path to an rclone **filters file**. Every rule must start with `-` (exclude) or `+` (include) — e.g. `- *.tmp`. Passed to rclone as `--filters-file`. If it changes, the affected jobs resync before syncing again. If it is missing or cannot be read, no job runs until it is back, and you are told. |
| `max_cpu_usage_percent` | CPU limit for sync (0–100). Requires cpulimit; ignored if not installed. 100 means no limit (cpulimit is not used at all). Default: 100. |
| `redirect_rclone_log_output` | Write rclone's output to `rclone.log`, next to the daemon log. It is deliberately a separate file: rclone holds its log open for the whole run, so sharing the daemon's rotating log meant rotation renamed the file out from under it. Rotated at 50 MB between runs. Default: false. |
| `run_missed_jobs` | On daemon start, run jobs whose scheduled time passed while the daemon was stopped. A job that has never synced has not "missed" anything and is not included — it is simply scheduled at its next cron time. Default: false. |
| `run_initial_sync_on_startup` | Sync every active job once when the daemon starts. This is how you deliberately kick off a new job's first (full, expensive) resync. Default: false. |
| `dry_run` | Global dry run (no actual changes). Default: false. |
| `log_file_path` | Daemon log file path. Default: under `$XDG_STATE_HOME/rclone-bisync-manager/logs/` (e.g. `~/.local/state/...` if unset). |
| `log_rotation_max_mb` | Max log size in MB before rotation. Omit or leave empty for default (5). |
| `log_rotation_backup_count` | Number of rotated log files to keep. Omit or empty for default (5). |

### sync_jobs

Each job is a key (e.g. `documents`) with:

| Field | Description |
|-------|-------------|
| `local` | Local path relative to `local_base_path`. |
| `rclone_remote` | Name of the rclone remote. |
| `remote` | Path on the remote. |
| `schedule` | Cron expression (e.g. `0 * * * *` = hourly). |
| `active` | If true, job is scheduled. Default: true. |
| `dry_run` | Job-level dry run. Default: false. |
| `force_resync` | Does nothing in the config, and reading the config says so. For a resync use *More → Resync…* in the window or `sync JOB --resync`. |
| `force_operation` | Does nothing in the config, and reading the config says so. `sync JOB --force-bisync` passes `--force` for a single run, which **disables rclone's `--max-delete` safety check** — deletions become unlimited. It does **not** repair a job that needs a resync. |
| `rclone_options` | Job-specific rclone options (override global). |
| `bisync_options` | Job-specific bisync options. |
| `resync_options` | Job-specific resync options. |

**Option precedence** — most specific wins:

```
rclone_options (global)  <  bisync_options/resync_options (global)
                         <  rclone_options (job)
                         <  bisync_options/resync_options (job)
```

---

## Safety: what stops a bad sync from deleting your files

Bisync propagates deletions in *both* directions, so it is worth knowing exactly what guards you.

| Guard | Default | What it does |
|-------|---------|--------------|
| `max_delete` | **50** (rclone's default) | **From which share of deleted files on you are asked first.** A percentage, not a number of files: with `max_delete: 5`, more than 5 % gone on either side stops the run before anything is changed, and the window shows the files and asks. In a small folder one file can be more than that, and a renamed file counts as a deleted one. This is also what saves you when a drive fails to mount and a folder suddenly looks empty. |
| `check_access` | off | Requires an `RCLONE_TEST` marker on both sides before syncing. A second, stricter layer — see [Setting up a sync target](#setting-up-a-sync-target). |
| Filter-change resync | always on | Changing what you filter (the filters file, or any `exclude`/`include`/`min-size`/`max-age` option) makes previously-synced files drop out of rclone's listings — which bisync would read as deletions and propagate. Affected jobs are forced to resync first. |
| `--force-bisync` | off | **Turns `max_delete` OFF.** Deletions become unlimited. Only use it when you have decided that a large deletion is correct. |
| The lock of a run that was cut off | always on | rclone leaves its lock file when it is killed. It is cleared by itself only if it belongs to an rclone that the manager started on this computer and that has ended for certain (process gone, or the computer started anew). An rclone that still works is waited for. In every other case the job stands still and the window offers "Clear the lock and run…". |
| Resync only on rclone's word | always on | A bisync that aborts with exit 7 is resynced only if rclone says `Must run --resync to recover`. Missing prior listings count as needing one too (under `--resilient` rclone calls them retryable, but no bisync can recreate them — changing a job's `remote` or `local` causes this). If rclone says the error is `retryable without --resync` (e.g. a dropped listing call), the next run simply retries the bisync; three such aborts in a row raise a desktop notification; where the other side was not to be reached, it comes after the tries that go by themselves (5, 15 and 60 minutes) have failed too. If it says neither, nothing is resynced and you get a desktop notification. |
| Resync keeps the newer file | `resync_mode: newer` | A resync keeps one version of every file that differs. Plain `--resync` means `--resync-mode path1` — the **remote** — which replaces local edits not yet uploaded with older remote copies. Unless a job sets `resync_mode` itself, the newer file wins, **where rclone can compare dates**: if one side keeps no file times (WebDAV with `vendor = other`) or `compare` leaves `modtime` out, rclone ignores the mode and the remote's version stays. The window says which case it is and lets you choose the side. Where the remote keeps no file times, a resync that nobody asked for does not start while files differ: the job waits until you choose in the window, or set `resync_mode` to `path1` (the remote wins) or `path2` (this computer wins) in its `resync_options`. `sync JOB --resync` runs at once and takes the remote's version. So does every resync where the remote keeps file times but `compare` leaves `modtime` out. The replaced version is kept either way. |
| `resilient` | on, unless the config sets it | rclone's option for runs in the background. A run that stops with a less serious error, because a folder is empty or the other side cannot be reached at its start, still stops and changes nothing, but the next run is an ordinary sync. A connection lost in the middle of a copy is not among them, see [below](#what-it-does-not-protect-you-from). Without it rclone asks for a resync, and that brings back files you had deleted since. `resilient: false` in the `bisync_options` switches it off. rclone says its behaviour may change in a future version. |
| `recover` | on, unless the config sets it | rclone's option for a run that was cut off, by switching the computer off for example: the next run goes on from the record of the last good one. Without it such a job may need a resync, and that brings back files you had deleted since. The price: if a file was synced in the run that was cut off and is changed again before the next one, rclone may take it for changed on both sides, so two versions are kept somewhat more often. `recover: false` in the `bisync_options` switches it off. |
| Empty or missing side | always on | A job that had files is not resynced by itself while one side is empty or missing (a drive that is not mounted). It waits and tells you; ask for a resync yourself if the side is meant to be refilled. That a job had files is also known from the list of its runs on the Log page, so it holds after `~/.cache` was emptied. |
| Resync backup | `<local_base_path>/.rclone-bisync-backups/<job>/<timestamp>/` and `.../<timestamp>-remote/` | Every file a resync replaces is kept: local ones are moved to the first folder (`--backup-dir2`), the remote's versions are copied to the second **before** the resync. If that copy fails, the resync does not start. A desktop notification names the files (with `backup_dir1`/`backup_dir2` of your own only the folders). Where a job is `local_base_path` itself, `~/.local/state/rclone-bisync-manager/backups/<job>/` is used. Old backups are never deleted for you. Set `backup_dir2` / `backup_dir1` in a job's `resync_options` to let rclone keep them elsewhere. |

### When you have emptied a folder on purpose

A folder from which *every* file is gone looks the same as a drive that is not mounted, so the manager never carries that over: not by itself, and not after a question either. First make sure that the folder is the right one and its drive is there. Then:

1. Delete the files on the other side yourself, in the file manager or in your cloud's own app.
2. When the first new file is in the folder, choose *More → Resync…* once. The job goes on from there.

If you do not need the job any more, set `active: false` for it in the config file instead.

### A run that was cut off, and rclone's lock

rclone leaves a lock behind when it is killed. After a crash or a power cut the manager clears it by itself, because it can prove that the rclone of then has ended. **In a container that is killed and started again it cannot** (the computer ran on, and from inside nothing tells whether the old container has ended): the job waits, and the window has a button for it. There, set `max_lock: 15m` in `rclone_options`: rclone renews its lock while it works, and one left behind runs out after that time. It is not on by default, because time proves nothing: rclone takes over a lock that has run out also from a run that still goes on, for example one that was frozen, and it goes on less gently from such a run than from a lock the manager has cleared.

### What it does not protect you from

- **Size and age filters** (`max_size`, `min_age` and the like, also `exclude_if_present` with the marker on one side only). A file that crosses the limit on one side counts as deleted for rclone: it can be deleted on the other side, or be overwritten by the other side's version, without a backup. The manager warns about such filters when it reads the config. Filter by name (`exclude`) where you can.
- **A drive that is only partly there.** Fewer missing files than `max_delete` allows are deleted on the other side like any deletion. You get a notification when a run deleted many files; set `max_delete` low (e.g. `5`).
- **A connection lost in the middle of a copy.** The job then says "Needs a resync", also with `resilient`, and a notification tells you. It is not tried again after a few minutes: it waits for its next planned run, which does the resync by itself, or for you, in the window. A resync brings back files you had deleted since the last good run. If the other side cannot be reached when a run begins, nothing was changed and, with `resilient`, no resync is needed: the job is tried again by itself after 5, 15 and 60 minutes.
- **Clouds that keep no file times:** Mega, Seafile, Zoho, 1Fichier, PikPak, Premiumize, Internxt, FileLu, Huawei, QingStor, SugarSync, WebDAV with `vendor = other`, some FTP servers (rclone's list: [Overview](https://rclone.org/overview/#features), column ModTime). A file changed without a change of its size is **not synced, in either direction, and the run still counts as good**; a later change on the other side replaces it. The window says so for such a job. `compare: size,checksum` with `download_hash: null` in `rclone_options` cures it, and downloads every file at every run; if files differ already, the job then stops once and asks which side stays. See [WebDAV](#5-webdav-options-it-needs).
- **Filters in rclone's environment variables** (`RCLONE_MAX_SIZE`, `RCLONE_FILTERS_FILE` and the like). The manager does not read them: it does not warn about them, and a changed one leads to no resync. Put filters into the config.
- **A setting changed and later changed back**: a job's remote, `local_base_path`, `workdir`, or an option like `copy_links`. rclone then goes on from the record it had before the first change. A file that was deleted meanwhile and put back with its old date is deleted again, without a word.
- **Jobs that swap names, or a job pointed at other folders and back, while a drive is not mounted**, and **`~/.cache` emptied while a drive is not mounted, if the list of runs on the Log page (`~/.local/state/rclone-bisync-manager/runs`) does not know the job with these two folders either**: emptied too, or the job was renamed since. The empty folder can then be refilled from the other side, and when the drive comes back its old files overwrite newer ones and new files are deleted.

  In both cases a resync by hand helps, if it is the first run after the change back, or after the drive is back: stop the daemon, make the change or mount the drive, run `rclone-bisync-manager sync JOB --resync`, start the daemon again. It keeps the newer version of every file and brings back what is missing on one side, also files you had deleted since. Better still: change jobs only while all drives are mounted.
- **A file you restore after a run that was cut off**, because the computer was switched off in the middle of it for example. If that run had already deleted the file on the other side, and you get it back there from the trash or a backup, it has its old date again. The next run then takes it for one that is still to be deleted, and deletes it again. So restore such a file only after the next run has ended well, or save it anew, so that it has a new date. (Without `recover` this happens too, though not after every cut.) An `rclone bisync` run by hand that fails midway leads to the same, unless `recover: false` is set.
- **A change on the remote in the moments between the backup and the resync.** The backup holds the version before it.

If a job needs repairing, a resync is almost always the thing you want (*More → Resync…* in the window, or `rclone-bisync-manager sync JOB --resync`) — **not** `--force`.

### rclone_options / bisync_options / resync_options

- **Global** – Apply to all jobs unless overridden.
- **Per job** – Merge with or override global options.
- **Disallowed keys** (reserved by the manager): `resync`, `bisync`, `log-file`. Do not put these in option dicts.
- **Not passed on to rclone**, and the window says so: `delete_excluded` (it deletes files on both sides, past `max_delete`), `compare_dest` (a new file that lies in that folder too is deleted where it was made), `force` (it switches `max_delete` off), `check_sync: only` (it syncs nothing). rclone's variables for the same (`RCLONE_DELETE_EXCLUDED`, `RCLONE_COMPARE_DEST`, `RCLONE_FORCE`, `RCLONE_CHECK_SYNC=only`, `RCLONE_RESYNC`, `RCLONE_RESYNC_MODE`) are kept from it too. `RCLONE_DRY_RUN` makes every job a dry run.
- `resync_mode` belongs into `resync_options`. In `rclone_options` it counts for resyncs only, in `bisync_options` it does nothing.
- Names can be written with `_` or `-` (`max_size`, `max-size`); it is the same option. The same name twice in one block is an error, also for jobs.
- Use `null` for flags that take no value (e.g. `recover: null`). See [rclone documentation](https://rclone.org/flags/).

Example (see `examples/config.yaml.example` for a full file):

```yaml
local_base_path: /mnt/data
sync_jobs:
  docs:
    local: Documents
    rclone_remote: gdrive
    remote: backup/documents
    schedule: "0 * * * *"
rclone_options:
  max_delete: 5         # percent: more than this gone on one side, and you are asked first
  retries_sleep: 30s    # else a file that is still being written leads to a resync
  log_level: INFO
  exclude: ["*.tmp", "*.log"]
bisync_options:
  conflict_resolve: newer
  conflict_loser: num
```

Options that need care:

- **`checksum` in `compare`** reads every file in full at every run, on this computer and mostly on the other side too. Only for small folders that matter. Without it a change that leaves size *and* time as they were is not seen, as with rclone itself.
- **`track_renames` together with `track_renames_strategy: modtime,leaf`: do not.** It takes files for the same if name, size and time (to the second) agree. When folders are moved that each hold, say, a `layer.dbf` of the same size and second, their contents can end up swapped on the other side, without an error.
- **`max_delete_renames_aware` together with `track_renames`** reads every file at every run, like `checksum`. Not for large folders.
- **`exclude`:** what fits a pattern is not synced, and nobody tells you. Lock files of programs (`"~$*"`, `".~lock.*#"`, `"*.dwl"`) belong there: they say "open on that computer", are wrong elsewhere, and count as deletions when they go. Changing the list makes the jobs resync, and a resync brings back what was deleted since the last good run: sync first, then change it.

---

## Setting up a sync target

Before a job can run, the following must be in place.

### 1. Rclone remote

- The job’s `rclone_remote` must match a remote from `rclone listremotes`.
- If you don’t have a remote yet, see [Setting up rclone (fresh system)](#setting-up-rclone-fresh-system).

### 2. Local folder

- Full local path = **`local_base_path`** + **`local`**.
- Example: `local_base_path: /mnt/data` and `local: MySync` → create `/mnt/data/MySync`.

### 3. Marker file (optional, opt-in)

**You can skip this.** Nothing here is needed for a normal setup — bisync already refuses to
run if more than `--max-delete` percent of files would be deleted (50% by default), which is
what protects you if a drive fails to mount or a folder is wiped.

The marker file is a second, stricter layer: rclone's `--check-access` refuses to sync unless
a matching **`RCLONE_TEST`** file is found on *both* sides. It's worth enabling when the local
path is a removable or network mount that could silently appear empty. It is **off by default**,
matching rclone's own default.

To enable it, add `check_access` to `rclone_options` in your config:

```yaml
rclone_options:
  check_access: null # null means "pass the bare --check-access flag"
```

Then create the marker on both sides, or every sync for that job will fail. The window (and
the log) then says on which side it is missing and gives the commands to copy. A side that
cannot be reached is not taken for a missing file: the job is tried again as without the check.

**Local:**

```bash
touch /mnt/data/MySync/RCLONE_TEST
```

**Remote** (replace `myremote` and path with your `rclone_remote` and `remote`):

```bash
rclone touch "myremote:backup/MySync/RCLONE_TEST"
```

If the backend doesn’t support empty files (only the name counts, not what is in it):

```bash
echo check | rclone rcat "myremote:backup/MySync/RCLONE_TEST"
```

To use a different filename, set `check_filename` alongside `check_access`; the manager will
look for that name instead.

### 4. Remote path writable

- Some backends (e.g. HiDrive) don’t allow writing at root. Use a writable subpath (e.g. `users/yourusername/MySync`).

### 5. WebDAV: options it needs

```yaml
rclone_options:
  modify_window: 1s
```

For servers that keep no file times (`vendor = other` in the rclone config; the other clouds of that kind are [here](#what-it-does-not-protect-you-from)) instead:

```yaml
rclone_options:
  compare: size,checksum
  download_hash: null
```

- **`modify_window: 1s`:** WebDAV keeps file times in whole seconds, as SFTP and others do. After a resync in which the remote's version wins, rclone notes the server's times for the local files too, takes all of them for changed at the next run and stops with "all files were changed". The manager sees that and passes the option for such a run by itself; set it for every other case.
- **`download_hash`:** with `vendor = other` rclone cannot tell a changed file of the same size from an unchanged one. It is not copied, and a later change on the other side overwrites it without a word. With `download_hash` rclone reads every file at every run to compare them, which takes time and traffic (a resync reads them twice: once to keep the versions it replaces). `owncloud` as vendor keeps times and does not need it. Leave it out only where the cloud gives checksums of its own (`rclone hashsum MD5 remote:folder` shows them): without any, the job stops with "every file was changed".
- **No `modtime` in `compare` there:** such a server gives the time of the upload as the time of the file. With `modtime` in it, files uploaded with older dates count as changed at the next run, which stops with "all files were changed".
- **A resync cannot tell the newer version there:** see "Resync keeps the newer file" under [Safety](#safety-what-stops-a-bad-sync-from-deleting-your-files).

(Tried with rclone 1.76.1 and its own WebDAV server.)

### 6. Optional: exclusion rules file

- If `exclusion_rules_file` is set, the path must exist (create an empty file if you have no rules yet).

### 7. Test with dry run

```bash
rclone-bisync-manager sync myjob --config /path/to/config.yaml -d
rclone-bisync-manager sync myjob --config /path/to/config.yaml
```

---

## Usage (CLI)

**`--config PATH`** uses a config file other than the default, with `sync` and `daemon start`. The other commands talk to the running daemon, which keeps its own file; they refuse another one.

### Global options (CLI)

- **`--version`** / **`-V`** – Print version and exit (no config loaded).
- **`--config PATH`** – Config file path.
- **`-d` / `--dry-run`** – Dry run: no file is changed; a local folder that is missing is created. With `sync` and `daemon start`; the other commands refuse it, since they only talk to the running daemon.
- **`--console-log`** – Also print log messages to the console (useful for daemon start debugging).

### Daemon

```bash
rclone-bisync-manager daemon start    # Start daemon in the background
rclone-bisync-manager daemon stop     # Stop daemon via socket
rclone-bisync-manager daemon status   # Print status from status server
rclone-bisync-manager daemon reload   # Reload config without restart
rclone-bisync-manager daemon pause    # No job starts by itself until "resume"; --hours 2: for two hours
rclone-bisync-manager daemon resume   # Each job that was due meanwhile runs once
```

### Sync (one-off)

```bash
rclone-bisync-manager sync [job1 [job2 ...]]
```

- If no jobs are given, all active jobs are synced.
- **`--resync JOB_KEY [JOB_KEY ...]`** – Force a full resync for the given job(s) before bisync.
- **`--force-bisync`** – Use `--force` for the bisync step.

Examples:

```bash
rclone-bisync-manager sync
rclone-bisync-manager sync docs -d
rclone-bisync-manager sync docs --resync docs --force-bisync
```

### Add sync (queue jobs while daemon is running)

```bash
rclone-bisync-manager add-sync job1 [job2 ...]
```

- Sends the listed jobs to the daemon’s queue for immediate execution (same as *Sync now* in the window).

---

## System tray

`rclone-bisync-manager-tray` is a window with an optional tray icon. It shows what the daemon does and asks where a job needs you; the syncing itself is the daemon's, which goes on when the window and the icon are closed.

```bash
rclone-bisync-manager-tray [options]
```

- **Started once more** (from the applications menu, say), it brings the open window to the front.
- **If the daemon is not running**, it starts it, with the same config path if you pass `--config`. If that fails, the window shows why.
- **Without a place for the icon** the window works all the same, and closing it ends the program. GNOME shows such icons only with the extension "AppIndicator and KStatusNotifierItem Support".
- **For the autostart** use `rclone-bisync-manager-tray --background`: icon only, no window.

### The window

- **Jobs** – each job with its state, its last good run and the next one. *In sync as of 16:42* means what it says: what was changed since then goes with the next run. What a run of the last day deleted, and a planned run that was missed because the program was off, stand there too. A run that was cut off in the middle, because the program was stopped or the computer went off, is not "in sync": the job says so and goes on by itself at the next start. Where a job stands still, it says why and offers what fits: *Try again*, *Bring the files back…*, *Delete them on the other side too…*, *Fill it from …*. Each of the last three first compares both sides and asks, with the names of the files. *More* has the folder, the old versions that resyncs replaced, and *Resync…*.
- **Log** – the last runs of each job, the newest on top: why one failed, which files were copied, updated or deleted and on which side, and rclone's own words. While a job runs it says how far it is. *Find a file by its name* searches the kept runs of all jobs or of one. *Copy this run* is for a question to somebody else; the names and folders of your files are in it, so look through it first. The two log files can be chosen there too.
- **Where something is stuck**, the job's box says why and offers the way out: *Log in again…* where the login to a cloud has run out (rclone opens the browser; only the new token is written into `rclone.conf`, and a copy of the file is kept beside it), *Clear the lock and run…*, *Stop this run…* where a server has gone silent. A job whose other side cannot be reached is tried again after 5, 15 and 60 minutes.
- **Program** – start and stop the daemon, open and reload the config file, start at login.

**What is kept of the runs:** the last 20 per job in which something happened, in `~/.local/state/rclone-bisync-manager/runs/` (runs without a change are only counted). Of one run at most 5,000 names are kept, so after a first sync of many files the search does not find each of them; the numbers are always right. A first sync of 100,000 files took 23 kB. rclone is run with `-v` for this where your config does not say how much it logs; with `quiet`, `use_json_log` or a `log_level` above `INFO` the files cannot be named.

**The icon's menu** names each job, with many of them the first 12. *Sync photos now* syncs that one; where a job is running, waits or needs you, its line says so and opens the window there. A line that has turned into *Sync … now* less than 2 seconds ago opens the window too: it may have been clicked for what it said before.

***Pause all until…*** (Jobs page and icon menu): 1 hour from now, tomorrow at 6, or until you resume: no job starts by itself. A sync that is running finishes, and what you ask for (*Sync now*, `add-sync`) runs. Afterwards each job that was due meanwhile runs once. A restart of the daemon or the computer does not end the pause.

***Sync all now*** leaves out a job that needs a resync and names it, because a resync brings deleted files back; the job's next planned run still does it by itself. Afterwards the notification and the job name the files that came back, for a day, and the Log page of that run lists them for as long as it is kept, by folder: one line for a folder with the number of its files, those of folders below it among them, which opens to the names, and *Open folder*. These are files that were on both sides at the last sync and missing on one since. Folders that were empty are not named. Why the files were missing nobody can tell; a drive that was away looks the same as a deletion. To be rid of them, delete them on one side; the next run carries it over.

***Resync*:** *Show what it does…* (or *More → Resync…*) says why a resync is needed, or that it is not; which files differ, with both versions and the one that stays; and which files are copied to which side. Deleted files come back by a resync, and a renamed one is there under both names. While rclone's record of the last sync is there, the window names these files; without it, nobody can tell them from new ones. You choose which version wins. The look is a dry run of rclone and changes nothing; it takes about as long as a sync in which nothing has changed.

*Delete them on the other side too* never uses `--force`: it allows the deletions you were shown and no others. If more files are missing when the run starts, nothing is deleted.

When a job needs you, the notification has a button that opens the window at that job (libnotify 0.8 or newer).

### Options

| Option | Description |
|--------|-------------|
| `--background` | Icon only, no window. Ends after a minute if nothing shows the icon. |
| `--config PATH` | Config file (default: same XDG/default as CLI). |
| `--icon-style 1\|2` | Icon style. Default: 1. |
| `--icon-thickness N` | Line thickness for icon. Default: 40. |
| `--log-level NONE\|DEBUG\|INFO\|WARNING\|ERROR\|CRITICAL` | Logging to the console. Default: NONE. |

### The icon

A sign stands in the middle only where something is held or needs you.

| Colour | Sign | Meaning |
|---|---|---|
| green | none | running, nothing to do for you |
| blue | none | a sync is running |
| yellow, purple | none | starting, stopping |
| red | ! | a job needs you |
| amber | … | a job waits for its next try, was not synced yet, or has a file in two versions; or no job is set up |
| amber | ? | the config file was changed and not read again yet, or has an error and the settings from before go on |
| gray | ‖ | paused, no job starts by itself |
| gray | × | the daemon is not running |
| red | × | the daemon could not start, for example because the config file has an error |

The tooltip and the menu say the state in words.

---

## Paths and environment

Paths follow the [XDG Base Directory](https://specifications.freedesktop.org/basedir-spec/basedir-spec-latest.html) convention where applicable. Empty or unset env vars are treated as “use default” (no relative paths).

| Purpose | Default | Override |
|---------|---------|----------|
| **Config file** | `$XDG_CONFIG_HOME/rclone-bisync-manager/config.yaml` (e.g. `~/.config/...`) | `--config PATH` or set `XDG_CONFIG_HOME` |
| **Daemon log** | `$XDG_STATE_HOME/rclone-bisync-manager/logs/rclone-bisync-manager.log` (e.g. `~/.local/state/...`) | `log_file_path` in config |
| **Cache** (state, errors, status files) | `$XDG_CACHE_HOME/rclone-bisync-manager` (e.g. `~/.cache/...`) | Set `XDG_CACHE_HOME` |
| **Runtime** (sockets, lock, crash log) | First of: `RCLONE_BISYNC_MANAGER_RUNTIME_DIR`, `XDG_RUNTIME_DIR`, `/tmp` | Set env vars above |

---

## Desktop integration

- **Desktop file:** `desktop/rclone-bisync-manager-tray.desktop`
- Install: copy to `~/.local/share/applications/` or `/usr/share/applications/`, make executable if needed.
- **Icon:** `desktop/rclone-bisync-manager.svg` – install to e.g. `~/.local/share/icons/hicolor/scalable/apps/` or `/usr/share/icons/hicolor/scalable/apps/` as `rclone-bisync-manager.svg` (name must match the desktop file `Icon=`).

---

## Systemd service

Run the daemon as a **user** service (recommended; no root).

You need it only if the daemon is to run without the window, on a server for example: the window starts the daemon itself.

**From the AUR** the service file is installed already. Do not copy it; just enable it:

```bash
systemctl --user enable --now rclone-bisync-manager.service
```

Earlier versions told you to copy the file to `~/.config/systemd/user/`. Such a copy hides every later repair. If you have one and did not change it yourself, remove it:

```bash
rm ~/.config/systemd/user/rclone-bisync-manager.service
systemctl --user daemon-reload
systemctl --user reenable rclone-bisync-manager.service
```

**Installed another way:**

1. Create `~/.config/systemd/user/rclone-bisync-manager.service`:

```ini
[Unit]
Description=RClone BiSync Manager Daemon
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
ExecStart=/usr/bin/rclone-bisync-manager daemon start
ExecStop=/usr/bin/rclone-bisync-manager daemon stop
ExecReload=/usr/bin/rclone-bisync-manager daemon reload
Restart=on-failure

# Signal only the daemon, not the whole cgroup — otherwise systemd SIGTERMs rclone directly and
# aborts a bisync mid-transfer.
KillMode=mixed
KillSignal=SIGTERM

# The daemon gives a running sync 20 seconds, then it stops rclone itself, which can take half a
# minute more. The job goes on at the next start.
TimeoutStopSec=2min

[Install]
WantedBy=default.target
```

> The `Type=simple` / `KillMode=mixed` combination matters. The daemon detects that systemd
> started it and does not daemonize (a script of your own around the command has to end in
> `exec rclone-bisync-manager daemon start`); without `Type=simple` the older unit double-forked, systemd
> saw the process it tracked exit 0, declared the service dead, and killed the real daemon —
> and because the exit looked clean, `Restart=on-failure` did not bring it back. A copy of this
> unit ships in `systemd/rclone-bisync-manager.service`.

2. Enable and start:

```bash
systemctl --user enable --now rclone-bisync-manager.service
```

3. Status and logs:

```bash
systemctl --user status rclone-bisync-manager.service
journalctl --user -u rclone-bisync-manager.service
```

- Adjust `ExecStart`/`ExecStop` if the binary is not in `/usr/bin` (e.g. after `pip install --user`, use the path from `which rclone-bisync-manager`).
- For a **system-wide** service, use `/etc/systemd/system/` and `systemctl` (without `--user`); usually not needed.

---

## Error handling and logging

- **Daemon log** – Location from config (`log_file_path`) or status/tray; supports rotation (`log_rotation_max_mb`, `log_rotation_backup_count`).
- **Crash log** – Written on daemon crash; path is under the runtime base (see [Paths and environment](#paths-and-environment)), e.g. `.../rclone_bisync_manager_crash.log`.
- **A changed config with an error** – `daemon reload` (or *Reload config*) then keeps the settings from before: the jobs go on, and the window and one notification name the lines that are not in force. Once the file is repaired it is read again by itself. A config that is invalid at `daemon start` is a hard failure: the daemon does not start. `daemon status`, `stop`, `pause`, `resume` and `add-sync` work with an invalid config on disk too.
- **Hash warnings** – Special file types (e.g. some Live Photo formats) may be reported in status; they don’t stop the sync.
- **Runtime paths** – Sockets, lock file, and crash log use the runtime base; empty env vars are ignored so the next option in the list is used.

---

## Status server

The daemon runs a status server on a Unix socket (path under the runtime base, e.g. `.../rclone_bisync_manager_status.sock`). It is used by:

- **The window and the tray icon** – Live status.
- **`rclone-bisync-manager daemon status`** – Prints current status.

Status includes: daemon PID, running or shutting down, whether the config is in force, config validity, currently syncing jobs, queued jobs, per-job last sync / next run / sync status / resync status / hash warnings, sync errors, config and log file paths.

---

## Development

All code is written by AI, directed by the maintainer; see [Written with AI](#rclone-bisync-manager) at the top. Earlier versions were made with CLIPPY, a protocol for programming with AI.

---

## License

MIT. See [LICENSE](LICENSE).
