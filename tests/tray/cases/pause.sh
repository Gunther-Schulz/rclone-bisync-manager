# pause all: from the window and from the icon; a sync that runs, one that waits, a restart of the daemon
printf 'run_initial_sync_on_startup: true\n' >> $CFG; sed -i 's/"0 6 \* \* \*"/"* * * * *"/' $CFG
tray; sleep 8; shot before; touch /tmp/t/slow; rbm add-sync photos; sleep 1.5
say "paused while photos runs"; click 960 187; sleep .7; shot choices; key Down Return; sleep 1.5; shot running; win | head -12
rm /tmp/t/slow; sleep 4; : > /tmp/t/calls; menu | tail -9
say "a minute later nothing has started, also over a restart"; rbm daemon stop >/dev/null; sleep 6; win click "Start the"; sleep $((63 - 10#$(date +%S))); cat /tmp/t/calls; echo "(calls)"; shot paused; win | head -4
rm $D/local/papers/papers-[1-7].txt; win click "papers/Sync now"; sleep 3; closemenu; shot trouble; gsettings set org.gnome.desktop.interface color-scheme prefer-dark; ev "global.display.focus_window.move_resize_frame(true,200,60,200,200)"; sleep 1.5; shot smalldark
: > /tmp/t/calls; say "resume"; win click Resume; sleep 4; cut -c1-70 /tmp/t/calls; win | head -3
say "from the icon"; openmenu; sleep 1; shot iconmenu; closemenu; menu click "Pause all until/Tomorrow"; sleep 1.5; menu | head -1; menu click Resume; sleep 1.5; menu | head -1; tail -3 /tmp/t/tray.log | grep -v atspi
