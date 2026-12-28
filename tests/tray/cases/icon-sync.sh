# a click on a job in the icon's menu: syncs it, or opens the window while it runs (LIMIT=60)
# JUST_CHANGED (system_tray.py) was tried with 14 seconds in place of 2: the click of the tool takes too long for 2.
tray; sleep 5; rbm add-sync photos papers music; sleep 5; closemenu; openmenu; sleep .5; shot menu; closemenu; menu | head -7; : > /tmp/t/calls
say "a click syncs"; menu click "Sync music now"; sleep 2; cut -c1-60 /tmp/t/calls
say "while it runs: the window"; touch /tmp/t/slow; menu click "Sync papers now"; sleep 2; menu | sed -n 4p; win click "Program" >/dev/null; menu click "papers: syncing"; sleep 1; win | head -3; cut -c1-60 /tmp/t/calls; rm /tmp/t/slow
