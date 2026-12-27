tray; sleep 3; rbm add-sync photos papers; sleep 4; : > /tmp/t/calls
rm $D/local/photos/photos-[1-7].txt; echo "changed here" > $D/local/photos/photos-8.txt; rbm add-sync photos; sleep 3; closemenu; win | head -14
say "delete too: Enter is Cancel"; win click "photos/Delete them"; sleep 2; shot delete; win | tail -14; key Return; sleep 1; windows; ls $D/cloud/photos | wc -l
say "bring back: yes"; win click "photos/Bring"; sleep 2; shot restore; win click "Bring them back"; sleep 4; notes; ls $D/local/photos | wc -l; cat $D/{local,cloud}/photos/photos-8.txt; closemenu
say "deleted for good: yes"; rm -f $D/local/photos/photos-[1-7].txt; rbm add-sync photos; sleep 3; win click "photos/Delete them"; sleep 2; win click "Delete 7"; sleep 3; ls $D/cloud/photos; closemenu
say "folder away"; mv $D/local/papers /tmp/t/away; rbm add-sync papers; sleep 3; win click "papers/Fill it"; sleep 2; shot fill; key Escape; sleep .5; windows; ls $D/local/papers 2>&1; closemenu; shot jobs; cut -c1-120 /tmp/t/calls
