# TODO

## Development

- [ ] **Idea: `--backup-dir2` on ordinary runs too**, so that no file a bisync deletes or overwrites is gone. Against it: every normal change and deletion would pile up a copy that nobody removes (a rule for removing them would be needed, which is a new way to lose files), it covers the local side only, and rclone does not back up a file that a size filter hides from it, which is the case it was thought for.

- [ ] **Postponed:** Implement separate filter files per job.
- [x] **False ERROR on every shutdown** (fixed in 0.4.0b5): `Error handling client request: [Errno 9] Bad file descriptor` after every "Daemon shutdown complete" — the server's cleanup closed connections a `handle_client` thread was still answering (reproduced by `test_shutdown_during_a_request_logs_no_error`). Shutdown now drains in-flight requests up to 2 s, then shuts connections down instead of closing them; an OSError during shutdown is INFO.
- [x] **Tray status refactor:** Single source of truth for icon/menu; paint from poll thread’s stored status only (no UI re-fetch). `_get_status_path`, status window on open, and `start_daemon` “already running” now use `state.last_status` under lock. `get_daemon_status()` only used at startup to populate `last_status`.

---

## Status server / payload architecture

Current behavior: every STATUS response includes full `current_config` (entire config schema) and full per-job definitions (local, remote, schedule, rclone_options, etc.) plus runtime state. For typical configs this is fine; the README note may overstate the risk.

**Better architecture (no code yet)**

- [ ] **Status = runtime only:** Change STATUS response so it does **not** include full config or full job definitions. Include only: version, pid, running, shutting_down, in_limbo, config_invalid, config_error_message, currently_syncing, queued_paths, config_file path, log_file path, sync_errors; and per job **only** last_sync, next_run, sync_status, resync_status, hash_warnings (no local/remote/schedule/options). Payload size then largely independent of config size.
- [ ] **Full config elsewhere:** Tray/CLI get full config when needed from: (a) config file path (client reads from disk), or (b) existing GET_CONFIG request. Status window / config editor use that; polling stays small.
- [ ] **Server:** In `generate_status_report`, stop setting `status[sp.CURRENT_CONFIG]` and stop putting `model_to_dict(value)` (full job) into `status[sp.SYNC_JOBS][key]`; only add per-job runtime fields (last_sync, next_run, sync_status, resync_status, hash_warnings). Job keys/list can stay so client knows which jobs exist.
- [ ] **Tray/CLI:** Where status is consumed, stop relying on status for job names/labels or full config; use config file or GET_CONFIG for display/editing. Verify status window, menu, and `daemon status` still have what they need (paths and runtime state from STATUS; details from config).


---

## Left open by the trials (`tests/trials`, 2026-12-27)

None of these loses a file.

- [ ] **WebDAV with the smallest config stops after its first resync** ("all files were changed", told at once; 0.4.0b5 does the same). It works with the options of the example config. Cause not looked into; probably a server that keeps no file times.

- [ ] **`force_resync` and `force_operation` in the config do nothing:** `sync` and the daemon pass False, which overrules them. Decide first whether they should: a lasting `force_operation` switches the deletion guard off, a lasting `force_resync` resyncs at every run.
- [ ] **A request during a run is answered OK and dropped** (`handle_add_sync_request`), a resync from the tray too.
- [ ] **Local files replaced by a resync that was then killed are never named.** Their old versions are in the backup folder.
- [ ] **A vanished `exclusion_rules_file`:** the job goes on without filters and uploads what was excluded; only a log line.
- [ ] **A second daemon starts with another `XDG_RUNTIME_DIR`.** rclone's lock kept the two apart.
- [ ] Suspected, not shown: an rclone that hangs holds up all jobs without a notice; another program with the old PID is taken for the daemon; a job name with a slash.
