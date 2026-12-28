# rclone's lock in the three states the window can meet (LIMIT=110)
L=/tmp/t/home/.cache/rclone/bisync; tray; sleep 4; rbm add-sync photos papers; sleep 5; closemenu
lock() { n=$(ls $L | grep "$1.*path1.lst$" | head -1); n=${n%.path1.lst}; printf '{"Session":"%s","PID":"%s","TimeRenewed":"2026-01-01T00:00:00Z","TimeExpires":"2226-01-01T00:00:00Z"}' "$L/$n" "$2" > "$L/$n.lck"; }
say "a lock of nobody knows whom"; lock photos 77777; rbm add-sync photos; sleep 5; win | head -14; shot unknown
say "cancel: it stays"; win click "Clear the lock"; sleep 1; win | tail -14; shot question; key Escape; sleep 1; ls $L | grep -c lck
say "yes: cleared, and it runs"; win click "photos/Clear the lock"; sleep 1; win click "Clear the lock and run"; sleep 6; ls $L | grep -c lck; win | head -12; shot cleared
say "an rclone at work"; (exec -a rclone python3 -c 'import time; time.sleep(22)' bisync) & sleep .3; lock papers $!; rbm add-sync papers; sleep 4; win | head -14; notes; shot working
say "it has ended, its lock is gone"; sleep 18; rm -f $L/*papers*.lck; sleep 9; win | head -12; shot after
