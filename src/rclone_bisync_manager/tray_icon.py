"""The icon: the program's arrows in the colour of the state, and a badge, so that no state is told by colour alone."""

from PySide6.QtCore import QByteArray, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPen, QPixmap
from PySide6.QtSvg import QSvgRenderer

from rclone_bisync_manager.status_protocol import DaemonState as S

SIZE = 64
LOOKS = {       # state: (colour, badge)
    S.INITIAL: ("#ffeb3b", "…"), S.STARTING: ("#ffeb3b", "…"), S.RUNNING: ("#4caf50", ""),
    S.SYNCING: ("#2196f3", "▶"), S.SHUTTING_DOWN: ("#9c27b0", "…"), S.SYNC_ISSUES: ("#f44336", "!"),
    S.CONFIG_INVALID: ("#f44336", "!"), S.CONFIG_CHANGED: ("#ffc107", "?"), S.LIMBO: ("#9c27b0", "!"),
    S.PAUSED: ("#9e9e9e", "‖"), S.OFFLINE: ("#9e9e9e", "×"), S.FAILED: ("#f44336", "×"),
}
SVG = {1: """<svg viewBox="0 0 1024 1024" xmlns="http://www.w3.org/2000/svg">
<path d="M505.6 57.6a20.906667 20.906667 0 0 1 6.4 15.36V170.666667a341.333333 341.333333 0 0 1 295.253333 512 22.186667 22.186667 0 0 1-15.786666 10.24 21.333333 21.333333 0 0 1-17.92-5.973334l-31.146667-31.146666a21.333333 21.333333 0 0 1-3.84-25.173334A253.44 253.44 0 0 0 768 512a256 256 0 0 0-256-256v100.693333a20.906667 20.906667 0 0 1-6.4 15.36l-8.533333 8.533334a21.333333 21.333333 0 0 1-30.293334 0L315.733333 229.973333a21.76 21.76 0 0 1 0-30.293333l151.04-150.613333a21.333333 21.333333 0 0 1 30.293334 0z m51.626667 585.813333a21.333333 21.333333 0 0 0-30.293334 0l-8.533333 8.533334a20.906667 20.906667 0 0 0-6.4 15.36V768a256 256 0 0 1-256-256 248.746667 248.746667 0 0 1 29.866667-119.04 21.76 21.76 0 0 0-3.84-25.173333l-31.573334-31.573334a21.333333 21.333333 0 0 0-17.92-5.973333 22.186667 22.186667 0 0 0-15.786666 11.093333A341.333333 341.333333 0 0 0 512 853.333333v97.706667a20.906667 20.906667 0 0 0 6.4 15.36l8.533333 8.533333a21.333333 21.333333 0 0 0 30.293334 0l151.04-150.613333a21.76 21.76 0 0 0 0-30.293333z"
fill="{color}" stroke="{color}" stroke-width="{thickness}" stroke-linejoin="round" stroke-linecap="round"/>
</svg>""",
       2: """<svg viewBox="0 0 1024 1024" xmlns="http://www.w3.org/2000/svg">
<path d="M917.333 394.667H106.667a32 32 0 0 1 0-64h810.666a32 32 0 0 1 0 64z m0 298.666H106.667a32 32 0 0 1 0-64h810.666a32 32 0 0 1 0 64z" fill="none" stroke="{color}" stroke-width="{thickness}" stroke-linecap="round"/>
<path d="M106.667 394.667a32 32 0 0 1-22.614-54.614l241.28-241.28A32 32 0 0 1 370.56 144L129.28 385.28a32 32 0 0 1-22.613 9.387z m569.386 539.946A32 32 0 0 1 653.44 880l241.28-241.28a32 32 0 1 1 45.227 45.227l-241.28 241.28a32 32 0 0 1-22.614 9.386z" fill="none" stroke="{color}" stroke-width="{thickness}" stroke-linecap="round" stroke-linejoin="round"/>
</svg>"""}


def draw(state, style=1, thickness=40):
    colour, badge = LOOKS.get(state, LOOKS[S.OFFLINE])
    picture = QPixmap(SIZE, SIZE)
    picture.fill(Qt.GlobalColor.transparent)
    p = QPainter(picture)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    QSvgRenderer(QByteArray(SVG[style].format(color=colour, thickness=thickness).encode())).render(p, QRectF(0, 0, SIZE, SIZE))
    if badge:
        spot = QRectF(SIZE * .44, SIZE * .44, SIZE * .54, SIZE * .54)
        p.setPen(QPen(QColor("#202020"), 3))
        p.setBrush(QColor("#ffffff"))
        p.drawEllipse(spot)
        if badge == "▶":
            c = spot.center()
            p.setBrush(QColor("#202020"))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawPolygon([QPointF(c.x() - 6, c.y() - 9), QPointF(c.x() - 6, c.y() + 9), QPointF(c.x() + 10, c.y())])
        elif badge == "‖":
            c = spot.center()
            p.setPen(Qt.PenStyle.NoPen)
            for x in (-8, 2):
                p.fillRect(QRectF(c.x() + x, c.y() - 9, 6, 18), QColor("#202020"))
        else:
            font = QFont()
            font.setPixelSize(int(SIZE * .5))
            font.setBold(True)
            p.setFont(font)
            p.drawText(spot, Qt.AlignmentFlag.AlignCenter, badge)
    p.end()
    return QIcon(picture)
