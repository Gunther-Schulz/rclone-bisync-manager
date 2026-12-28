# the log page while files are really being copied, slowly: first sync and an ordinary one; dark, and in a small window
printf 'rclone_options:\n  bwlimit: 150k\n  transfers: 1\n' >> $CFG
for i in $(seq 12); do head -c 200000 /dev/urandom > $D/local/photos/big-$i.jpg; done
tray; sleep 3; win click "photos/Sync now"; sleep 5; win | grep -A3 "photos$" | head -5; win click "photos/Log"
for i in 1 2 3; do sleep 1.5; win | grep -E "syncing|copying"; done; shot first; gsettings set org.gnome.desktop.interface color-scheme prefer-dark; sleep 1.5; shot firstdark
for _ in $(seq 40); do st | grep -q "'currently_syncing': None" && break; sleep .5; done
for i in $(seq 12); do head -c 200000 /dev/urandom > $D/cloud/photos/new-$i.jpg; done; rm $D/local/photos/big-1.jpg; rbm add-sync photos
say "an ordinary sync"; for i in 1 2 3 4; do sleep 2; win | grep -E "syncing|copying"; done; shot seconddark
ev "global.display.focus_window.move_resize_frame(true,200,60,200,200)"; sleep 1; shot smalldark; gsettings set org.gnome.desktop.interface color-scheme default; sleep 1.5; shot small
for _ in $(seq 40); do st | grep -q "'currently_syncing': None" && break; sleep .5; done; sleep 1.5; shot done; win | tail -16; tail -3 /tmp/t/tray.log
