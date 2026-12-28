# A file in two versions: the icon amber until one is renamed, red beside a failed job, and why it is amber stands in the menu (LIMIT=120)
look() { shot $1; menu | head -5; openmenu; shot $1-menu; closemenu; win | grep -A3 "two versions" | cut -c1-420; }
tray; sleep 6; rbm add-sync photos papers music; sleep 6; closemenu; say "all in sync"; look green
echo mine > $D/local/photos/photos-2.txt; sleep 1; echo "theirs, longer" > $D/cloud/photos/photos-2.txt; rbm add-sync photos; sleep 5; closemenu; say "a file in two versions"; ls $D/local/photos | grep conflict; look amber
say "an old one, after a restart of the daemon and another run"; rbm daemon stop >/dev/null; sleep 5; win click "Start the"; sleep 4; echo new > $D/local/photos/new.txt; rbm add-sync photos; sleep 4; closemenu; look still
say "another job fails"; rm $D/local/papers/papers-[1-7].txt; rbm add-sync papers; sleep 4; closemenu; look red
say "papers are back"; cp -p $D/cloud/papers/* $D/local/papers/; rbm add-sync papers; sleep 4; closemenu; look back
say "renamed by hand"; mv $D/local/photos/photos-2.txt.conflict1 $D/local/photos/photos-2.txt; sleep 3; look renamed
say "the other deleted, the next run"; rm $D/local/photos/photos-2.txt.conflict2; rbm add-sync photos; sleep 5; closemenu; look end; diff -r $D/local/photos $D/cloud/photos && echo same; ls $D/local/photos | wc -l; tail -3 /tmp/t/tray.log | grep -v atspi
