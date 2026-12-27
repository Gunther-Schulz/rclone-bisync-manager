tray; sleep 4; rbm add-sync photos papers music; sleep 6; closemenu
say "too many deletes"; rm $D/local/photos/photos-[1-7].txt; rbm add-sync photos; sleep 3
say "local folder away"; mv $D/local/papers /tmp/t/away; rbm add-sync papers; sleep 3; st; notes; menu; closemenu; openmenu 0; shot d1; closemenu
menu click "Show Status"; sleep 1; shot d2
say "failing job taken out of the config"; python3 - <<P
import yaml;c=yaml.safe_load(open("$CFG"));del c["sync_jobs"]["photos"];del c["sync_jobs"]["papers"];yaml.safe_dump(c,open("$CFG","w"))
P
sleep 2; menu click "Config &/Reload"; sleep 3; menu | head -6; st
say "daemon killed"; kill -9 $(cat /tmp/t/run/rclone_bisync_manager.lock); for i in 1 2 3 4 5 6 7 8 9; do sleep 1; echo "$i $(menu | head -1)"; done
menu click Start; sleep 5; menu | head -5; ls /tmp/t/run
