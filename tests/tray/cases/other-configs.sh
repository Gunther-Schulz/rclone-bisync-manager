# two remotes, the other side a disk, a marker of its own, own conflict settings, an inactive job, no place for old versions
mkdir -p "$D/disk/docs" "$D/local/docs" "$D/local/marked" "$D/cloud/marked" "$D/local/whole" "$D/cloud/whole"
printf '\n[disk]\ntype = alias\nremote = %s/disk\n' "$D" >> "$HOME/.config/rclone/rclone.conf"
for i in 1 2 3 4 5 6; do for d in local/docs disk/docs local/marked cloud/marked local/whole cloud/whole; do echo $i > "$D/$d/$i.txt"; done; done
python3 - <<P
import yaml
c=yaml.safe_load(open("$CFG"))
c["sync_jobs"]={
 "docs":dict(local="docs",rclone_remote="disk",remote="docs"),
 "marked":dict(local="marked",rclone_remote="cloud",remote="marked",rclone_options={"check_access":None,"check_filename":"HERE.txt"}),
 "whole":dict(local="whole",rclone_remote="cloud",remote="whole",schedule="0 * * * *",bisync_options={"conflict_resolve":"path1","conflict_loser":"delete"},resync_options={"resync_mode":"path1"}),
 "asleep":dict(local="asleep",rclone_remote="cloud",remote="asleep",active=False)}
yaml.safe_dump(c,open("$CFG","w"))
P
tray; sleep 4; win click "Sync all"; sleep 7; shot after
rm "$D"/disk/docs/[1-5].txt "$D"/local/whole/[1-5].txt; win click "Sync all"; sleep 7; closemenu; shot trouble; win
win click "docs/Bring the files"; sleep 3; shot docsask; win; key Escape; sleep .4
win click "whole/Delete them"; sleep 3; shot wholeask; key Escape
