tray; sleep 3; rbm add-sync photos music; sleep 4; rm $D/local/photos/photos-[1-7].txt; rbm add-sync photos; sleep 3
say "failing job taken out of the config"; python3 - <<P
import yaml;c=yaml.safe_load(open("$CFG"));del c["sync_jobs"]["photos"];yaml.safe_dump(c,open("$CFG","w"))
P
sleep 1.5; menu click "Config &/Reload"; sleep 3; menu | head -6; st
say "a schedule taken out: next run"; sed -i '/schedule/d' $CFG; sleep 1.5; menu click "Config &/Reload"; sleep 2; menu | grep Next
say "stop while a sync runs: asked?"; touch /tmp/t/slow; rbm add-sync music; sleep 2; menu click Stop; sleep 1; windows
