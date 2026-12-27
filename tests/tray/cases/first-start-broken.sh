tray; sleep 3; rbm add-sync photos >/dev/null; sleep 3; closemenu; kill $TRAY; rbm daemon stop >/dev/null; sleep 4; sed -i 's/schedule: "0 6/schedule: "0 99/' $CFG
say "tray started with a broken config: starts the daemon itself"; tray; sleep 6; menu | head -8; notes; closemenu; openmenu; shot f1; closemenu; menu click "Show Full"; sleep 1; windows; shot f2
menu click "Config &/Open Config"; sleep .5; notes; cat /tmp/t/opened
