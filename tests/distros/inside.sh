#!/bin/sh
# Runs inside a container without network, as an ordinary user: does the installed program work here?
# Prints one line per check. $1: a newer rclone to use in place of the distro's (optional).
export HOME=/tmp/h XDG_RUNTIME_DIR=/tmp/run; mkdir -p $HOME/bin $XDG_RUNTIME_DIR /tmp/r/job/sub /tmp/base/job ~/.config/rclone-bisync-manager ~/.config/rclone; chmod 700 $XDG_RUNTIME_DIR
[ -n "$1" ] && cp "$1" $HOME/bin/rclone
export PATH=$HOME/bin:/venv/bin:$PATH
ok() { [ "$2" = 0 ] && echo "ok      $1" || { echo "FAILED  $1"; tail -5 /tmp/out | cut -c1-400; }; }
. /etc/os-release; echo "== $PRETTY_NAME, $(python3 -V), $(rclone version 2>/dev/null | head -1)"
printf '[r]\ntype = alias\nremote = /tmp/r\n' > ~/.config/rclone/rclone.conf
printf 'local_base_path: /tmp/base\nsync_jobs:\n  job:\n    local: job\n    rclone_remote: r\n    remote: job\n    schedule: "0 3 * * *"\n' > ~/.config/rclone-bisync-manager/config.yaml
echo a > "/tmp/r/job/sub/größe 1.txt"; echo b > /tmp/base/job/b
rclone-bisync-manager --version >/tmp/out 2>&1; ok "starts" $?
rclone-bisync-manager sync job >/tmp/out 2>&1 && [ -f "/tmp/base/job/sub/größe 1.txt" ] && [ -f /tmp/r/job/b ]; ok "first sync" $?
echo c > /tmp/base/job/c; rm /tmp/r/job/b; rclone-bisync-manager sync job >/tmp/out 2>&1 && [ -f /tmp/r/job/c ] && [ ! -f /tmp/base/job/b ]; ok "second sync, one new and one deleted" $?
rclone-bisync-manager daemon start >/tmp/out 2>&1; sleep 3; rclone-bisync-manager daemon status >>/tmp/out 2>&1; ok "daemon starts and answers" $?
echo d > /tmp/r/job/d; rclone-bisync-manager add-sync job >>/tmp/out 2>&1; sleep 5; [ -f /tmp/base/job/d ]; ok "the daemon syncs" $?
rclone-bisync-manager daemon stop >/tmp/out 2>&1; sleep 4; ! pgrep -f "daemon start" >/dev/null; ok "daemon stops" $?
if command -v Xvfb >/dev/null; then
  Xvfb :7 >/dev/null 2>&1 & sleep 2
  export DISPLAY=:7; (sleep 8; xdotool search --name "rclone bisync manager" >/tmp/found 2>/dev/null) &
  timeout -k 5 12 dbus-run-session -- rclone-bisync-manager-tray >/tmp/out 2>&1; r=$?
  [ $r = 124 ] || [ $r = 0 ]; ok "the window program starts and runs" $?
  [ -s /tmp/found ]; ok "its window is there" $?
  grep -iE "error|critical|traceback" /tmp/out | sort -u | head -4 | cut -c1-300
  rclone-bisync-manager daemon stop >/dev/null 2>&1
fi
