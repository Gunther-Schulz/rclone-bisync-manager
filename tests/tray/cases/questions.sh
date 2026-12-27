tray; sleep 3; rbm add-sync photos papers; sleep 4; : > /tmp/t/calls
rm $D/local/photos/photos-[1-7].txt; echo "changed here" > $D/local/photos/photos-8.txt; rbm add-sync photos; sleep 2; closemenu; menu | head -20
say "delete too: Enter is Cancel"; menu click "Sync Jobs/photos/Delete them"; sleep 2; windows; shot delete; key Return; sleep 1; ls $D/cloud/photos | wc -l; cut -c1-120 /tmp/t/calls
say "bring back: yes"; menu click "Sync Jobs/photos/Bring"; sleep 2; shot restore; key Tab Return; sleep 4; notes; ls $D/local/photos | wc -l; cat $D/{local,cloud}/photos/photos-8.txt; closemenu
say "deleted for good: yes"; rm -f $D/local/photos/photos-[1-7].txt; rbm add-sync photos; sleep 2; menu click "Sync Jobs/photos/Delete them"; sleep 2; key Tab Return; sleep 3; ls $D/cloud/photos; closemenu
say "folder away"; mv $D/local/papers /tmp/t/away; rbm add-sync papers; sleep 2; menu click "Sync Jobs/papers/Resync"; sleep 2; shot fill; key Escape; st
