# The scene for a reader of the resync question: photos lost rclone's record, papers (WebDAV without file times) has a
# new filter, music is well. In all of them files differ, and one is deleted or renamed on this computer.
mkdir -p $D/dav/papers; rclone serve webdav $D/dav --dir-cache-time 1s --addr 127.0.0.1:28222 >/dev/null 2>&1 &
printf '[webdisk]\ntype = webdav\nurl = http://127.0.0.1:28222\nvendor = other\n' >> $HOME/.config/rclone/rclone.conf
python3 - <<P
import yaml
c=yaml.safe_load(open("$CFG")); j=c["sync_jobs"]; del j["recipes"]; j["papers"].update(rclone_remote="webdisk", rclone_options={"compare": "size,checksum", "download_hash": None})
yaml.safe_dump(c,open("$CFG","w"),sort_keys=False)
P
for d in photos papers music; do touch -d '2026-12-01 10:00' $D/local/$d/*; done
tray; sleep 4; rbm add-sync photos papers music; sleep 8
L=$D/local; C=$D/cloud; W=$D/dav
echo "la la" > $L/music/music-5.txt; echo "do re mi" > $C/music/music-5.txt; echo new > $C/music/music-6.txt; rbm add-sync music; sleep 3
rm $L/photos/photos-1.txt; mv $L/photos/photos-2.txt "$L/photos/Beach 2026.txt"
echo "edited here, longer" > $L/photos/photos-3.txt; touch -d '2026-12-20 09:00' $L/photos/photos-3.txt; echo "edited on the other side" > $C/photos/photos-3.txt; touch -d '2026-12-22 18:00' $C/photos/photos-3.txt
echo "only edited here" > $L/photos/photos-4.txt; touch -d '2026-12-23 12:00' $L/photos/photos-4.txt
echo "written here yesterday evening" > $L/papers/papers-1.txt; touch -d '2026-12-27 21:00' $L/papers/papers-1.txt; echo "other side, edited weeks ago" > $W/papers/papers-1.txt; touch -d '2026-12-05 08:00' $W/papers/papers-1.txt
rm $L/papers/papers-2.txt
echo "a new verse" > $L/music/music-1.txt; rm $L/music/music-2.txt
rm -f $HOME/.cache/rclone/bisync/*photos*; rbm add-sync photos; sleep 3
sed -i 's/^      compare: size,checksum/&\n      exclude: ["*.tmp"]/' $CFG; sleep 1.5; rbm daemon reload; sleep 2; closemenu; shot start; win
