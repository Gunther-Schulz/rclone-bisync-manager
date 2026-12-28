#!/bin/bash
# A trial desktop that stays, for trying by hand (or for a reader). The programs see made-up files only, see run.sh.
#   live.sh start CASE &      cases/CASE.sh sets the scene; lives for LIMIT seconds (1500)
#   live.sh do 'win; shot a'  run commands of bin/ in it and print what they say; pictures: $OUT/CASE/shots
H=$(dirname "$(readlink -f "$0")"); export OUT=${OUT:-${TMPDIR:-/tmp}/rbm-tray-live}; T=$OUT/$2
case $1 in
  start) mkdir -p "$OUT"; export LIMIT=${LIMIT:-1500} LIVE=1; rm -f "$T"/{in,said}.*; echo "$2" > "$OUT/live"; exec "$H/run.sh" "$2" ;;
  do) T=$OUT/$(cat "$OUT/live"); n=$(date +%s%N); echo "$2" > "$T/in.tmp"; mv "$T/in.tmp" "$T/in.$n"
      for _ in $(seq 300); do [ -e "$T/said.$n" ] && { cat "$T/said.$n"; exit; }; sleep .1; done; echo "no answer: is it running?" ;;
esac
