# a first sync of 100,000 files: how long the window needs, how much is kept (LIMIT=200)
python3 - <<P
import os
for d in range(200):
    os.makedirs(f"$D/local/photos/album {d:03}")
    for i in range(500): open(f"$D/local/photos/album {d:03}/picture {i:03}.txt","w").write(f"{d} {i}")
P
tray; sleep 3; t=$(date +%s); win click "photos/Sync now"; sleep 1; win click "photos/Log"
for i in $(seq 60); do sleep 2; st | grep -q "'currently_syncing': None" && break; [ $((i % 3)) = 1 ] && win | grep -E "syncing"; [ $i = 3 ] && shot during; done
say "took $(($(date +%s)-t)) s"; sleep 2; ls -l /tmp/t/home/.local/state/rclone-bisync-manager/runs/*/; ps -o rss,time,args -C python3 | cut -c1-90
python3 - <<P
import time
from rclone_bisync_manager import runs, tray_runs
k=tray_runs.Kept(); t=time.time(); r=k.of(["photos"]); print("read %.2f s" % (time.time()-t)); run=r[0][1]
t=time.time(); x=tray_runs.describe(run); print("describe %.2f s" % (time.time()-t), len(x), run["count"], len(run["changes"]), len(run["words"])); print(x[:300]); print(x[-300:])
t=time.time(); rows,reach=tray_runs.search(r,"picture 49"); print("search %.2f s" % (time.time()-t), len(rows), reach)
P
win | grep -v "^ *\[text\]" | tail -8; t=$(date +%s%N); win type "picture 499"; sleep 1.5; shot search; win | grep -E "Looked|hits"
echo x > "$D/local/photos/album 000/one more.txt"; win click Jobs; win click "photos/Sync now"; sleep 12; win click "photos/Log"; sleep 1; shot after; ls -l /tmp/t/home/.local/state/rclone-bisync-manager/runs/*/
