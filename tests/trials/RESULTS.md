# A run is killed and its lock goes at once, 2026-12-28

`kill_points.py`: a run with changed, new, deleted and conflicting files on both sides is killed (rclone and manager) at moments spread over the
whole run, among them each step in which rclone writes its listings; somebody edits and deletes files after that; then the job runs again. rclone
1.66.0 and 1.76.1, over alias and SFTP, plain, `resilient`, `recover`, both, and the settings of the example.

| How the lock goes | Runs with a lock left | Version lost | Deleted files back |
|---|---|---|---|
| deleted at once | 588 | 0 | 0 |
| cleared by the manager | 203 | 0 | 0 |
| rclone takes it for run out (`max_lock`), with `recover` | 20 | 0 | 0 |
| the same without `recover` | 20 | 0 (some only in the backup) | 20, by the resync rclone then demands |

- So clearing the lock is gentler than letting it run out: then rclone throws its listings away.
- **Killed in the moment a listing is still empty:** 1.76.1 demands a resync and the job goes on. 1.66.0 calls the error "retryable" at every run; 5 of
  101 jobs stood still until a resync by hand. Nothing was lost.
- 1.66.0 can leave a file `….partial` beside a conflict; it is synced like any other.
- rclone whose daemon was killed: with a log file of its own it finishes its run; without one it ends at its next line and leaves the lock.

# With the window, pause, the new resync, S3 and crypt, 2026-12-28 (branch `tray`)

All cases of `trials.py`, both settings: 240 results. No silent loss. Not KEPT are only the known filter-hides-in-bisync (lost, warned in
advance), half-drive in plain (lost, told) and two-runtime-dirs (CHECK). The 96 over SFTP, WebDAV, S3 and crypt are all KEPT.

The cases of the readers (`reader*_cases.py`) on 18b8fa5, both settings: 358 results, 326 KEPT. **Lost are the kinds known since 4b25adb and no
other:** the eight silent ones and hand-failed (example) of the table below, and half-drive-links (told). All `...-then-resync` are KEPT.
13 CHECKs without a loss: twelve as on 4b25adb, and cpulimit-debian-first in plain, which still expected a notification after a good first
sync. Since e92a7b8 that is in the log only, on purpose; the case now accepts it.

- **100,000 small files in a first sync** (`tests/tray/cases/many-files.sh`, alias remote): 8 seconds, and the window stayed usable.
- **An S3 server that does not answer** holds a run for more than 400 seconds, by rclone's own retries; away-on-s3 and away-on-crypt-s3
  therefore run with `low_level_retries: 1`.
- **`rclone serve s3` started anew** gives file times cut to thousandths of a second. A job then stops with "all files were changed". That is
  this test server; the cases move the job to a dead port instead of stopping it.
- **Crypt on WebDAV** without file times and checksums: a change that leaves the size as it was is not seen.

# Back to the code of 96b755f, 2026-12-27 (branch `review`, commit 4b25adb)

`src` is that of 96b755f, without a difference. All cases on it, both settings: 444 runs (442 in one go, and
hand-failed-then-resync added after). **Silent losses only in the kinds known from the table below**, each of which 0.4.0b5
has as well: option-back, option-back-updated, remote-name-back-sftp, base-moved-back, workdir-back, names-swapped-away,
pair-back-away, caches-gone-away, and hand-failed in example only. The README names them. **A resync by hand helps in every
one** if it is the first run after the change back or after the drive is back (the cases `...-then-resync`, all KEPT).

Lost but told or warned of: filter-hides-in-bisync, half-drive, half-drive-links. CHECKs without a loss: add-sync-dropped,
excluded-only-old, subfolder-webdav, two-jobs-one-folder, two-runtime-dirs, unreadable-local, up-killed (plain; a lock left by
the kill), and two in which a job waits and says so: retarget-new-empty, second-filter-job-sftp.

# After a sixth reader's finds, 2026-12-27 (28a4885 read, nothing repaired)

A sixth reader went through 28a4885 with the listing folder as its subject and found silent losses by the new folders.
Its cases are in `reader5_cases.py`, run on three versions. "Restored" there means: a file is deleted, that is synced, and
the file is put back with its old time; a run that still uses an older listing deletes it.

| | 28a4885 (folder per pair) | 96b755f (names guessed) | 0.4.0b5, plain |
|---|---|---|---|
| back to 0.4.0b5, or rclone by hand, before the first good run after the update, two jobs (rb-dry, rb-refused, rb-refused-daemon, dry-then-hand; rb-emptied in example only) | **LOST** | KEPT | KEPT |
| rclone by hand after the update (hand-stale) | **LOST** | KEPT | KEPT |
| rclone by hand that fails midway (hand-failed) | **LOST** | plain KEPT, example LOST | KEPT |
| job renamed at the update, drive away (rename-at-update-away) | **LOST** | KEPT | LOST |
| one place under two remote names (remote-name-back-alias, two-spellings) | **LOST** | KEPT | KEPT |
| `copy_links` added and removed (option-back, option-back-updated) | KEPT | **LOST** | LOST |
| remote, base folder or `workdir` changed and changed back (remote-name-back-sftp, base-moved-back, workdir-back) | **LOST** | **LOST** | LOST |
| two jobs swap names, or a job points elsewhere and back, drive away (names-swapped-away, pair-back-away) | **LOST** | **LOST** | LOST |
| both caches gone, drive away (caches-gone-away) | **LOST** | **LOST** | LOST |

LOST is silent in plain; in example the log names the files. The fifth reader's cases on 96b755f: no loss in 36 runs; CHECK
are unreadable-local, and up-killed in plain (a lock left by the kill, told). Told but not started: a second job on the same
two folders with other filters (second-filter-job, split-jobs; 96b755f starts it with an alias remote only), and a job
pointed at a new empty folder (both versions).

# After a fifth reader's finds, 2026-12-27 (branch `review`, commit 28a4885)

No name of a listing is guessed any more. Since 335b96a every job has a folder of its own for rclone's listings
(`--workdir`); those of an older version are copied once and rclone picks its own. A fifth reader (952e38a, 335b96a)
showed what that broke; its cases are in `reader4_cases.py` (18, both settings):

- **Lost silently, new in 335b96a:** a job renamed while its drive is away; the manager's cache folder gone while the drive
  is away; an old listing used again after a rename back, or after 0.4.0b5 had run in between (a restored file was deleted).
- **Stopped or resynced without need:** the update with `cache_dir` or `RCLONE_CACHE_DIR`; another user's listing in rclone's
  folder; a replaced file nobody can read; jobs `foto` and `foto.new`.
- **Older:** the list of the other jobs' folders was always empty, so backups could lie inside another job.

All repaired in 28a4885: the folder goes by the pair of synced folders, not by the job's name, and lies in rclone's own
folder; a newer listing of the same name in the shared folder is taken. All cases on that commit, both settings:
**370 runs, no silent loss.** Not KEPT: filter-hides-in-bisync (warned in advance), half-drive and half-drive-links (told),
and the CHECKs add-sync-dropped, excluded-only-old, subfolder-webdav, two-jobs-one-folder, two-runtime-dirs, and new
cyrillic-update-empty: a job always empty in 0.4.0b5, beside one with files, waits at its first file and says what to do.
28a4885 itself was read by nobody but its author.

# After a fourth reader's finds, 2026-12-27 (branch `review`, commit 952e38a)

First the kind of fault was looked at that had come back twice: one option in two spellings or two places. Since
a6b46f4 the config turns every option name into one spelling, refuses an option written twice in one block, and one
function says what a run gets. All cases on that commit: 300 runs, nothing new. Then a fourth independent reader over
2446322..a6b46f4. Its cases, and one for jobs with the same listing, are in `reader3_cases.py` (13, both settings):

- **Lost silently (older than these repairs):** with `copy_links`, `one_file_system` or a `local_...` option rclone names its
  listing in another way. Many deletions were not told, and a drive that was away was not noticed once the state file was lost.
- **Lost, with only the general warning:** a size filter changed in `bisync_options` while `resync_options` hold another
  value (new for two spellings, older for one).
- **Not named:** local files replaced by a resync that `daemon stop` or a crash cut off (killed-resync-local too).
- **Never started:** a second job whose folder name rclone writes like the first one's (`Fotos 2024`, `Fotos_2024`, braces).
  In 2446322 such jobs shared one listing and stood still with "too many deletes". Neither is synced now; the user is told why.

All repaired. All cases once more on 952e38a, both settings: 326 runs, no silent loss. What is not KEPT:
filter-hides-in-bisync (warned in advance), half-drive and half-drive-links (told), and the CHECKs add-sync-dropped,
excluded-only-old, subfolder-webdav, two-jobs-one-folder, two-runtime-dirs. These last repairs had no reader of their own.

**Still possible, the same kind of fault:** the name of a listing is rclone's; the manager guesses it where its state
file does not know the job. Options in rclone's environment variables (`RCLONE_MAX_SIZE` ...) are not read.

# After a third reader's finds, 2026-12-27 (branch `review`, commit fe3e247)

A third independent reader looked at the repairs of 2446322 only. No new silent loss by them, but:

- **Never started (new fault of that commit):** a second job that backs the same local folder up to another, still
  empty remote folder. The first job's listing was taken for its own.
- **Still lost a file silently:** two filter files where the config spells the option once `filters-file` and once
  `filters_file`. The repair had covered only one spelling.
- **Still never started:** new jobs whose names differ only in vowel signs (Hindi, Thai), emoji, `+` or `#`.
- **Still told as a failure:** `daemon stop` during a transfer.
- An error after a good resync could be shown without its reason (unit test only).

All repaired; its cases and those of the reader before are in `reader2_cases.py`: 38 cases, both settings, all KEPT.

**Found while repeating everything:** two `daemon start` in the same moment gave two daemons, or none, about once in
100 starts on a busy computer. A second start also wrote into the state file of the running daemon. Repaired
(1dd26d4); afterwards 300 double starts gave exactly one daemon each.

Then all cases again on 1dd26d4, both settings: no silent loss in 300 runs. What is not KEPT is
what was known before: `filter-hides-in-bisync` (warned in advance), `half-drive` (told), and the CHECKs
two-runtime-dirs, add-sync-dropped, killed-resync-local, excluded-only-old, subfolder-webdav (needs the options in
the README) and two-jobs-one-folder.

# After another reader's finds, 2026-12-27 (branch `review`, commit 2446322)

A second independent reader looked only at the last repairs and asked what they broke. Found and repaired, each
shown with the real rclone (cases in `reader2_cases.py`, 21 cases, both settings, all KEPT now):

- **Never started:** a new job whose folder name has no Latin letters, beside another such job. It was taken for
  one whose drive is away.
- **Lost a file silently:** a resync with `exclusion_rules_file` and a `filters_file` of the job. rclone uses only
  the last of the two; the backup used both.
- **Stood still:** Ctrl-C on a one-off `sync` with a CPU limit left rclone paused for good, holding its lock.
- **Not told:** many deletions, for some alias remotes and for two jobs with similar names.
- **Misleading status:** rclone's reason was written over after a failed resync; `daemon stop` counted as a failed sync.

Also changed since the run below: no job runs without its `exclusion_rules_file` (filters-file-vanishes);
`force_resync` and `force_operation` in the config are said to do nothing (force-options); the options WebDAV
needs are in the README (webdav-window). subfolder-webdav shows what happens without them.

All 43 own cases and the first reader's 69 were run once more on that commit, both settings, 224 runs. Nothing new
was lost or stopped; what is left is the list below, without force-options and filters-file-vanishes.

# After a second reader's finds, 2026-12-27 (branch `review`, commit 9ec3b91)

A reader who had not made the repairs found that they broke nearly every resync: `rclone copy` failed at a
subfolder in which nothing differed. All earlier trials used flat folders, so none saw it; every seed has such a
subfolder now. The reader also found two more ways to lose a file and several ways to stand still unnoticed.
The cases are in `reader_cases.py` (image: Dockerfile.old).

43 cases and the reader's 67 in both settings on that commit, 15 of the once losing ones a second time: 250 runs.
Before them 334 runs on f0c69b4 with the same outcome, the losing and stopping ones three times. In those,
two-jobs-one-folder showed a fault of the new repairs (the second job never started), repaired in 9ec3b91. Left:

- **LOST: filter-hides-in-bisync** (both settings, warned of in advance) and **half-drive** (plain, told), as below.
- Neither lost nor stopped, not repaired, see BACKLOG.md: two-runtime-dirs, add-sync-dropped, force-options,
  filters-file-vanishes, killed-resync-local. In two-jobs-one-folder, example, `max_delete` stops the
  run before a notice is due; that is no fault.
- **subfolder-webdav, plain:** stops after the first resync, told. 0.4.0b5 does the same (subfolder-webdav-old).
- **Update over 0.4.0b5** (up-*): all 34 keep every file and go on by themselves, in both settings.

Large jobs, small files in memory, seconds for the whole command (0.4.0b5 in brackets, timed separately):

| | 20,000 | 20,000 checksum | 100,000 | 100,000 checksum |
|---|---|---|---|---|
| resync, both sides equal | 1.9 (1.4) | 3.0 (2.3) | 8.2 (6.5) | 12.9 (11.2) |
| ordinary, nothing changed | 0.5 (0.4) | 0.8 (0.6) | 2.0 (1.4) | 3.1 (2.6) |

# After the repairs, 2026-12-27 (branch `review`, commit aa750df)

All cases but the last two in both settings; the 13 that had lost a file, and the two in which a reload
or a filter hides a file, three times. No loss in any of these 138 runs. What is left:

- **two-runtime-dirs:** a second daemon still starts with another runtime folder. Nothing was lost; not repaired.
- **filter-hides-in-bisync, both settings, 3 of 3: LOST.** With `max_size`, `max_age` and the like, an
  ordinary bisync takes a file hidden on one side for deleted, and writes the other side's changed version
  over it, without backup or notice. Only the resync is repaired.
  Later the same day: the config is read with a warning about such filters.
- **half-drive, plain, 3 of 3: LOST** (example KEPT). Fewer files missing than `max_delete` allows (50 % by
  default) are deleted on the other side like any deletion.
  Later the same day: a run that deletes many files says so, with their names.

For the remote side the versions are copied down instead of using `--backup-dir1`: the copy needs no
server-side move, no folder outside the job and no right to write there.

# Before the repairs, 2026-12-27: version 0.4.0b6, rclone 1.76.1, Python 3.15, Fedora 45

32 cases, each with the settings plain and example (see CASES.md), run once after the corrections.
Both sides were folders on one disk; the network cases used rclone's own SFTP and WebDAV servers.
Drives were "unmounted" by putting an empty folder in their place.

**13 cases lose a file in at least one setting. In every one of them the loss goes through a resync.**

| What is lost | Cases (p = plain, e = example) | Cause |
|---|---|---|
| The remote's version, where both sides differ and the remote's is older (or equally old) | filter-added pe, filter-removed pe, filters-file p, first-remote-older pe, first-same-time pe, manual-resync pe, net-drop-midrun pe, state-broken pe, kill-first e | A resync keeps one version. Only the local side gets a backup folder. The notice even says "No local file was replaced." |
| Changes and new files made on the other side while a drive was away | local-unmounted p, remote-unmounted p, unmounted-owed pe | The empty folder is taken for the job's folder and refilled by an automatic resync. When the drive is back, its old state counts as the newest change: old versions overwrite new ones, new files are deleted. |
| The older local version, for a job on the base folder itself | first-base-job pe | No backup folder is possible inside the job. The notice says so, but does not name the file. |

With `backup_dir1` set by hand (setting backup1) the 8 plain cases of the first row keep everything,
one of them over SFTP. It does not help in the other two rows.

**Nothing lost, but wrong**
- `sync` exits 0 after a failed bisync (mass-delete, disk-full-*, kill-bisync and others).
- No desktop notice when a job stands still for another reason than exit 7: rclone's delete guard
  (mass-delete) and a lock left by a power cut (kill-bisync, plain: stuck for good). Both are
  reported as "Syntax or usage error (check the rclone options in your config)".
- filters-file, example: the changed filter never leads to a resync unless the daemon is reloaded,
  because rclone calls that error retryable; the job stands still, with one notice after three runs.
- filter-reload-midrun: a resync that becomes due while a sync runs is forgotten when that sync ends.
  No file was lost here; rclone queued a wrong delete but had the file again at the end.
- dry-run-option: `dry_run` inside `rclone_options` is dropped without a word and the job syncs for real.
- two-runtime-dirs: with another runtime folder a second daemon starts; rclone's lock kept them apart.
- local-missing, plain: a deleted local folder is made anew and refilled without asking.
- Interrupted transfers leave `*.partial` files, and a later resync copies them to the other side (kill-first, example).

**Wrong guesses:** a loss was expected, and did not happen, in plain stop-bisync, kill-bisync,
disk-full-state, sync-then-daemon, two-runtime-dirs and net-drop, and as a deleted copy in filter-reload-midrun.
first-same-time was expected to be safe and is not.

**Not tried:** real cloud remotes, other rclone versions, cpulimit, a real desktop, a drive that is only half there.
