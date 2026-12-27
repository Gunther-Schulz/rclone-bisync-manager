tray; sleep 4; closemenu; dead() { kill -9 $(cat /tmp/t/run/rclone_bisync_manager.lock); echo "Daemon crashed unexpectedly: disk full" > /tmp/t/run/rclone_bisync_manager_crash.log; }
say "a daemon that died"; dead; sleep 5; menu | head -2; win | head -9; shot dead
say "start from the window"; win click "Start the"; sleep 4; win | head -6
say "died again, started from outside"; dead; sleep 5; menu | head -1; rbm daemon start | tail -1; sleep 3; menu | head -1
say "stop asks"; win click Program; win click Stop; sleep .7; shot stop; win | tail -5; key Tab Return; sleep 6; win | head; menu | head -1
say "TERM ends it"; kill $TRAY; sleep 2; pgrep -fc system_tray; ls /tmp/t/run
