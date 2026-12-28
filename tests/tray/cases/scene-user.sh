O=$(rclone obscure p); printf '[office]\ntype = sftp\nhost = 127.0.0.1\nport = 2022\nuser = u\npass = %s\n' "$O" >> /tmp/t/home/.config/rclone/rclone.conf
mkdir -p $D/office/letters; for j in letters scans notes; do mkdir -p $D/local/$j $D/cloud/$j; for i in 1 2 3 4 5 6 7 8; do echo "$j $i" > $D/local/$j/$j-$i.txt; done; done
{ echo "local_base_path: $D/local"; echo "rclone_options: {contimeout: 4s, timeout: 8s, low_level_retries: 1, retries: 1}"; echo "sync_jobs:"
for j in photos papers music recipes letters scans notes; do r=cloud; [ $j = letters ] && r=office; printf '  %s: {local: %s, rclone_remote: %s, remote: %s, schedule: "0 6 * * *"}\n' $j $j $r $j; done; } > $CFG
server on; sleep 1; tray; sleep 4; rbm add-sync photos papers music recipes letters scans notes; sleep 14
rm $D/local/papers/papers-[1-7].txt; mkdir $D/usb-stick; mv $D/local/music $D/usb-stick/; for f in $D/cloud/recipes/*; do echo "new menu" >> $f; done; server off
echo mine > $D/local/notes/notes-2.txt; echo "theirs, longer" > $D/cloud/notes/notes-2.txt; echo "a new letter" > $D/local/letters/letters-9.txt
B=/tmp/t/home/.cache/rclone/bisync; n=$(ls $B | grep "scans.*path1.lst$" | head -1); n=${n%.path1.lst}; printf '{"Session":"%s","PID":"54321","TimeRenewed":"2026-12-28T00:00:00Z","TimeExpires":"2226-01-01T00:00:00Z"}' "$B/$n" > "$B/$n.lck"
rbm add-sync papers music recipes letters scans notes; sleep 16; closemenu
