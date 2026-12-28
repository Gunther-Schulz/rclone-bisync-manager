# The scene for a reader of the log page: one job failed, one with several changes, one that copies for ten minutes
sed -i '/active: false/d; s/^    remote: recipes/&\n    rclone_options: {bwlimit: 20k, transfers: 1}/' $CFG
rm -r "$D"/cloud/*/ ; mkdir "$D"/cloud/{photos,papers,music,recipes}
tray; sleep 4; win click "Sync all"; sleep 7
mkdir -p "$D/local/music/Songs"; echo new > "$D/local/music/Songs/Harbour.txt"; echo better > "$D/cloud/music/music-2.txt"; rm "$D/local/music/music-3.txt"; echo a > "$D/local/music/music-4.txt"; echo bbb > "$D/cloud/music/music-4.txt"
rm $D/local/photos/photos-[1-7].txt; for i in $(seq 40); do head -c 300000 /dev/urandom > $D/cloud/recipes/scan-$i.jpg; done; rbm add-sync photos music recipes; sleep 5; closemenu; shot start
