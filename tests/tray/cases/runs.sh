# the four questions of the log page: why did it fail, what happened to this file, what is it doing, whom can I ask
sed -i '/active: false/d' $CFG
rm -r "$D"/cloud/*/ ; mkdir "$D"/cloud/{photos,papers,music,recipes}
tray; sleep 4; win click "Sync all"; sleep 6; rbm add-sync music; sleep 2; rbm add-sync music; sleep 2
mkdir -p "$D/local/music/Lieder"; echo new > "$D/local/music/Lieder/Übung.txt"; echo better > "$D/cloud/music/music-2.txt"; rm "$D/local/music/music-3.txt"; echo a > "$D/local/music/music-4.txt"; echo bbb > "$D/cloud/music/music-4.txt"
rm $D/local/photos/photos-[1-7].txt; rbm add-sync photos music; sleep 4; closemenu
win click "photos/Log"; sleep .7; shot failed; win click "All jobs" ; key Escape
win click Jobs; win click "music/Log"; sleep .6; shot music; win type "bung"; sleep .8; shot search; win
win click "Copy this run"; sleep .5; shot copied
touch /tmp/t/slow; win click Jobs; win click "recipes/Sync now"; sleep 2; win click "recipes/Log"; sleep 2.2; shot running; rm /tmp/t/slow
