# the program is updated while it runs; SRC is copied, so that it can be changed (LIMIT=90)
cp -r /tmp/src/src /tmp/t/code; export PYTHONPATH=/tmp/t/code; tray; sleep 5; win | head -4
say "updated"; echo "# new" >> /tmp/t/code/rclone_bisync_manager/pause.py; old=$(cat $XDG_RUNTIME_DIR/rclone_bisync_manager.lock); sleep 4; win | head -6; shot updated
win click "Restart to use"; sleep 12; win | head -5; echo "other daemon: $([ "$old" != "$(cat $XDG_RUNTIME_DIR/rclone_bisync_manager.lock)" ] && echo yes)"; pgrep -fc system_tray
