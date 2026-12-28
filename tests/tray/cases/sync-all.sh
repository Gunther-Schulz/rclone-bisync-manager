# Sync all now with a job that owes a resync: left out and named, the deleted file stays deleted
tray; sleep 3; rbm add-sync photos papers music; sleep 5; python3 - <<P
import yaml;c=yaml.safe_load(open("$CFG"));c["sync_jobs"]["photos"].setdefault("rclone_options",{})["exclude"]=["*.bak"];yaml.safe_dump(c,open("$CFG","w"))
P
sleep 2; win click Reload; sleep 3; rm $D/local/photos/photos-1.txt; echo new > $D/local/papers/new.txt; : > /tmp/t/calls
win click "Sync all"; sleep 6; shot asked; win | sed -n '/dialog/,$p' | cut -c1-500; ls $D/local/photos | grep -c photos-1.txt; ls $D/cloud/papers | grep new
key Escape; sleep 1; windows; notes; closemenu
