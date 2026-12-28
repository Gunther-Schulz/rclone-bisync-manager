#!/bin/bash
# desk.sh SCRIPT: a headless GNOME with the indicator extension, then SCRIPT inside it
# RIG_NOICON in the case: no extension, so no icon
EXT="\"appindicatorsupport@rgcjonas.gmail.com\""; grep -q RIG_NOICON "$1" && EXT=""; export EXT
export XDG_CURRENT_DESKTOP=GNOME XDG_SESSION_TYPE=wayland
exec dbus-run-session -- bash -c '
gsettings set org.gnome.shell enabled-extensions "[$EXT]"
gsettings set org.gnome.shell welcome-dialog-last-shown-version 99
gsettings set org.gnome.desktop.interface enable-animations false
gsettings set org.gnome.desktop.interface enable-hot-corners false
gnome-shell --headless --unsafe-mode --virtual-monitor 1280x800 --wayland-display wayland-t >/tmp/t/shell.log 2>&1 &
for i in $(seq 40); do [ -S $XDG_RUNTIME_DIR/wayland-t ] && break; sleep .25; done; sleep 2
export WAYLAND_DISPLAY=wayland-t GDK_BACKEND=wayland
ev "Main.overview.hide()"
A=$(gdbus call --session --dest org.a11y.Bus --object-path /org/a11y/bus --method org.a11y.Bus.GetAddress | sed "s/^(.//; s/.,)\$//")
DBUS_SESSION_BUS_ADDRESS=$A AT_SPI_BUS_ADDRESS=$A /usr/lib/at-spi2-registryd & sleep .3
source /tmp/rig/common; source "$0" > /tmp/t/out.txt 2>&1
while [ -n "$LIVE" ]; do for f in /tmp/t/in.[0-9]*; do [ -e "$f" ] || continue; n=${f##*.}; (. "$f") > /tmp/t/said.tmp 2>&1; rm "$f"; mv /tmp/t/said.tmp /tmp/t/said.$n; done; sleep .1; done
echo END >> /tmp/t/out.txt; kill -9 -1' "$1"
