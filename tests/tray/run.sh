#!/bin/bash
# The tray in a real GNOME that nobody sees, with made-up files, home and daemon of its own (bwrap: the
# real home is hidden, processes and session bus are separate). Needs bwrap, gnome-shell, rclone, the
# PySide6 (or QT=/a/venv that has it) and the extension appindicatorsupport@rgcjonas.gmail.com of the user who runs it.
#   run.sh [CASE...]      cases/CASE.sh, all by default, at the same time; prints what each one said
#   SRC=/other/tree run.sh ...    another version of the code;  OUT=/folder    where pictures and logs go
H=$(dirname "$(readlink -f "$0")"); SRC=${SRC:-$(readlink -f "$H/../..")}; OUT=${OUT:-${TMPDIR:-/tmp}/rbm-tray-trials}; QT=${QT:-}
E=.local/share/gnome-shell/extensions/appindicatorsupport@rgcjonas.gmail.com
[ $# -gt 0 ] || set -- $(cd "$H/cases" && ls | sed 's/\.sh$//')
one() {
  T=$OUT/$1; mkdir -p "$T/shots" "$T/home/$E"; rm -rf "${T:?}"/{shots/*,out.txt,calls,slow,opened,tray.log,away}
  I=.local/share/icons/hicolor/scalable/apps; mkdir -p "$T/home/$I"; cp "$SRC/desktop/rclone-bisync-manager.svg" "$T/home/$I/"     # not the installed one
  timeout ${LIMIT:-75} bwrap --ro-bind / / --dev-bind /dev /dev --proc /proc --unshare-pid --die-with-parent \
    --unshare-net --tmpfs /tmp --tmpfs /run/user --tmpfs /home --bind "$T" /tmp/t --ro-bind "$SRC" /tmp/src \
    --ro-bind "$H/bin" /tmp/rig --ro-bind "$H/cases" /tmp/cases --ro-bind "$HOME/$E" "/tmp/t/home/$E" \
    ${QT:+--ro-bind "$QT" /tmp/qt} --clearenv --setenv HOME /tmp/t/home --setenv USER trial --setenv LANG C.UTF-8 --setenv TZ Europe/Berlin \
    --setenv XDG_CONFIG_HOME /tmp/t/home/.config --setenv XDG_CACHE_HOME /tmp/t/home/.cache \
    --setenv XDG_STATE_HOME /tmp/t/home/.local/state --setenv XDG_DATA_HOME /tmp/t/home/.local/share \
    --setenv XDG_RUNTIME_DIR /tmp/t/run --setenv PATH /tmp/rig:/usr/bin:/bin --setenv PYTHONPATH /tmp/src/src \
    --setenv PYTHONDONTWRITEBYTECODE 1 --setenv LIVE "$LIVE" --chdir /tmp/t bash -c "setup.sh; desk.sh /tmp/cases/$1.sh" >"$T/desk.log" 2>&1
}
for c in "$@"; do one "$c" & done; wait
for c in "$@"; do echo "######## $c   (pictures: $OUT/$c/shots)"; grep -A15 Traceback "$OUT/$c/tray.log"; grep -v -E 'GLib-GIO|^$|atk-bridge|AT-SPI|g_object_unref|desk = Atspi' "$OUT/$c/out.txt"; done
