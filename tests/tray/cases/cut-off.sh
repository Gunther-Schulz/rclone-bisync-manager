# everything is killed in the middle of a sync, during a pause; what window and icon say at the next start, and that it goes on after the pause
tray; sleep 3; rbm add-sync photos papers music; sleep 6; rbm daemon pause; touch /tmp/t/slow; win click photos/Sync; sleep 2; win | head -1
pkill -9 -f rclone-bisync-manage[r]; sleep 1; rm -f /tmp/t/slow; : > /tmp/t/calls
say "started again, still paused"; tray; sleep 6; win | head -20; shot cut; menu | head -5; cat /tmp/t/calls; echo "(calls)"
say "resumed"; win click Resume; sleep 5; win | head -1; cut -c1-70 /tmp/t/calls; shot after
