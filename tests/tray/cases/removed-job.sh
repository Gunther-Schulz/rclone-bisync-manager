tray; sleep 4; rbm add-sync photos music; sleep 4; rm $D/local/photos/photos-[1-7].txt; rbm add-sync photos; sleep 3; win | head -12 | grep -v button
say "failing job taken out of the config"; python3 - <<P
import yaml;c=yaml.safe_load(open("$CFG"));del c["sync_jobs"]["photos"];yaml.safe_dump(c,open("$CFG","w"))
P
sleep 2; win click Reload; sleep 3; win | grep -v button; st
say "a schedule taken out"; sed -i '/schedule/d' $CFG; sleep 2; win click Reload; sleep 2; win | grep -v button | head -8
