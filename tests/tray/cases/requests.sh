tray; sleep 3; rbm add-sync photos papers; sleep 4; : > /tmp/t/calls; closemenu
touch /tmp/t/slow; say "sync now, then resync while it runs"; win click photos/Sync; sleep 1.5; win | head -12; shot running; click 1003 384; sleep .5; shot more; key Up Return; sleep 1.5; shot resync; win | tail -6; win click Resync; sleep 1.5; win | head -9
python3 -c "
from rclone_bisync_manager.daemon_client import request_run as r
print(r('papers')); print(r('papers', force_bisync=True)); print(r('papers', resync=True)); print(r('photos', resync=True))"; st
say "stop while a sync runs: Enter is Cancel"; win click Program; win click Stop; sleep .7; shot stop; win | tail -5; key Return; sleep .5; windows
rm /tmp/t/slow; sleep 6; cut -c1-110 /tmp/t/calls; st
say "a client that connects and says nothing"; python3 -c "
import socket,time
s=socket.socket(socket.AF_UNIX); s.connect('/tmp/t/run/rclone_bisync_manager_add_sync.sock'); time.sleep(5)" & sleep .5; win click Jobs; win click photos/Sync; sleep 1.5; win | tail -1; win click "Sync all"; sleep 2; win | tail -1
