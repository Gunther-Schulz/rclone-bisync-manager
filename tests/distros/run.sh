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
packages() { case $1 in
  apt) echo "rclone python3-venv python3-gi python3-pil python3-cairosvg gir1.2-gtk-3.0 gir1.2-ayatanaappindicator3-0.1 gir1.2-notify-0.7 libnotify-bin|xvfb dbus procps" ;;
  dnf) echo "rclone python3-gobject python3-pillow python3-cairosvg gtk3 libappindicator-gtk3 libnotify|xorg-x11-server-Xvfb dbus-daemon procps-ng" ;;
  suse) echo "rclone python313 python313-gobject python313-Pillow python313-CairoSVG typelib-1_0-Gtk-3_0 typelib-1_0-AyatanaAppIndicator3-0_1 typelib-1_0-Notify-0_7 libnotify-tools|xorg-x11-server-Xvfb dbus-1-daemon procps" ;;
  arch) echo "rclone python python-gobject python-pillow python-cairosvg gtk3 libayatana-appindicator libnotify|xorg-server-xvfb dbus procps-ng" ;;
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
