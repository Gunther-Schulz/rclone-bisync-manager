# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.4.0b9] - Beta (2026-12-31)

### Fixed

- **With `check_access`, a server or drive that was away was reported as "the check file is missing"**, with the advice to take the check out, and the job was not tried again before its next planned time. It is now told as without the check: the other side cannot be reached (and tried again after 5, 15 and 60 minutes), the login is refused, or the folder is empty or away.
- **The resync question of a job whose check file was missing could not name a file**; where there were files on both sides it showed only rclone's refusal. It names them now.
- A folder of the check file's name no longer counts as the file. Where rclone's own check fails although the file is on both sides (a filter leaves it out, or there are more files of that name in subfolders), the job now says so instead of "rclone broke off", and that rclone asks for a resync after it.
- **With `check_access: false` under `resync_options` only, a first sync or a resync went without the check file.** It now needs the file too (0.4.0b8 and older have this fault).
- **rclone's variables `RCLONE_CHECK_ACCESS` and `RCLONE_CHECK_FILENAME` were not heeded when the file was looked for before a run.** They now are.
- **With `check_access` and `resilient: false`, a folder that was empty for a while made rclone ask for a resync**, which brings deleted files back. The job now says that the folder is empty or away and waits.
- **A server that took the connection and said nothing could not be given up on:** *Stop* did nothing and `daemon stop` left rclone behind (0.4.0b8 has this too). Both now end it.
- **A drive under `/run/media` that was not mounted was not noticed** on most systems, so a resync could be asked for and would have written onto the system disk (0.4.0b8 and older have this fault). It is noticed now. A folder there that holds files and is no drive is left as it is.

### Changed

- **Where the check file is missing, the window and the log say on which side and give the commands that make it**, ready to copy into a terminal (bash or fish; a button *Copy commands* does it), with `--config` if the job has one. The notification stays short. For a job that has synced before it says to find out first why the file is gone. Where a folder is empty or gone it asks first whether a drive is not mounted, and gives no command for a drive that is known to be away. Where the job has rclone options for its kind of storage, it says that the command for the remote leaves them out. A resync that was only asked for and then stopped during this look is dropped, and the job says so. The program itself never makes or restores it.

## [0.4.0b8] - Beta (2026-12-31)

**Known, not repaired in this version:** on a remote served by rclone itself over SFTP (`rclone serve sftp`), a file with a tab or a line break in its name that was changed on both sides loses the remote's version, without a copy; if both versions have the same size, nothing says so. An ordinary sync does it as well as a resync, and 0.4.0b7 does the same. The cause lies in rclone; with OpenSSH's SFTP server every version was kept. Rename such files.

### Fixed

- **A job with `compare: size,modtime,checksum` (the example config) stood still** where a file had other content on the two sides under the same size and date: every resync broke off, the window said so in rclone's words, and its question found no difference. It now names the files and says what to do: rename each on one side, then resync. No side is offered for them.
- **A resync could replace a version without a copy where a variable of rclone's was set in the environment** (0.4.0b7 has this fault). Two cases:
  - A variable that filters files (`RCLONE_MAX_AGE`, `RCLONE_MIN_SIZE`, `RCLONE_METADATA_INCLUDE`, `RCLONE_EXCLUDE` and the like): **no resync starts now**, and the job names the variable. Take it out of the environment and put the setting into `rclone_options`. Ordinary syncs run as before. (A filter by size, age or metadata in the config has a warning of its own; with `metadata_include` a resync can still replace a file of the same size and date without a copy.)
  - `RCLONE_COMPARE`, `RCLONE_CHECKSUM` and other variables that say how files are compared: the copies now follow them.
- Colour codes of rclone no longer stand in file names, and picking a side in a question that lists no names no longer raises an error.

### Added

- **After a resync that a planned run did by itself, the notification, the job in the window and the Log page name the files that came back**: those that had been on both sides at the last sync and were missing on one since. They are told by folder, with the number in each; the Log page opens a folder's line to the names, and *Open folder* there opens it in your file manager. With each name: whether it was changed meanwhile, and the new name where it had been renamed. So far only their number was said. The program cannot know why a file was missing (deleted, renamed, or a drive that was away), and says so. Where rclone's record of the last sync is gone or cannot be matched to the job (a remote of type `alias`), it says that nobody can tell. Nothing about the resync itself has changed.

## [0.4.0b7] - Beta (2026-12-29)

**Files could be lost: look at your config and your environment if you use 0.4.0b6 or older.** These options of rclone undo a guard, and nothing said so. Who has none of them is not concerned.

**Before you update, if you use `compare_dest` or `RCLONE_COMPARE_DEST`:** new files that were skipped are noted as synced, and the next ordinary run deletes them on this computer or on the other side, also after the line is gone and also with the new version. So, for each such job: stop the daemon (`rclone-bisync-manager daemon stop`), take the line or the variable out, run `rclone-bisync-manager sync JOB --resync` once, then update and start the daemon. This resync also brings back files you deleted since the last run. An identical copy of a file that is already gone lies in the compare folder.

| In the config, or as a variable | What it did |
|---|---|
| `delete_excluded`, `RCLONE_DELETE_EXCLUDED` | **A run that carried a change over deleted nearly all other files, on both sides,** past `max_delete`, and could be called a good run. |
| `resync_mode` under `rclone_options` or `bisync_options`, `RCLONE_RESYNC_MODE`, `RCLONE_RESYNC` | Every run was a resync. With `path1` (and with `RCLONE_RESYNC`) what you had changed on this computer was replaced by the remote's version, without a word and without a copy; with any mode a deleted file came back. |
| `compare_dest`, `RCLONE_COMPARE_DEST` | A new file that lay in that folder too was not copied to the other side, and at the next run deleted where it was made. Called a good run. |
| `RCLONE_FORCE` (`force` in the config did nothing) | Switched `max_delete` off: any number of files could be deleted. |
| `check_sync: only`, `RCLONE_CHECK_SYNC=only`, `RCLONE_DRY_RUN` | Every run synced nothing, and was called a good run. |

- **All others, until you update:** take these lines out of the config and reload it; `resync_mode` may stand under `resync_options`. Take the variables out of the environment and restart the daemon.
- **From this version on** none of them reaches a sync, and the window says where one stands. `resync_mode` counts for resyncs only. `RCLONE_DRY_RUN` makes every job a dry run that is called one.
- **After `check_sync: only` or `RCLONE_CHECK_SYNC=only`** the first real sync carries over everything that was changed and deleted meanwhile, on both sides; `max_delete` applies.

**Known, not repaired in this version:** with a filter by age or size (`min_age`, `max_size` and the like), a file that was changed on both sides can lose the change made on this computer: the other version is written over it, without a copy, and the run counts as good. The program warns about such filters when it reads the config. 0.4.0b6 does the same. Filter by name (`exclude`) where you can.

### Added

- **A connection that goes away in the middle of a run is told.** rclone often does not fail then, it waits, and the other jobs with it. The window says since when nothing has moved and that the other side does not answer; after five to nine minutes there is one notification, taken back when it can be reached again. A slow line, one very large file or a server at work raises no notification.
- **Clouds that keep no file times** (Mega, Seafile, Zoho, WebDAV `other`, some FTP): a file changed without a change of its size is not synced, and the run counts as good. The window now says so at such a job, with what helps, and one notification does.

### Fixed

- "Nothing has moved for 5 minutes" counted only while a window was open, and it was also said while one large file was moving.
- **A login that had to be renewed while the network was away was called a refused login**, and the job waited for you instead of trying again by itself.
- **A resync in which the version on the remote wins** (`resync_mode: path1` in the `resync_options`, or chosen in the window) left a job standing still with "Every file was changed" where the remote keeps times in whole seconds (SFTP, HiDrive, WebDAV and others). A further resync did not help. The manager now tells rclone to look at whole seconds in such a run (`--modify-window`).
- The first config that the window writes had none of the settings of the example: no `max_delete: 5`, no `retries_sleep`, no excludes. It has them now.
- A key with `=` or a blank in it, like `resync-mode=path1:`, got past every check of the options. It is an error now, with what to write. One such key, also in a job that is switched off, keeps the daemon from starting, and all jobs stand still until it is corrected.
- Where a library of the system is missing the window named PySide6 or libxcb-cursor0, also when those were there. It now names the one that is missing.
- An address that does not exist, and a login that is refused, now say that `rclone config` corrects them, also at a job's first sync.

### Changed

- **The example config is much shorter.** `compare` with `checksum` is gone, which read every file in full at every run; `retries_sleep: 30s` is new, without which a file that is still being written leads to a resync; `max_delete` is 5 like in the README; lock files of Office and LibreOffice are excluded, `*.log` no longer. Your own config stays as it is; it is worth a comparison.

### Documentation

- Installation on Debian and Ubuntu: the packages come first and are complete, and one has to log in anew once. The quick start and the example say that no copy is kept of a file you delete.
- What `max_delete` means, what to set in a container (`max_lock`), and which rclone options need care.

## [0.4.0b6] - Beta (2026-12-29)

### Added

- **On PyPI:** `pip install rclone-bisync-manager` works (#3). Releases are uploaded by a GitHub workflow.
- A new logo: two sides, and what they have in common. The arrows in the top bar stay.
- **First start without a config:** the window writes an example to change; its job is switched off. An existing file is never replaced.
- **Start at login**, a box on the Program page.
- **After an update** the window says that the version from before still runs, and restarts both on a click.
- A daemon that has stopped is announced, and the icon's menu starts it. One that does not answer is called that.
- A run in which nothing has moved for 5 minutes says so, and that the other jobs wait.
- **A window.** `rclone-bisync-manager-tray` opens it: each job with its state, its last good run, and where one stands still the reason and what to do. The tray icon is optional now. Autostart entries should add `--background`, else the window opens at every login.
- **"Delete them on the other side too"** after `max_delete` stopped a job: shows the files, then allows these deletions and no others. The tray's "Force Sync" switched the guard off altogether; it is gone from the tray, `sync JOB --force-bisync` stays.
- **"Bring the files back" and "Fill it from ..."** instead of a bare "Resync", which ran without a question. All of them compare first, name the files and ask; so does stopping the daemon.
- **Notifications have a button** that opens the window at the job, while the window or the icon is running.
- **The Log page shows the last runs of each job**: why one failed, which files were copied, updated or deleted and where, what a running sync is doing, and a search for a file by its name. "Copy this run" is for a question to somebody else. The last 20 runs per job in which something happened are kept in `~/.local/state/rclone-bisync-manager/runs/`, at most 5,000 names each. rclone is run with `-v` for that where the config does not say how much it logs; with `redirect_rclone_log_output` its log file grows faster.
- **Pause all**, in the window, in the icon's menu and as `daemon pause [--hours N]` and `daemon resume`. A running sync finishes, what you ask for still runs, and each job that was due meanwhile runs once afterwards. It outlives a restart of the daemon.
- **A resync says what it will do before you say yes**: why it is needed, which files differ (with the dates and sizes of both versions) and which version stays, which files come back, and a choice of the side that wins. The names come from a dry run of rclone. A job that needs a resync says so and why, instead of "Failed" or "Not synced yet"; afterwards the notification and the Log page tell why there was one and what came back. A choice holds until the resync has come through, also when it is cut off.
- **Where the remote keeps no file times** (WebDAV with `vendor = other`), a resync that nobody asked for waits for your choice if files differ. It used to take the remote's version, newer or not.
- **Files that are there in two versions** (both sides had changed them) are named at their job until one of the two is gone.
- **The icon is drawn for the size of a top bar**: larger, bolder arrows, and a sign in the middle where something is held or needs you.

### Changed

- **The window and the icon use Qt (PySide6) instead of GTK 3.** `pip install "rclone-bisync-manager[tray]"` is enough, nothing is compiled; `Pillow`, `PyGObject`, `CairoSVG`, GTK and AppIndicator are not needed any more.
- **pip: what the window and the icon need is an extra, `[tray]`.** The daemon and the command line install without Qt. The AUR package is not affected.

### Removed

- **The settings window.** It has not opened since March, and a save dropped the comments and some options of the config file. The config file opens in your text editor.
- `--enable-experimental` does nothing any more; it is still accepted.

### Fixed

- **A file changed on both sides** is told by a notification, with the names of both versions, and the icon is amber until one of the two is renamed or gone.
- **A failure is shown only for the folders it happened with.** After a corrected config a job still showed the old one, also that the right folder was empty.
- **Warnings about the config reach the window**, not only the log: after a reload and on the Program page. New among them: two jobs with a folder in common.
- A schedule with six parts is an error; the sixth was taken for seconds, and the job ran each second.
- Links that rclone leaves out are named on the Log page, which said that both sides were the same.
- What you start in the window is answered there when it is over, the view follows the job, and a config error is brought into view. A message too long for the line at the foot opens as a dialog.
- Without a config the window says that nothing is set up yet, instead of a failed start. A start with a faulty config names all errors, a tab in the file is called one, and a mistyped folder is not called an unmounted drive.
- What to do about a folder emptied on purpose stands at the job.
- **`--force-bisync` lifted the limit for deletions for jobs that were not named** (`sync --resync a --force-bisync`, or no name at all). It needs the names after `sync` now, and holds for those only.
- **The same setting twice in one block** is an error that names both lines; the later one used to win without a word.
- `rclone_remote: "cloud:"` with a colon at the end was taken, and the files went to a new folder in the cloud. It is an error now that says what to write.
- A changed file that `exclude_from`, `include_from`, `filter_from` or `files_from` names resyncs the job first, as other changed filters do. Its files were reported as deleted.
- A run that was waiting when the daemon stopped is done after the next start; it was forgotten, and the job shown as in sync.
- Commands for the running daemon refuse a `--config` other than its own and options they would drop. A new `log_file_path` holds from the reload on.
- **With `~/.cache` emptied and a drive away, the empty folder was filled from the other side**, and files changed there meanwhile were lost once the drive was back. The job now waits and asks: the list of runs on the Log page still knows that it had files. Two full sides, a new job and a changed filter go on as before.
- **The example config** says what each line means, where the name of the remote comes from, how a job is switched on and what to press then, with schedules to copy.
- *Pause all* is called *Pause all until…*: it asks for how long first, and looked as if a click paused at once.
- **A click on a job in the icon's menu syncs it** (*Sync photos now*), where it is well; one that is running or needs you opens the window, as before. The lines keep the order of the config file.
- The icon's menu says *Open Rclone Bisync Manager* instead of *Open window*.
- The log names the way in a terminal again when deletions are held back.
- **A run that was cut off is not "in sync" any more:** when the program was stopped or the computer went off in the middle of a sync, the job showed the good result of the run before and waited for its next planned time, although files were missing on the other side. It now says so and goes on by itself at the next start.
- **A job with `dry_run` said "In sync"** although nothing was carried over. It is called a dry run now, also in the heading, on the Log page and before the yes to a question.
- **Two jobs of the same name in the config:** the first was dropped without a word. It is an error now that names both lines.
- **Files changed on both sides were announced as deleted.** Both versions had been kept.
- Files whose names begin with "- " were missing on the Log page.
- A job with nothing on either side is in sync. With its first files it says that both folders were empty and that it needs one resync; it said that rclone's record was damaged.
- A file that cannot be read or written is named with the reason at the first run, with a notification; before, the job only said that it needs a resync.
- A missing exclusion file and a cloud that rclone does not know are told when the config is read, not only at the next run.
- A filter that is added and taken out again before any run no longer leaves a resync behind.
- ***Sync all now* leaves out jobs that need a resync** and says which: it did the resync without a question, and deleted files came back. *Sync now* at one job and the planned runs do it as before.
- The icon warns too where a job needs a resync.
- Where files are gone on the other side, the button says *Delete them on this computer too…*.
- The Tab key goes through the jobs in the order in which they stand.
- **`add-sync JOB -d` synced for real**, deletions included, although `-d` promises a dry run. It is refused now. So are other options that a command dropped without a word: `--hours` without `pause`, `--config` with `add-sync` and `daemon reload`, and a name after `--resync` that is not among the jobs of the command.
- **`recover` is on unless the config sets it.** A job that was cut off in the middle of a run goes on by itself; without it it could need a resync, which brings deleted files back. Two versions of a file are kept somewhat more often. `recover: false` switches it off.
- **`resilient` is on unless the config sets it.** After a run that stopped because a folder was empty, *Try again* did a resync without a word and brought deleted files back. Now it is an ordinary sync. Where a resync is owed all the same, the job says so before the press.
- **What goes on now decides what the window says.** A job that was syncing or waiting could still show what its last run had left: "a run was missed", "The folder is back", "1 job needs you". The first line of the icon's menu says the state of the whole in a few words; what there is to say of a job stands in its own line.
- A server that went away in the middle of a run could leave a job in need of a resync without a notification. It is told now.
- Mistakes in the config file are named in plain words ("Job 'docs': there is no setting called shedule. Did you mean schedule?"), and a job that was taken out stands among the changes that are not in force yet.
- The heading and the main buttons stay in place while the jobs are scrolled.
- A daemon that systemd starts and that cannot start because of its config sends a notification.
- No *Delete them on the other side too…* where every file is gone: rclone refused it after the yes. The README says what to do when a folder was emptied on purpose.
- A job whose folders were changed in the config is "not synced yet with these folders", no longer "in sync". A new job with nothing on either side says what to do. A folder that is missing on the other side is called that at the first run, with a notification. A config that cannot be read names the line, also at the start of the daemon.
- *Try again* no longer uses up one of the tries that go by themselves while the other side is away. The heading does not say "in sync" while a file is there in two versions.
- **Words that promised something else before the click:** clearing a lock says when a resync follows instead of an ordinary sync; *Resync…* on an empty side warns of a drive that is away, and says where it cannot help; stopping the daemon says that opening the program starts it again; *next try 18:08* instead of *tried again at 18:08*, and no time while everything is paused.
- **"In sync" says as of when**, and beside it stands what a run of the last day deleted, a planned run that was missed while the program was off, and files in two versions. The icon has a sign of its own (three dots) while a job waits for its next try or was never synced, instead of the plain arrows.
- **A job that waits for its next try** keeps that over a restart of the program.
- **A cloud name that rclone does not know** is called that, with the names there are, instead of "the next run tries again".
- **Filling an empty folder** names the files that will come, where the question showed an error of rclone's.
- **A resync after every file was changed** says why it is offered, shows the seconds where both dates are close, and opens both versions of a file.
- **Plain words:** rclone's own lines are in the log and no longer in the window and the notifications where ours say the same. A stop because of many deletions is not called a failure, and a finished resync says that both sides are the same again.
- The notification about deleted files no longer sounds as if *Pause all* brought them back.
- **Nothing starts the program at login:** the window says so once and offers it.
- *Open config file* says that it opens the file and what to do next, and when no program does.
- **"Log in again…"** where the login to a cloud has run out: rclone opens the browser, and only the new token is written into `rclone.conf`, with a copy of the file kept beside it.
- **The other side was not to be reached:** the job is tried again after 5, 15 and 60 minutes instead of at its next planned time, and a notification comes only when the last try fails too.
- **"Stop this run…"** where nothing has moved for minutes; the other jobs then go on.
- **A changed config with an error stops nothing any more:** the settings from before go on, and you are told which lines are not in force.
- A daemon that does not answer can be ended and started anew from the window.
- A config that was repaired after an error is read again by itself. A file that was only touched no longer counts as changed; an older one put back does.
- A computer clock that was wrong when the daemon started no longer leaves the next run years ahead.
- A folder that is back is called back before the next run. A notification about a trouble is taken back once the job is well.
- Errors at the start are told in a sentence, not as a Python traceback.
- **The window says why a job failed**, where it only said "stopped with an error" or "a retry will not help": the other side cannot be reached, the login is refused, a disk is full (and which), every file of one side was changed. A resync that is needed but failed says so too, with the reason.
- **A full disk of the program's own files** no longer leaves "In sync" standing while no job can run.
- **Every file changed on one side** (a server that resets the dates, say): the window leads to the resync that ends it.
- Notifications no longer hand out commands such as `--force-bisync`, which lifts the limit for all deletions; they stand in the log.
- **A run that was cut off no longer leaves the job locked.** rclone keeps its lock file when it is killed (crash, power cut), and without `max_lock` it refuses every later run for good; the window told people to delete the file by hand. The manager now notes which rclone it starts. If that one has ended for certain, its lock is cleared and the job runs. If an earlier rclone still works, the job waits for it and then runs by itself. If neither can be told (another computer, a container, rclone started by hand, a copy with `inplace`), nothing is cleared and the window offers "Clear the lock and run…".
- **"no good run yet"** at a job with good runs, after an update from 0.4.0b5.
- **The window killed the daemon it had started, a minute later**, and a start from a terminal did not come back, where the desktop session is run by systemd (GNOME, KDE). The daemon took systemd's `INVOCATION_ID`, which such a session hands to every program, for a sign that it is a service itself, and stayed in the foreground. It now looks whether systemd started this very process (`SYSTEMD_EXEC_PID`), and the window never kills a start that takes long.
- **A resync could lose the remote's version of a file without a word.** Where both sides differed and the remote's version was the older one, it was overwritten; only local files had a backup. The remote's versions of files that differ are now copied to `<local_base_path>/.rclone-bisync-backups/<job>/<timestamp>-remote/` before a resync, and the notification names the replaced files of both sides. If they cannot be copied (no room, no connection), the resync does not start and you are told. The same goes for a file that `max_size`, `max_age` and the like hide on one side only: rclone writes over it without a backup. A resync may therefore take longer and need local disk space.
- **A job on the base folder itself (`local: .`) had no backup of files a resync replaced.** They now go to `~/.local/state/rclone-bisync-manager/backups/<job>/`. Where that lies inside a synced folder too, the resync does not start until `backup_dir1` and `backup_dir2` are set in the job's `resync_options`.
- **With `resilient`, a job stood still after a change of the filters file, or when it had been empty.** rclone calls these errors retryable although only a resync helps; the job now resyncs.
- **A job that stood still did not say why.** When rclone's `max_delete` guard stopped a run, or a lock was left behind by a power cut, the log blamed the options in the config and no notification came. Both are now explained in a notification, with what to do; so is any other failed run. Said once, not at every run.
- **`sync` exited 0 after a failed bisync.** It exits 1 now and names the jobs. One failed job no longer keeps the jobs after it from running.
- **`dry_run` inside `rclone_options`, `bisync_options` or `resync_options` was dropped without a word and the job synced for real.** The job is a dry run now. If such a line is in your config, that job stops changing files until you remove it.
- **A resync that became due while a sync was running was forgotten** when that sync ended (filters changed and reloaded in the middle of a run).
- **Warning about size and age filters** (`max_size`, `min_age` ...) when the config is read: a file that crosses the limit on one side counts as deleted for rclone and can be overwritten. The README has a new section on what the manager does not protect you from.
- **A notification when a run deleted many files** on one side: 50 or more, or at least 3 and half of the share that `max_delete` allows. All names are in the log. Renamed files do not count.
- **A CPU limit hid failures on Debian and Ubuntu.** Their `cpulimit` always exits 0, so an aborted sync counted as completed. `cpulimit` now watches rclone instead of starting it.
- **A full disk ended the daemon** at the next scheduled run. It goes on and tells you.
- **Failures before rclone starts were only logged** (`check_access` markers missing, rclone not found). They are told and shown in the status.
- **A missing `local_base_path` (drive not mounted) kept the daemon from starting, or in limbo after a reload.** It is no longer an error of the config: the jobs wait and go on when the folder is there.
- **`sync JOB --resync`** without a second name was an ordinary run. It resyncs the named jobs.
- **A missing `exclusion_rules_file` meant syncing without its rules**, so excluded files were uploaded, with only a line in the log. No job runs without the file now; you are told, and the jobs go on when it is back. If your config names a file that never existed, create it (it may be empty) or remove the line.
- **`force_resync` and `force_operation` in the config do nothing**, and never did in the last versions. Reading the config says so now; the README named them as if they worked.
- **Runs with Python 3.10 and 3.11** too (Debian 12, Ubuntu 22.04). With 3.10 a lock left behind on a computer in UTC is recognised too.
- **An rclone older than 1.66 is named as the reason** (Debian and Ubuntu LTS ship one). The job failed with "unknown flag: --resync-mode".
- **The two spellings of an option (`max-size`, `max_size`) are one option everywhere.** Before, a job's option did not replace the general one in the other spelling: rclone was given both. `check-access` with a hyphen did not switch on the manager's own check. The same option twice in one block, in two spellings, is refused when the config is read. **If you wrote a general `exclude-from` (or `filter-from`, `include-from`, `files-from`) and a job's `exclude_from` in the other spelling, rclone used both files; now the job's replaces the general one**, as the README says, and the job resyncs once.
- **Two jobs that rclone cannot tell apart are not synced, and you are told.** That is so when the names of both folders differ only in blanks, `:`, `?`, `*` against `_`, or in `{braces}` and what is in them: rclone keeps one record for both, and the jobs stood still with "too many deletes". Rename a folder, or give one job its own `workdir` in its `rclone_options`.
- **With `copy_links`, `skip_links`, `one_file_system` or a `local_...` option, many deletions were not told**, and a drive that was away was not noticed after a loss of the state file.
- **Local files replaced by a resync that was stopped or killed are named** when the next resync starts.
- **A changed filter was not noticed** where `bisync_options` and `resync_options` both hold it and only the first changed.
- **Some jobs resync once after the update:** those that write some filters with `-` and others with `_`, and those with different values for one filter in `bisync_options` and `resync_options`.
- **A changed `hash_filter`, `metadata_exclude` and the like, `ignore_case` or `max_depth` leads to a resync**, as other filters do. If you use one of them, the job resyncs once after the update.
- **Two daemons, or none, could run** when two were started in the same moment (seen about once in 100 starts on a busy computer).
- **A second backup target for a folder that is already synced starts.** The first job's record was taken for its own; so was that of a job whose name differs only in emoji, `+`, `#` or Hindi and Thai vowel signs.
- **`daemon stop` during a transfer is not told or recorded as a failed sync** any more.
- **A drive that was not mounted could cost files on the other side.** Its empty folder was refilled by an automatic resync; when the drive came back, its old files overwrote newer ones and new files were deleted. A job that had files is no longer resynced, and its local folder no longer made anew, while one side is empty or missing: it waits, you are told once, and it goes on by itself when the files are back. To fill an empty side on purpose, ask for the resync yourself (`sync JOB --resync JOB`, or "Fill it from ..." in the window).
- **A resync or sync asked for while the job was running was answered OK and dropped.** It comes right after now; a resync also replaces a waiting run.
- **More than 50 jobs due at the same time**: those beyond the 50th were dropped until their next time. They wait now.
- **A program that connected to the daemon and said nothing blocked all requests.**
- **A drive that went away between the question about a resync and its run** was not noticed: the files were written below the mount point. The resync looks again when it starts, and stops.
- **After a crash of the daemon the tray stayed on "not running"**, also when it ran again, and did not offer to start it.
- **"Last sync" was the last attempt, failed or not.** The last good run is shown apart from it.
- **A job taken out of the config kept the icon red**, and a schedule taken out left its next run in the status.
- **`rclone-bisync-manager sync` ignored `dry_run: true` in the config** (of a job and the global one) and synced for real; only the daemon and the flag `-d` respected it.
- **First `sync` failed with exit 1** when `redirect_rclone_log_output` was on and the daemon had never run: rclone does not create the folder of its log file. The manager creates it now.
- **The reason of a failed run was lost:** only rclone's exit code was reported. What rclone said last is now in the error.
- **`dry_run` on a job that never synced reported a fatal error** every time: the bisync after a dry resync has no listings to work with. It is left out now.

## [0.4.0b5] - Beta (2026-11-04)

### Fixed

- **False ERROR on every daemon stop:** `Error handling client request: [Errno 9] Bad file descriptor`. Shutdown closed client connections while a request (typically the tray's STATUS poll) was still being answered. Shutdown now waits up to 2 s for in-flight requests and then shuts connections down instead of closing them under their handler; a request ended that way is logged as INFO.

## [0.4.0b4] - Beta (2026-11-04)

### Fixed

- **Data loss on automatic resync.** A bisync aborted with exit 7 was always followed by a resync, although with `--resilient` rclone exits 7 on transient errors too and says the run is retryable without `--resync`. The resync ran as plain `--resync` (= `--resync-mode path1`, the remote), so local edits not yet uploaded were replaced by older remote copies without any notice. Now a resync is scheduled only when rclone's own output says one is needed — `Must run --resync to recover`, or missing prior listings (which rclone calls retryable under `--resilient`, although no retry can create them, e.g. after a job's `remote` or `local` changed). A retryable abort is retried; three in a row raise a desktop notification; an exit 7 with no verdict is not resynced and raises one too.

### Changed

- **Resync defaults:** unless a job configures them, a resync runs with `--resync-mode newer` and `--backup-dir2 <local_base_path>/.rclone-bisync-backups/<job>/<timestamp>`; every replaced local file is logged and the resync ends with a desktop notification (`notify-send`; a failed delivery is logged). Option keys are recognised in either spelling (`resync_mode` / `resync-mode`), and no backup dir is used where any job's path would contain it.

## [0.4.0b1] - Beta (2025-02-03)

### Changed

- **Packaging:** Tray is now part of the main app. Single package provides both `rclone-bisync-manager` (daemon/CLI) and `rclone-bisync-manager-tray`; separate tray package is deprecated.
- **AUR:** `rclone-bisync-manager-git` installs tray desktop file and icon, and adds tray dependencies (python-pillow, python-gobject, python-cairosvg) and optdepends (libappindicator, gtk3, libnotify). `rclone-bisync-manager-tray-git` is no longer needed.

### Project

- Version set to `0.4.0b1` (beta 0.4).

---

## [0.3.0b1] - Beta (2025-02-02)

First beta release. Suitable for production use with backups; please report bugs.

### Added

- **Log rotation:** Configurable log rotation via `log_rotation_max_mb` and `log_rotation_backup_count` in config; uses Python's `RotatingFileHandler` instead of a custom file logger.
- **Environment helpers:** New `env_helpers.env_dir()` for consistent resolution of XDG and override paths; empty environment variables are treated as unset and fall back to defaults.
- **CLI version:** `--version` / `-V` flag prints version from `pyproject.toml` (via `importlib.metadata`).
- **Automated tests:** 42 pytest tests covering env helpers, config schema, scheduler (including missed jobs), sync state store, status protocol, runtime paths, status server, sync exit handling, and utils. Run with `pytest tests/ -v`.
- **Pre-commit hook:** Optional `githooks/pre-commit` runs pytest; install with `git config core.hooksPath githooks` (see DEV.md).
- **README:** Table of contents; "Setting up rclone (fresh system)"; development section; disclaimer on data loss and backups.

### Changed

- **Logging:** Config wrapper now correctly syncs `log_file_path` from `config.yaml` after validation; `Config.set_config_file` only initializes logging paths when config is not yet loaded.
- **Paths:** All path resolution (config, runtime, cache, state) uses `env_dir()` so that empty `XDG_*` or `RCLONE_BISYNC_MANAGER_RUNTIME_DIR` do not produce relative paths; fallback to user home is consistent.
- **README:** Restructured into Features, Requirements, Installation, Quick start, Configuration, Usage, System tray, Paths and environment, Desktop integration, Systemd service, Error handling and logging, Status server, Development, License. Corrected systemd service to use `rclone-bisync-manager` (not `.py`) in ExecStart/ExecStop.
- **DEV.md:** Cleaned up for clarity; Fish shell setup and debugging tips clarified.
- **TODO.md:** Trimmed; completed items moved to "Completed (reference)"; beta readiness checklist updated.

### Fixed

- **Scheduler:** When `run_missed_jobs: true`, the next future run no longer overwrites the already-scheduled missed run; missed jobs are now executed as intended.
- **Logging:** `ensure_log_file_path()` and tray `open_log_folder()` now check for non-empty directory to avoid misleading behavior.

### Project

- Version set to `0.3.0b1`; PyPI classifier `Development Status :: 4 - Beta`.
- Single source of truth for version: `pyproject.toml` `[project] version`.

---

## Earlier (alpha)

- **0.2.0a1** and prior: Alpha releases; initial daemon, tray, scheduler, and rclone bisync integration.

[Unreleased]: https://github.com/Gunther-Schulz/rclone-bisync-manager/compare/v0.4.0b9...HEAD
[0.4.0b9]: https://github.com/Gunther-Schulz/rclone-bisync-manager/compare/v0.4.0b8...v0.4.0b9
[0.4.0b8]: https://github.com/Gunther-Schulz/rclone-bisync-manager/compare/v0.4.0b7...v0.4.0b8
[0.4.0b7]: https://github.com/Gunther-Schulz/rclone-bisync-manager/compare/v0.4.0b6...v0.4.0b7
[0.4.0b6]: https://github.com/Gunther-Schulz/rclone-bisync-manager/compare/v0.4.0b5...v0.4.0b6
[0.4.0b5]: https://github.com/Gunther-Schulz/rclone-bisync-manager/compare/v0.4.0b4...v0.4.0b5
[0.4.0b4]: https://github.com/Gunther-Schulz/rclone-bisync-manager/compare/v0.4.0b3...v0.4.0b4
[0.4.0b1]: https://github.com/Gunther-Schulz/rclone-bisync-manager/compare/v0.3.0b1...v0.4.0b1
[0.3.0b1]: https://github.com/Gunther-Schulz/rclone-bisync-manager/compare/v0.2.0a1...v0.3.0b1
