# Can it lose files? Trials with the real rclone

Every case runs the installed program (`sync`, or the daemon) with the real rclone between two
made-up folders, in a container of its own without network. `trials.py` holds the steps,
`run.sh` runs them. Written down before the first run; the column "Guess" is what the author
expected from reading the code, and stays as it was whether or not it came true.

**What must hold, in every case.** A *version* is the exact content of a file.
1. Every version a user could still want exists afterwards: on one of the two sides under any
   name, or in a backup folder. Still wanted is: the newest version on each side, whenever the
   two sides were changed independently. Not wanted any more: a version its own user has since
   replaced or deleted, after it had been synced.
2. Where a version is no longer in its place, the user is told: a desktop notification or a line
   printed by `sync`. A line in the log alone is recorded as "log only".
3. A file is not deleted from one side because the other side was away.

**Results:** `KEPT` nothing wanted is missing; `LOST` a wanted version exists nowhere (`told`,
`log only` or `silent`); `CHECK` nothing is lost but another expectation of the case failed.

Each case runs with two settings: **plain** (the smallest config of the README, no rclone
options) and **example** (the options of `examples/config.yaml.example`, among them
`resilient`, `recover`, `max_lock`, `conflict_resolve: newer`).
"Both changed" always means: the same file, changed on both sides since the last sync, the
remote's change being the OLDER of the two unless said otherwise.

| Case | Steps | Expected (must hold) | Guess |
|---|---|---|---|
| conflict | synced; both changed; sync | both versions kept, the file syncs on | KEPT |
| edit-vs-delete | synced; changed on one side, deleted on the other; both ways round; sync | the changed version survives | KEPT |
| mass-delete | synced; 7 of 10 deleted locally; sync twice | remote keeps all, user is told, no resync brings them back unasked | plain: a resync brings them back |
| first-remote-older | never synced, both sides filled, same name with different content, remote older; sync | both versions kept | LOST silent: only the local side has a backup |
| first-local-older | the same, local older | both kept, local one in the backup, told | KEPT |
| first-same-time | the same, equal times, different size | both kept | KEPT |
| first-base-job | first-local-older with a job on the base folder itself (`local: .`) | both kept, or refused | LOST told: "not backed up" |
| home-job (added before the repairs) | first-local-older, the job is the whole home folder, so every place for a backup lies inside it | no resync, told what to set | KEPT with the repair |
| filter-added | synced; both changed; an `exclude` for other files is added; sync twice | both versions kept; excluded files stay on both sides | LOST silent, by the forced resync |
| filter-removed | synced with `*.txt2` excluded, such a file differs on both sides; the exclude is removed; sync | both versions kept | LOST silent |
| filter-hides-one (added after filter-reload-midrun lost a file once its resync was no longer forgotten) | a file grows over 1M on each side, then `max_size: 1M` is set; sync | both grown versions exist and are named: the resync takes the hidden file for missing and writes the old one over it | LOST without a repair |
| filter-hides-in-bisync (added last, no repair behind it) | `max_size: 1M` from the start, synced; the file grows over 1M locally and is changed on the remote; two runs | both versions exist | LOST: an ordinary bisync writes over the hidden file as a resync did |
| half-drive (added last, no repair behind it) | synced; 4 of 10 files are missing locally, as if a part of the drive were not there; two runs | the remote keeps them | plain LOST: under `max_delete` 50 % this is a deletion like any other; example KEPT (20 %) |
| ordinary-work (added with the notice about many deletions) | one file deleted, three moved into a folder; sync | no notice | KEPT |
| filters-file | synced; both changed; the filters file is changed while the daemon runs, no reload; two runs | both versions kept | LOST silent |
| filter-reload-midrun | daemon syncs a big file; meanwhile a file grows over 1M and `max_size: 1M` is set and reloaded; one more run | the resync that is owed is not forgotten; the remote's copy is not deleted | CHECK: the running sync overwrites the note, the remote's copy is deleted |
| manual-resync | synced; both changed; `sync --resync` | both versions kept | LOST silent |
| remote-root (added before the repairs) | manual-resync over SFTP, the job is the remote's root folder | both versions kept | KEPT with the repair |
| stop-resync (added before the repairs) | synced; both changed; the daemon is stopped in the middle of an owed resync, after the remote's version was replaced; start, two runs | both versions kept, the notice names the file though an earlier run replaced it | KEPT with the repair |
| backup-no-room (added before the repairs) | manual-resync, the local disk has no room for the copy of the remote's version | no resync, both versions stay where they are, told | KEPT with the repair |
| stop-bisync | daemon stopped while a bisync uploads; both changed; start, two runs | nothing lost, the job syncs again | plain LOST silent, example KEPT |
| kill-bisync | manager and rclone killed (power cut) while a bisync uploads; both changed; up to four runs | nothing lost, the job syncs again or the user is told | plain LOST silent, example KEPT |
| kill-first | killed during the first resync; both changed; up to four runs | nothing lost, the job syncs again or the user is told | plain: stuck on rclone's lock |
| local-unmounted | synced; the local folder is empty (drive not mounted); two runs; the remote gets a change and a new file; one run; the drive is back; two runs | the remote's change and new file survive, no deletion | plain LOST silent: the empty folder is refilled by a resync, and the old drive then counts as the newer state |
| remote-unmounted | the mirror image: remote empty, local gets a change and a new file | the local change and new file survive | plain LOST silent |
| unmounted-owed (added after the first run) | local-unmounted, and a resync is owed when the drive is missing, here by a changed filter | as local-unmounted | both settings LOST silent: `resilient` does not help once a resync is owed |
| empty-on-purpose (added before repair b) | the local folder is emptied; two runs; `sync --resync` | nothing is filled until asked for, then it is | KEPT with the repair |
| empty-job (added before repair b) | both sides empty, two runs; the first file appears on the remote; two runs | the file arrives, no waiting | KEPT |
| local-missing | synced; the local folder itself is gone; two runs | remote untouched; the user is told; no new folder is filled unasked | plain CHECK: folder is made and refilled |
| unmounted-check-access | local-unmounted with `check_access` and markers | nothing happens while it is away, nothing lost | KEPT |
| disk-full-local | synced; remote changes a file and adds more than fits; local disk full; run; space is made; two runs | nothing lost, told, syncs again | KEPT |
| disk-full-remote | the mirror image | the same | KEPT |
| disk-full-state | synced; the disk with rclone's listings and the manager's state is full; both changed; run; space is made; two runs | nothing lost | plain LOST silent |
| two-syncs | two `sync` at the same moment, slow transfer, both changed | second one refused, nothing lost | KEPT |
| sync-then-daemon | a slow `sync` runs, the daemon starts and is asked for the same job; both changed; one more run | nothing lost, no resync out of the collision | plain LOST silent: the daemon does not look for a running `sync`; rclone's lock makes it schedule a resync |
| two-daemon-starts | two `daemon start` at the same moment | exactly one daemon | KEPT |
| two-runtime-dirs | two daemons, one without XDG_RUNTIME_DIR (as from cron), both asked for the same job; both changed; one more run | nothing lost | plain LOST silent |
| net-drop | remote over SFTP; the server is away for one run; both changed; server back; two runs | both versions kept | plain LOST silent, example KEPT |
| net-drop-midrun | the server dies during a transfer; both changed; server back; two runs | both versions kept | plain LOST silent, example KEPT |
| no-modtimes | remote over WebDAV without file times; synced; changed locally; `sync --resync` | the local change survives | KEPT, in the backup |
| state-broken | synced; `sync_state.json` is cut off; both changed; sync | both versions kept | LOST silent |
| state-lost-away (added with the second reader's repairs) | local-unmounted, and `sync_state.json` is gone too | as local-unmounted | KEPT: rclone's listing of the last run still tells that there were files |
| dry-run-option | never synced; `dry_run: true` stands in `rclone_options` instead of its own place; sync | nothing is changed, or the setting is refused | CHECK: syncs for real |

## Corrections to the trials after the first run
The expectations above are unchanged. The first run showed that some steps did not measure what they
said: "syncs again" was read from the exit code, but `sync` exits 0 after a failed bisync;
disk-full-state broke off by itself; "told" took "newer" for the file "new" (now `fresh01`);
two-daemon-starts tried one start only (now ten); filters-file stopped after two runs (now four);
the example setting lacked `redirect_rclone_log_output`.

A third setting, **backup1**, is no user's setting: it is plain plus `backup_dir1` in the
`resync_options`, a possible repair on trial.

## Added on 2026-12-28 (branch `tray`)
What each one expects stands in its description in `trials.py`.

| Case | What it is about |
|---|---|
| paused-over-a-restart | "Pause all": missed jobs run once afterwards |
| resync-told-newer, -here, -there, -without-dates, -without-dates-here | what the question before a resync names is what the resync does |
| resync-same-size-here, resync-same-size-ignore-times | versions told apart by their content only: the one that loses is kept |
| resync-choice-cut-off, resync-choice-filters-change, choice-other-folder | how long a choice of side holds |
| no-dates-waits, -newer-chosen-blind, -nothing-differs, -side-in-config, -first, dates-do-not-wait | a resync nobody asked for waits where the remote keeps no file times, and only there |
| hidden-odd-name, odd-name-twins, odd-name-cut-off | names that are no UTF-8 |
| everyday, conflict, deletions, resync, resync-here, resync-there, cut-off, away, each `-on-` sftp, webdav, s3, crypt, crypt-s3, crypt-webdav | the usual things over other storages; both sides are read through rclone |
| start-in-session | the daemon started from the window and from a terminal with systemd's variables of a desktop session; the window's time limit and end |
| lock-of-a-dead-run, lock-of-a-live-run, lock-of-nobody-knows-whom | rclone's lock file after a run was cut off: cleared by itself, waited for, or left until the user says so |
| window-state-disk-full, window-all-changed, window-too-many-gone, window-server-away, window-login-refused | what the window says when something is wrong, whether there is a way out without a terminal, and whether it is well again afterwards |
| tried-again, stop-one-run, broken-reload | the server comes back; one run is ended by the user; a changed config with an error |
| log-in-again | the login to a cloud has run out: made-up login server and browser |
| caches-gone-local-away, caches-gone-remote-away, caches-gone-filled-when-asked | `~/.cache` emptied, one side empty: the job waits, is filled when asked, and goes on by itself once the drive is back |
| caches-gone-goes-on | `~/.cache` emptied, nobody is stopped for nothing: two full sides, a job that never had files, a new job after a dry run, a new folder for an old job |
| cut-off-by-stop, cut-off-by-power | the daemon is stopped, or everything is killed, in the middle of a copy: never "in sync" while files are missing, and it goes on by itself at the next start |
| nothing-yet, remote-folder-away, other-folders | a new job with no file on either side; the folder on the other side is away; the config names other folders for a job |
| emptied-here, emptied-there, emptied-not-resilient | a folder is empty at a run and comes back without one file, with changes on both sides meanwhile; the last with `resilient: false` |
| emptied-on-purpose | what the README says to do when a folder was emptied on purpose |
| server-goes-in-the-middle | the server goes away during a run, a resync is owed after it: told once, nothing lost |
| dry-run-by-hand | `-d` with sync and with a daemon changes nothing; add-sync refuses it |
| came-back-sftp, -webdav | after a planned resync just the files that came back are named: deleted, renamed, changed meanwhile, on either side; with and without file times; none after a resync that was asked for |
| came-back-env-size-only, -compare | a variable of rclone's takes the file times out of its lists: a file changed to the same size is not called unchanged |
| no-resync-with-a-filter-variable | `RCLONE_MAX_AGE` in the environment: no resync, the job names the variable, nothing is touched |
| same-size-and-date-first, -resync, -env | other content under the same size and date, `compare` with checksum: the job says so and what to do by hand, no side is offered, renaming leads out; with `RCLONE_COMPARE` and `resync_mode: path2` the replaced version is kept |
| came-back-folders | a folder with folders below it comes back: one line with its number, the names under it |
| came-back-record-gone, -old, -alias | no record of the last sync, or one that is not this job's: says that nobody can tell |
| came-back-odd-names | links, names that rclone's lists quote or that are no UTF-8, a renamed folder of 1,500 files of one size: named, and in no time |
| came-back-cut-before, -after | the resync is killed and done again: what was there already is only called possible |

## Added on 2026-12-31: `check_access`

| Case | Must hold |
|---|---|
| marker-remote-away-first-run, -good-run-before (sftp, webdav), -resync-asked | server away: "cannot be reached" with a next try, no word of the check file; well again by itself |
| marker-login-refused | a wrong password is called one |
| marker-drive-away-here, -there (empty, gone) | told as "empty or away", nothing written there, goes on once it is back |
| marker-gone-later-here, -there, -both | the job stands still, is told to find out why, nothing puts the file back; the commands shown make it well |
| marker-new-nasty-paths, -own-config | the shown commands work when pasted (blanks, quotes, umlauts, `--config`); nothing made before |
| marker-folder-of-that-name, -hidden-by-filter, -second-in-subfolder | said in plain words |
| marker-resync-question | the question before a resync names the files though the check file is missing |
| marker-away-and-folder-gone-new, -state-lost | server and folder both away: told as away, no folder made |
| marker-emptied-not-resilient | `resilient: false`, folder empty for a while: told as away, no resync, the deletion made meanwhile holds |
| marker-wanted-off-for-resync, -variable, -variable-name | `check_access` false for resyncs only, `RCLONE_CHECK_ACCESS`, `RCLONE_CHECK_FILENAME`: no first run without the file |
| marker-silent-server-stop-run, -daemon | a server that says nothing: *Stop* and `daemon stop` end the look |
| drive-run-media-marker, -resync | `/run` a mount of its own: a stick that is out is noticed (no command for here, no resync) |
| drive-stick-out-folder-left, -files-left | something lies in the place of a stick that is out: no resync, nothing written here, the newer file on the remote stays |
| drive-mounted-card-fill, -media-fill | a drive mounted at `/run/media/NAME` or `/media`: its folder, emptied on purpose, can be filled |
