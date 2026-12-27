# a path copied out of the window holds none of the invisible marks it is broken at
cat > /tmp/t/copied.py <<P
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QTimer
from rclone_bisync_manager import tray_text
from rclone_bisync_manager.system_tray import clean_copies
from rclone_bisync_manager.tray_window import label
a = QApplication([]); c = a.clipboard(); clean_copies(c)
text = "/b/" + "long_name/" * 9
x = label(tray_text.breakable(text)); x.show()
QTimer.singleShot(1500, lambda: (x.setFocus(), x.setSelection(0, len(x.text()))))
QTimer.singleShot(5000, lambda: (print("own:", c.ownsClipboard(), "clean:", c.text() == text, ascii(c.text())[:60]), a.quit()))
a.exec()
P
[ -x /tmp/qt/bin/python3 ] && PY=/tmp/qt/bin/python3; ${PY:-python3} /tmp/t/copied.py & sleep 2.5; key ctrl+c; wait $!
