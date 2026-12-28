# the daemon dies while only the icon is there; the config breaks and is repaired; a notification outlives its cause (LIMIT=150)
tray --background; sleep 5; rbm add-sync photos papers; sleep 5; menu
say "killed: a notification, and Start in the menu"; kill -9 $(cat $XDG_RUNTIME_DIR/rclone_bisync_manager.lock); sleep 12; notes; menu; shot gone
menu click "Start the daemon"; sleep 6; menu | head -3; closemenu
say "stopped on request: no notification"; rclone-bisync-manager-tray >/dev/null 2>&1; sleep 2; win click Program; win click Stop; sleep .5; key Tab Return; sleep 8; notes; win click Start; sleep 5
say "broken config, repaired: goes on by itself"; cp $CFG /tmp/t/good; echo "x: [" >> $CFG; sleep 2; win click Jobs; win click "Reload config"; sleep 3; win | head -6; cp /tmp/t/good $CFG; sleep 7; win | head -6
say "failed, then well: the notification goes"; closemenu; mv $D/local/photos $D/away; rbm add-sync photos; sleep 6; notes; mv $D/away $D/local/photos; sleep 3; win | head -14; rbm add-sync photos; sleep 7; win | head -9; echo "notes: $(notes)"
say "a daemon that does not answer"; p=$(cat $XDG_RUNTIME_DIR/rclone_bisync_manager.lock); kill -STOP $p; sleep 60; win | head -5; shot silent; kill -CONT $p; sleep 12; win | head -4
