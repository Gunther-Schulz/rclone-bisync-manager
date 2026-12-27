# The scene for a reader: one job stopped, one waiting for its folder, two well
sed -i '/active: false/d' $CFG
tray; sleep 4; rbm add-sync photos papers music recipes; sleep 6
rm $D/local/photos/photos-[1-7].txt; mv $D/local/papers $D/away; echo new > $D/local/music/song.txt; rbm add-sync photos papers music; sleep 4; closemenu; shot start
