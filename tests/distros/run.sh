#!/bin/sh
# Install and try the program on several distros. tests/distros/run.sh OUTDIR [name ...]; $RCLONE: a newer rclone binary.
cd "$(dirname "$0")/../.." || exit 1
out=$1; shift; mkdir -p "$out"
list() { cat <<'L'
debian13 debian:stable-slim apt
debian12 debian:12-slim apt
ubuntu24.04 ubuntu:24.04 apt
ubuntu22.04 ubuntu:22.04 apt
ubuntu-newest ubuntu:rolling apt
fedora fedora:latest dnf
leap opensuse/leap:latest suse
tumbleweed opensuse/tumbleweed:latest suse
arch archlinux:latest arch
L
}
# What the README names, then what a desktop has anyway
packages() { case $1 in
  apt) echo "rclone python3-venv libxcb-cursor0 libnotify-bin xdg-utils|libegl1 libgl1 libxkbcommon-x11-0 libxcb-icccm4 libxcb-keysyms1 libxcb-shape0 libxcb-xkb1 libxcb-render-util0 libxcb-image0 libdbus-1-3 libfontconfig1 libglib2.0-0 fonts-dejavu-core xvfb xdotool dbus procps" ;;
  dnf) echo "rclone python3 xcb-util-cursor libnotify xdg-utils|mesa-libEGL mesa-libGL libxkbcommon-x11 xcb-util-keysyms xcb-util-wm xcb-util-renderutil xcb-util-image fontconfig glib2 dejavu-sans-fonts xorg-x11-server-Xvfb xdotool dbus-daemon procps-ng" ;;
  suse) echo "rclone python313 libxcb-cursor0 libgthread-2_0-0 libnotify-tools xdg-utils|Mesa-libEGL1 Mesa-libGL1 libxkbcommon-x11-0 libxcb-icccm4 libxcb-keysyms1 libxcb-shape0 libxcb-xkb1 libxcb-render-util0 libxcb-image0 libfontconfig1 libdbus-1-3 libglib-2_0-0 dejavu-fonts xorg-x11-server-Xvfb xdotool dbus-1-daemon procps" ;;
  arch) echo "rclone python pyside6 qt6-svg libnotify xdg-utils|ttf-dejavu xorg-server-xvfb xdotool dbus procps-ng" ;;
esac; }
list | { while read -r name base kind; do
  [ $# -eq 0 ] || case " $* " in *" $name "*) ;; *) continue ;; esac
  ( p=$(packages "$kind")
    docker build -q -f tests/distros/Dockerfile --build-arg BASE="$base" --build-arg PACKAGES="${p%|*}" --build-arg EXTRA="${p#*|}" -t "rbm-distro:$name" . > "$out/$name.build" 2>&1 || { echo "== $name: NOT INSTALLED"; tail -12 "$out/$name.build"; exit; }
    docker run --rm --init --network none --user 1000:1000 "rbm-distro:$name" sh /inside.sh > "$out/$name.txt" 2>&1
    [ -z "$RCLONE" ] || docker run --rm --init --network none --user 1000:1000 -v "$RCLONE:/rclone:ro" "rbm-distro:$name" sh /inside.sh /rclone >> "$out/$name.txt" 2>&1
  ) > "$out/$name.sum" 2>&1 &
done; wait; }
cat "$out"/*.sum "$out"/*.txt
