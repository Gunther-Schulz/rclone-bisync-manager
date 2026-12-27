tray; sleep 3; rbm add-sync photos papers; sleep 4; : > /tmp/t/calls; closemenu
touch /tmp/t/slow; say "sync now, then resync while running"; menu click "Sync Jobs/photos/⚡ Sync"; sleep 2; closemenu
menu click "Sync Jobs/photos/Resync"; sleep 2; windows; notes; closemenu
rbm add-sync papers; python3 -c "
from rclone_bisync_manager.daemon_client import request_run as r
print(r('papers', force_bisync=True)); print(r('papers', resync=True)); print(r('photos', resync=True))"; st
say "stop while a sync runs: asks, Enter is Cancel"; menu click Stop; sleep 1; windows; shot stop; key Return; sleep .5; windows; st
rm /tmp/t/slow; sleep 6; cut -c1-110 /tmp/t/calls; st
say "a client that connects and says nothing"; python3 -c "
import socket,time
s=socket.socket(socket.AF_UNIX); s.connect('/tmp/t/run/rclone_bisync_manager_add_sync.sock'); time.sleep(5)" & sleep .5; closemenu
menu click "Sync Jobs/photos/⚡ Sync"; sleep 2; notes
