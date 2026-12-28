# Start without a config opens the window; a start by systemd that fails is told once (LIMIT=75)
rm -rf /tmp/t/home/.config/rclone-bisync-manager; tray --background; sleep 6; notes; menu; menu click "Start the daemon"; sleep 3; win | head -4; closemenu; shot start
kill $TRAY; sleep 2; setup.sh >/dev/null 2>&1; echo "x: [" >> $CFG
say "as a service, broken config, twice"; for i in 1 2; do bash -c 'export SYSTEMD_EXEC_PID=$$; exec rclone-bisync-manager daemon start' | tail -1; sleep 1; echo "notes: $(notes)"; done; shot service
