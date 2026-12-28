# TODO

## Development

- **Dropped (2026-12-28): a form in the window to add, change and remove a folder.** Too much, and it can become brittle. The way is the config file with good comments, opened and reloaded from the window.
- **Dropped (2026-12-28): keep what an ordinary sync deletes or overwrites, and bring it back from the window** (`--backup-dir1/2`). Many clouds keep backups of their own, and this program does not rebuild what rclone or a cloud lacks, nor put anything of its own into the cloud (see DEV.md, Scope). The local branch `kept-files` (2b7bf4e) stays unmerged. The copies before a resync stay as they are. Found there, all with made-up folders and servers, no real cloud:
  - 15 kept-cases in both settings, 30 results, all KEPT, on an earlier state of that branch: a local folder, SFTP, WebDAV, S3, crypt over a folder, S3 and WebDAV, three kills in the middle of deletions, a full disk, conflicts, no place, a place that cannot be written to.
  - The cases that lose files silently (see below: option-back and the others, with option-back-updated 8 cases, 16 results): each version that was lost is then in a kept folder on the other side. In option-back, option-back-updated, remote-name-back-sftp, base-moved-back and workdir-back the restored file still does not arrive here. Whether the window shows it in these cases was not looked at.
  - rclone breaks off with "Must run --resync" where it cannot write to the kept folder, so the place is tried before. S3 copies and deletes instead of moving; the branch counts that rightly in the Log page.
  - Never done: all trials on the last state (stopped), the window's list, single file and emptying (the hidden desktop's case did not get into the menu), README and CHANGELOG.
- **Dropped until a user asks for them:** "Keep this one" for a file in two versions (delete the other by hand), pausing one folder ("Pause all" does it).
- **Wish, not built (decided 2026-12-28): sync at a change**, soon after a save. A run compares everything on both sides, also for one changed file; measured in use: 12 s for 130 files, 37 s for 35,000, 11 minutes for 480,000. A quick copy of the one file overwrites without a word what the other side changed meanwhile, where bisync keeps both versions (tried with 1.76.1); doing it safely would be a sync engine of our own (DEV.md, Scope). Until then: a click on the job in the icon's menu. **Look again when** rclone can take single changed files over in both directions without overwriting the other side.

- [ ] **Postponed:** Implement separate filter files per job.
- [x] **False ERROR on every shutdown** (fixed in 0.4.0b5): `Error handling client request: [Errno 9] Bad file descriptor` after every "Daemon shutdown complete" — the server's cleanup closed connections a `handle_client` thread was still answering (reproduced by `test_shutdown_during_a_request_logs_no_error`). Shutdown now drains in-flight requests up to 2 s, then shuts connections down instead of closing them; an OSError during shutdown is INFO.
- [x] **Tray status refactor:** Single source of truth for icon/menu; paint from poll thread’s stored status only (no UI re-fetch). `_get_status_path`, status window on open, and `start_daemon` “already running” now use `state.last_status` under lock. `get_daemon_status()` only used at startup to populate `last_status`.

---

## Status server / payload architecture

Current behavior: every STATUS response includes full `current_config` (entire config schema) and full per-job definitions (local, remote, schedule, rclone_options, etc.) plus runtime state. For typical configs this is fine; the README note may overstate the risk.

**Better architecture (no code yet)**

- [ ] **Status = runtime only:** Change STATUS response so it does **not** include full config or full job definitions. Include only: version, pid, running, shutting_down, in_limbo, config_invalid, config_error_message, currently_syncing, queued_paths, config_file path, log_file path, sync_errors; and per job **only** last_sync, next_run, sync_status, resync_status, hash_warnings (no local/remote/schedule/options). Payload size then largely independent of config size.
- [ ] **Full config elsewhere:** Tray/CLI get full config when needed from: the config file path (client reads from disk); polling stays small.
- [ ] **Server:** In `generate_status_report`, stop setting `status[sp.CURRENT_CONFIG]` and stop putting `model_to_dict(value)` (full job) into `status[sp.SYNC_JOBS][key]`; only add per-job runtime fields (last_sync, next_run, sync_status, resync_status, hash_warnings). Job keys/list can stay so client knows which jobs exist.
- [ ] **Tray/CLI:** Where status is consumed, stop relying on status for job names/labels or full config; use the config file for display/editing. Verify status window, menu, and `daemon status` still have what they need (paths and runtime state from STATUS; details from config).


---

## Left open by the trials (`tests/trials`, 2026-12-27)

None of these loses a file.


- [ ] **A setting changed and changed back, or the caches gone while a drive is away, can lose files silently** (README, "What it does not protect you from"; cases option-back, remote-name-back-sftp, base-moved-back, workdir-back, names-swapped-away, pair-back-away). Emptied caches alone are repaired: the run history of the Log page is a reason to ask (caches-gone-away); it is not where the history is gone too or the job was renamed. Idea for the others, not tried: resync a job whenever its folders, `workdir` or an option that changes the listing's name differ from its last run. A folder of its own for each job's listings was tried and given up (28a4885): it lost files in five kinds of cases that this version keeps, see `tests/trials/RESULTS.md`. The record of the last run outside the cache, together with what the run was made with, was tried on branch `state-record` (0184e7c) and given up after two readings: it kept all of these cases but lost files in rarer ones that this version keeps. Before a new attempt read RESULTS.md there; its cases (state_cases, reader6_cases, reader7_cases) have to pass.
- [ ] **A replaced local file nobody can read blocks every later resync** of its job until it is moved out of `local-pending`; told (case unreadable-local).
- [ ] **rclone's own environment variables** (`RCLONE_MAX_SIZE`, `RCLONE_FILTERS_FILE` ...) are a second place for options that the manager does not read, except for the folder of the listings: a changed filter there leads to no resync.
- [ ] **A second daemon starts with another `XDG_RUNTIME_DIR`.** rclone's lock kept the two apart.
- [ ] **The same two folders under a new job name, with one side empty, wait for a resync by hand**, because rclone's old listing says there were files. On purpose: after a loss of `sync_state.json` a drive that is away looks the same.
- [ ] Suspected, not shown: with `download_hash` on a remote that has times but no hashes, two versions of the same size and time are not told apart by the copy before a resync (copying everything would need the space of the whole remote); an rclone that hangs holds up all jobs without a notice; another program with the old PID is taken for the daemon; a job name with a slash.
