# What a fresh user stumbled over: the scene of scene-user.sh, then their steps (LIMIT=170)
. /tmp/cases/scene-user.sh
say "the first look"; win | grep -v "button\|page tab" | cut -c1-230 | head -50; menu | head -9; shot first
say "start at login: leave it so"; win click "Leave it so"; sleep 1; win | grep -c "restart of the computer"
say "every file changed: why, and both versions"; win click "recipes/Show what"; sleep 4; win | sed -n '/dialog/,$p' | cut -c1-330; shot recipes; : > /tmp/t/opened; win click "Open both versions"; sleep 3; cat /tmp/t/opened; ls -l /tmp/t/home/.cache/rclone-bisync-manager/other-side; key Escape; sleep 1
say "the folder is away: what would come"; win click "music/Fill it"; sleep 4; win | sed -n '/dialog/,$p' | cut -c1-330; shot music; key Escape; sleep 1
say "bring back: what is said"; win click "papers/Bring the files"; sleep 4; win click "Bring them back"; sleep 5; notes; shot brought; closemenu
say "4 files deleted here"; rm $D/local/photos/photos-[1-4].txt; win click "photos/Sync now"; sleep 5; notes; win | grep -A3 "^ *photos$" | cut -c1-250; shot deleted; closemenu
say "restart while letters waits"; win | head -1; rbm daemon stop >/dev/null; sleep 5; win click "Start the"; sleep 6; win | grep -A5 "^ *letters$" | cut -c1-200; shot restarted
say "a config with an error"; sed -i 's/remote: notes, schedule: "0 6/remote: notes, schedule: "0 99/' $CFG; sleep 2; win click "Reload config"; sleep 3; win | head -1; win click "Open config file"; sleep 2; shot config; tail -1 /tmp/t/opened
