tray; sleep 4; rbm add-sync photos papers; sleep 4; closemenu; cp $CFG /tmp/t/good.yaml
say "config broken while running"; sed -i 's/schedule: "0 6/schedule: "0 99/' $CFG; sleep 3; win | head -4; win click Reload; sleep 3; win | head -8; menu; shot broken; closemenu
say "sync all is not offered or refused"; rbm add-sync photos; win click "Open config"; sleep .7; cat /tmp/t/opened
cp /tmp/t/good.yaml $CFG; sleep 2; win click Reload; sleep 3; win | head -5; win | tail -4
say "stopped, broken, window opened: it cannot start"; win click Program; win click Stop; sleep .5; key Tab Return; sleep 5; kill $TRAY; sleep 2; sed -i 's/schedule: "0 6/schedule: "0 99/' $CFG; tray; sleep 6; win | head -6; shot nostart
say "repaired: Start"; cp /tmp/t/good.yaml $CFG; win click "Start the"; sleep 5; win | head -4
