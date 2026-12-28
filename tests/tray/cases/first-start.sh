# no config at all, as after the installation (LIMIT=110)
rm -rf /tmp/t/home/.config/rclone-bisync-manager; tray; sleep 6; win | head -8; shot none
say "create"; win click "Create a config"; sleep 7; win | head -8; cat /tmp/t/opened; ls -l $CFG; shot created
say "filled in, reload"; printf 'local_base_path: %s\nsync_jobs:\n  mine:\n    local: photos\n    rclone_remote: cloud\n    remote: photos\n    schedule: "0 6 * * *"\n' $D/local > $CFG; sleep 2; win click "Reload config"; sleep 3; win | head -9
win click "Sync now"; sleep 6; win | head -8; ls $D/cloud/photos | wc -l
say "start at login"; win click Program; win | tail -22; win click "Start at login"; sleep 1; cat ~/.config/autostart/*; shot login; win click "Start at login"; sleep 1; ls ~/.config/autostart
