# Somebody reads the window (a screen reader, a test tool) while its boxes are made anew many times a second: it must stay
shaky > /tmp/t/shaky.log 2>&1 & P=$!; sleep 3
for r in 1 2 3 4; do (while [ ! -e /tmp/t/enough ]; do win > /dev/null 2>&1; done) & done
for i in $(seq 45); do sleep 1; kill -0 $P 2>/dev/null || break; done; touch /tmp/t/enough
kill -0 $P 2>/dev/null && echo "the window is still there after $(grep -c '^[0-9]' /tmp/t/shaky.log) changes" || { echo "THE WINDOW IS GONE after $(grep -c '^[0-9]' /tmp/t/shaky.log) changes"; tail -3 /tmp/t/shaky.log; }
