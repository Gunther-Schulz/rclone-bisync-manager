tray; sleep 3; cp $CFG /tmp/t/good.yaml; bad() { sed -i 's/schedule: "0 6/schedule: "0 99/' $CFG; }
say "crash log written by a daemon that died, then a daemon started from outside"; 
kill -9 $(cat /tmp/t/run/rclone_bisync_manager.lock); echo "Daemon crashed unexpectedly: disk full" > /tmp/t/run/rclone_bisync_manager_crash.log; sleep 3; menu
say "start from the menu"; menu click "Start"; menu click Stop; sleep 1; notes; closemenu
say "from outside"; rbm daemon start | tail -1; sleep 4; st; ls /tmp/t/run/*crash*; menu | head -3; menu | tail -2
menu click "Show Status"; sleep 1; shot e1
