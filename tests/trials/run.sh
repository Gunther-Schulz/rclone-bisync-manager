#!/bin/sh
# SETTINGS="plain example" chooses the settings.
# Usage: tests/trials/run.sh OUTDIR [case ...]   (image: rbm-trials, or $IMAGE)
set -u
out=$1; shift
here=$(cd "$(dirname "$0")" && pwd)
image=${IMAGE:-rbm-trials}
mkdir -p "$out"
[ $# -gt 0 ] || set -- $(python3 "$here/trials.py" --list)
for c in "$@"; do for f in ${SETTINGS:-plain example}; do echo "$c $f"; done; done |
  xargs -P "${JOBS:-6}" -L 1 sh -c 'docker run --rm --init --network none \
    --tmpfs /small:size=6m --tmpfs /t:size=400m --tmpfs /run --tmpfs /run/media/card --tmpfs /media -v "$1/trials.py:/trials.py:ro" "$2" \
    python3 -u /trials.py "$4" "$5" > "$3/$4.$5.txt" 2>&1' _ "$here" "$image" "$out"
grep -h '^RESULT' "$out"/*.txt | sort
