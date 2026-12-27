# the example of the README of 0.4.0b5, with folders that are here
mkdir -p "$D/local/Documents" "$D/cloud/backup/documents"; echo x > "$D/local/Documents/a.txt"
cat > "$CFG" <<Y
local_base_path: $D/local
sync_jobs:
  docs:
    local: Documents
    rclone_remote: cloud
    remote: backup/documents
    schedule: "0 * * * *"
rclone_options:
  log_level: INFO
  exclude: ["*.tmp", "*.log"]
bisync_options:
  conflict_resolve: newer
  conflict_loser: num
Y
tray; sleep 4; win click "Sync now"; sleep 5; shot one; win; win click Program; sleep .4; shot program
