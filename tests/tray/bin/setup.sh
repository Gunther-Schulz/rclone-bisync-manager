#!/bin/bash
rm -rf /tmp/t/run /tmp/t/data /tmp/t/home/.config /tmp/t/home/.cache /tmp/t/home/.local/state; mkdir -p -m 700 /tmp/t/run
mkdir -p /tmp/t/home/.config/rclone-bisync-manager /tmp/t/home/.config/rclone /tmp/t/data/local/{photos,papers,music,recipes} /tmp/t/data/cloud/{photos,papers,music,recipes}
printf '[cloud]\ntype = alias\nremote = /tmp/t/data/cloud\n' > /tmp/t/home/.config/rclone/rclone.conf
for d in photos papers music recipes; do for i in 1 2 3 4 5 6 7 8; do echo "$d $i" > /tmp/t/data/local/$d/$d-$i.txt; done; done
{ echo "local_base_path: /tmp/t/data/local"; echo "sync_jobs:"
for d in photos papers music recipes; do printf '  %s:\n    local: %s\n    rclone_remote: cloud\n    remote: %s\n    schedule: "0 6 * * *"\n' $d $d $d; done
echo "    active: false"; } > /tmp/t/home/.config/rclone-bisync-manager/config.yaml
