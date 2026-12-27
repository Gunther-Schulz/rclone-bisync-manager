tray; sleep 4; rbm add-sync photos papers; sleep 5; closemenu; cp $CFG /tmp/t/good.yaml
say "config broken while running, reload"; sed -i 's/schedule: "0 6/schedule: "0 99/' $CFG; sleep 3; menu | head -5; menu click "Config &/Reload"; sleep 2; notes; menu; openmenu; shot c1; closemenu
say "sync while in limbo"; rbm add-sync photos; st
cp /tmp/t/good.yaml $CFG; sleep 2; menu click "Config &/Reload"; sleep 3; notes; menu | head -4
say "daemon started with a broken config from outside"; rbm daemon stop; sleep 5; sed -i 's/schedule: "0 6/schedule: "0 99/' $CFG; rbm daemon start | tail -3; sleep 3; menu | head -8; openmenu; shot c2; closemenu
menu click "Show Full"; sleep 1; windows; menu click "Show Status"; sleep 1; shot c3
say "repaired and started from outside"; cp /tmp/t/good.yaml $CFG; rbm daemon start | tail -1; sleep 4; st; menu | head -9; menu click "Start" ; menu click "Stop"
