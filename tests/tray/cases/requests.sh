tray; sleep 4; rbm add-sync photos papers; sleep 5; : > /tmp/t/calls; closemenu
touch /tmp/t/slow; say "sync now, then resync while running"; menu click "Sync Jobs/photos/⚡ Sync"; sleep 2; st; closemenu
menu click "Sync Jobs/photos/Resync"; sleep 1; notes; st; closemenu; openmenu; shot b1; closemenu
say "force without a question"; menu click "Sync Jobs/papers/Force"; sleep 1; windows; notes; st
say "resync for the queued papers"; menu click "Sync Jobs/papers/Resync"; sleep 1; notes; rm /tmp/t/slow; sleep 7; cat /tmp/t/calls | cut -c1-150; st
say "a client that connects and says nothing"; python3 -c "
import socket,time
s=socket.socket(socket.AF_UNIX); s.connect('/tmp/t/run/rclone_bisync_manager_add_sync.sock'); time.sleep(12)" & sleep 1; closemenu
menu click "Sync Jobs/photos/⚡ Sync"; sleep 6; notes; menu >/dev/null && echo menu answers; st
