#!/bin/bash
# desk.sh SCRIPT: a headless GNOME with the indicator extension, then SCRIPT inside it
export XDG_CURRENT_DESKTOP=GNOME XDG_SESSION_TYPE=wayland
exec dbus-run-session -- bash -c '
gsettings set org.gnome.shell enabled-extensions "[\"appindicatorsupport@rgcjonas.gmail.com\"]"
gsettings set org.gnome.shell welcome-dialog-last-shown-version 99
gsettings set org.gnome.desktop.interface enable-animations false
gsettings set org.gnome.shell.overrides dummy 1 2>/dev/null
gnome-shell --headless --unsafe-mode --virtual-monitor 1280x800 --wayland-display wayland-t >/tmp/t/shell.log 2>&1 &
for i in $(seq 40); do [ -S $XDG_RUNTIME_DIR/wayland-t ] && break; sleep .25; done; sleep 2
export WAYLAND_DISPLAY=wayland-t GDK_BACKEND=wayland
ev "Main.overview.hide()"
source /tmp/rig/common; source "$0" > /tmp/t/out.txt 2>&1; echo END >> /tmp/t/out.txt; kill -9 -1' "$1"
