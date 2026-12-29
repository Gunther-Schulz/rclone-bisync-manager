#!/bin/sh
# A connection that goes away in the middle of a run, and slow runs that must not raise an alarm. Two containers on a network of their own.
# Usage: tests/trials/standstill.sh OUTDIR IMAGE CASE   with CASE = KIND-WHAT, KIND: webdav sftp s3, WHAT: see the case below. Takes 10 minutes and more.
set -u
out=$1 image=$2 c=$3 kind=${3%%-*} what=${3#*-}; n=rbm-still-$c-$$; here=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$out"; log=$out/$c.txt
docker network create "$n" >/dev/null
trap 'docker rm -f "$n-c" "$n-s" >/dev/null 2>&1; docker network rm "$n" >/dev/null 2>&1' EXIT
docker run -d --init --name "$n-s" --network "$n" --network-alias other --cap-add NET_ADMIN "$image" sh -c "mkdir -p /srv/r/data; exec rclone serve $kind /srv/r --addr :2022 \
  $([ "$kind" = s3 ] && echo "--auth-key trialkey,ppppppppp" || echo "--user u --pass p") --vfs-cache-mode writes" >/dev/null
docker run -d --init --name "$n-c" --network "$n" -v "$here/standstill.py:/standstill.py:ro" "$image" python3 -u /standstill.py "$kind" "$what" >/dev/null
docker logs -f "$n-c" > "$log" 2>&1 &
wait_for() { i=0; until grep -q "$1" "$log"; do i=$((i+1)); [ $i -gt "$2" ] && return 1; sleep 1; done; }
wait_for "^MID" 60
case $what in
  *unplugged*) docker network disconnect "$n" "$n-c"; echo "AWAY $(date +%T)" >> "$out/$c.host"; sleep "${GONE:-540}"; docker network connect "$n" "$n-c";;
  *frozen*) docker pause "$n-s" >/dev/null; echo "AWAY $(date +%T)" >> "$out/$c.host"; sleep "${GONE:-540}"; docker unpause "$n-s" >/dev/null;;
esac
echo "BACK $(date +%T)" >> "$out/$c.host"
wait_for "^RESULT" 1500
grep "^RESULT" "$log" || echo "RESULT $c none"
