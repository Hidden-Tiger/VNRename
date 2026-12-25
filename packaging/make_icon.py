"""Draws the program's icon and saves it as vnrename/gui/icon.ico.

Only needed after changing the drawing: python packaging/make_icon.py
"""

import os
import struct
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QBuffer, QIODevice, QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPen, QPolygonF

SIZES = (16, 24, 32, 48, 64, 128, 256)
TARGET = Path(__file__).resolve().parent.parent / "vnrename" / "gui" / "icon.ico"


def draw(size: int) -> bytes:
    """A folder with a name label, drawn on a 32 x 32 grid, as PNG data."""
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(size / 32, size / 32)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#0B6E69"))
    painter.drawRoundedRect(QRectF(2, 5, 14, 10), 2.5, 2.5)          # the folder's tab
    painter.drawRoundedRect(QRectF(2, 8, 28, 20), 2.5, 2.5)
    painter.setBrush(QColor("#FFFFFF"))
    painter.drawRoundedRect(QRectF(6, 13, 20, 10), 1.5, 1.5)         # the label
    pen = QPen(QColor("#0B6E69"), 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawLine(QPointF(10, 18), QPointF(21, 18))               # an arrow: old name to new name
    painter.drawPolyline(QPolygonF([QPointF(18.2, 15.4), QPointF(21.6, 18), QPointF(18.2, 20.6)]))
    painter.end()
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(buffer.data())


def main() -> None:
    app = QGuiApplication([])                    # Qt needs one before anything is drawn
    pictures = [draw(size) for size in SIZES]
    app.quit()
    offset = 6 + 16 * len(SIZES)
    header, body = struct.pack("<HHH", 0, 1, len(SIZES)), b""
    for size, data in zip(SIZES, pictures):
        header += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(data), offset + len(body))
        body += data
    TARGET.write_bytes(header + body)
    print(f"Saved {TARGET}")


if __name__ == "__main__":
    main()
