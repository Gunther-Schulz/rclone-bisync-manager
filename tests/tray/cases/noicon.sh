# RIG_NOICON
tray; sleep 4; win | tail -3; shot noicon; say "closing ends it, the daemon goes on"; ev "global.display.focus_window?.delete(global.get_current_time())"; sleep 1.5; pgrep -fc system_tray; rbm daemon status | grep -c pid
rbm daemon stop; sleep 4; say "daemon stopped, window started: it starts the daemon"; tray; sleep 6; win | head -12
