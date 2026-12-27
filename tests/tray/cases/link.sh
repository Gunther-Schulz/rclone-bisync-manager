tray; sleep 4; rbm add-sync photos papers; sleep 3
say "close: the icon stays; started again: the same window"; ev "global.display.focus_window?.delete(global.get_current_time())"; sleep 1; windows
rclone-bisync-manager-tray; echo "second start: $?"; sleep 1; windows; pgrep -fc system_tray
ev "global.display.focus_window?.delete(global.get_current_time())"; sleep 1
say "a job needs you: the button leads to it"; rm $D/local/papers/papers-[1-7].txt; rbm add-sync papers; sleep 3; notes
ev "Main.messageTray.getSources().flatMap(s=>s.notifications).map(n=>n.actions.map(a=>a.label).join()).join(' || ')"; shot note
ev "Main.messageTray.getSources().flatMap(s=>s.notifications).at(-1).actions.at(-1).activate()"; sleep 1.5; windows; ev "global.display.focus_window?.get_title()"; notes; shot opened
say "icon menu"; openmenu; shot menu; closemenu; menu; menu click papers; menu click Quit; sleep 1; pgrep -fc system_tray; rbm daemon status | head -3; ls /tmp/t/run; tail -3 /tmp/t/tray.log
