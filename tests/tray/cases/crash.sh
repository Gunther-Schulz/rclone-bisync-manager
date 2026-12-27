tray; sleep 3; closemenu; dead() { kill -9 $(cat /tmp/t/run/rclone_bisync_manager.lock); echo "Daemon crashed unexpectedly: disk full" > /tmp/t/run/rclone_bisync_manager_crash.log; }
say "a daemon that died"; dead; sleep 5; menu | head -4; menu | tail -3
say "start from the menu"; menu click "Start"; sleep 4; menu | head -2; menu | tail -2
say "died again, started from outside"; dead; sleep 5; menu | head -2; rbm daemon start | tail -1; sleep 4; menu | head -2; menu | tail -2
say "the tray goes, the daemon stops in order"; kill $TRAY; sleep 1; ls /tmp | grep -c tray-icon; rbm daemon stop; sleep 4; ls /tmp/t/run | grep rclone; tail -2 /tmp/t/home/.local/state/rclone-bisync-manager/logs/rclone-bisync-manager.log
