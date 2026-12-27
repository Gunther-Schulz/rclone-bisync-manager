tray; sleep 4; rbm add-sync photos papers; sleep 5
say menu; menu
closemenu; openmenu 0; shot a1; 
ev "let k=Object.keys(Main.panel.statusArea).find(k=>k.startsWith('appindicator')); let m=Main.panel.statusArea[k].menu; let s=m._getMenuItems().filter(i=>i.setSubmenuShown)[0]; s.menu._getMenuItems()[0].setSubmenuShown?.(true)"; sleep .5; shot a2
closemenu; say status window; menu click "Show Status"; sleep 1.5; windows; shot a3
say "wait for a change: window updates by itself?"; rbm add-sync music; sleep 4; shot a4
say edit; menu click "Config &/Open Config File"; sleep 2; windows; tail -3 /tmp/t/tray.log
menu click "Config &/Open Config"; menu click "Config &/Open Log"; sleep .5; cat /tmp/t/opened
say icons; ls /tmp | grep -c tray-icon
say stop; menu click Stop; sleep 4; menu; menu click "Config &/Open Config"; menu click "Config &/Reload"; sleep 1; notes; cat /tmp/t/opened
