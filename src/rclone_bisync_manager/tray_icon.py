"""The icon: arrows in the colour of the state. A mark is added only where the person should look or something is held.
A top bar draws it 16 to 22 pixels high, so every size is drawn for itself and nothing is finer than about 2 pixels there."""

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap, QPolygonF

from rclone_bisync_manager.status_protocol import DaemonState as S

SIZES = (16, 20, 22, 24, 32, 44, 48, 64)
LOOKS = {       # state: (colour, mark)
    S.INITIAL: ("#ffeb3b", ""), S.STARTING: ("#ffeb3b", ""), S.RUNNING: ("#4caf50", ""),
    S.SYNCING: ("#2196f3", ""), S.SHUTTING_DOWN: ("#b84fce", ""), S.SYNC_ISSUES: ("#f44336", "!"),
    S.CONFIG_INVALID: ("#f44336", "!"), S.CONFIG_CHANGED: ("#ffc107", "?"), S.WAITING: ("#ffc107", "…"), S.LIMBO: ("#b84fce", "!"),
    S.PAUSED: ("#9e9e9e", "‖"), S.OFFLINE: ("#9e9e9e", "×"), S.FAILED: ("#f44336", "×"),
}


def _ring(p, colour, width, head):
    """Two arrows in a circle that fills the picture; the heads point into the corners, where there is room."""
    r = 7.9 - width / 2
    p.setPen(QPen(colour, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
    p.setBrush(Qt.BrushStyle.NoBrush)
    for turn in (0, 180):
        # Degrees run against the clock, from the right; the arrow runs with the clock into its head.
        p.drawArc(QRectF(8 - r, 8 - r, 2 * r, 2 * r), (52 + turn) * 16, 124 * 16)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(colour)
    for turn in (0, 180):
        a = math.radians(54 + turn)
        out, along = QPointF(math.cos(a), -math.sin(a)), QPointF(math.sin(a), math.cos(a))
        c = QPointF(8, 8) + out * r
        p.drawPolygon(QPolygonF([c + out * head, c - out * head, c + along * 4.8 - out * .5]))


def _lines(p, colour, width, head):
    """The other style: an arrow to the left above one to the right."""
    p.setBrush(colour)
    for y, tip, way in ((4.4, .2, 1), (11.6, 15.8, -1)):
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPolygon(QPolygonF([QPointF(tip, y), QPointF(tip + way * 5, y - head - .9), QPointF(tip + way * 5, y + head + .9)]))
        p.drawRect(QRectF(QPointF(tip + way * 4.5, y - width / 2), QPointF(16 - tip, y + width / 2)).normalized())


def _mark(p, mark, colour):
    """In the middle, about 6 of 16 wide."""
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(colour)
    if mark == "!":
        p.drawRect(QRectF(7, 4, 2, 5))
        p.drawRect(QRectF(7, 10, 2, 2))
    elif mark == "…":
        for x in (4, 7, 10):
            p.drawRect(QRectF(x, 7, 2, 2))
    elif mark == "‖":
        p.drawRect(QRectF(5, 5, 2, 6))
        p.drawRect(QRectF(9, 5, 2, 6))
    elif mark == "×":
        p.setPen(QPen(colour, 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
        p.drawLine(QPointF(5.4, 5.4), QPointF(10.6, 10.6))
        p.drawLine(QPointF(5.4, 10.6), QPointF(10.6, 5.4))
    elif mark == "?":
        path = QPainterPath(QPointF(5.8, 6.2))
        path.cubicTo(5.8, 4.2, 10.2, 4.2, 10.2, 6.3)
        path.cubicTo(10.2, 7.8, 8, 7.6, 8, 9.3)
        p.setPen(QPen(colour, 1.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)
        p.fillRect(QRectF(7, 10.2, 2, 1.8), colour)


def picture(state, size, style=1, thickness=40):
    colour, mark = LOOKS.get(state, LOOKS[S.OFFLINE])
    colour = QColor(colour)
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    p = QPainter(pixmap)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(size / 16, size / 16)
    width = min(max((1.3 if mark else 1.9) + thickness / 40, 1), 3.5)       # room for the mark in the middle
    (_ring if style == 1 else _lines)(p, colour, width, 2.6 if mark else 3.3)
    if mark and style != 1:         # no hole in the middle: one is made
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(Qt.GlobalColor.black)
        p.drawEllipse(QRectF(2.8, 2.8, 10.4, 10.4))
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
    _mark(p, mark, colour)
    p.end()
    return pixmap


def draw(state, style=1, thickness=40):
    icon = QIcon()
    for size in SIZES:
        icon.addPixmap(picture(state, size, style, thickness))
    return icon
