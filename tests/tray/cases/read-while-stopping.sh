# The window is read all the time, as a screen reader or a test tool does, while the daemon stops and starts: it must stay
tray; sleep 4; rbm add-sync photos papers music; sleep 3
for r in 1 2 3; do (while [ ! -e /tmp/t/enough ]; do win > /tmp/t/read$r 2>&1; done) & done
for i in 1 2 3 4 5; do rbm daemon stop > /dev/null; sleep 1.5; rbm daemon start > /dev/null; sleep 2; rbm add-sync photos papers > /dev/null; sleep 1.5; kill -0 $TRAY 2>/dev/null || { echo "GONE in round $i"; break; }; done
touch /tmp/t/enough; sleep 2; kill -0 $TRAY 2>/dev/null && echo "the window is still there"; win | head -3; tail -4 /tmp/t/tray.log
