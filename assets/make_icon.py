"""Draw the app icon (assets/app.png and app.ico). Run once with the project's Python."""
import sys
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QLinearGradient, QPainter, QPainterPath

HERE = Path(__file__).resolve().parent


def draw(size):
    img = QImage(size, size, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    r = QRectF(0, 0, size, size).adjusted(size * 0.04, size * 0.04, -size * 0.04, -size * 0.04)
    grad = QLinearGradient(r.topLeft(), r.bottomRight())
    grad.setColorAt(0, QColor("#2563eb"))
    grad.setColorAt(1, QColor("#0f766e"))
    path = QPainterPath()
    path.addRoundedRect(r, size * 0.2, size * 0.2)
    p.fillPath(path, grad)
    # subtitle bar
    bar = QRectF(r.left() + size * 0.14, r.bottom() - size * 0.3, r.width() - size * 0.28, size * 0.14)
    p.setBrush(QColor(255, 255, 255, 230))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawRoundedRect(bar, size * 0.04, size * 0.04)
    # 文A
    font = QFont("Microsoft JhengHei", 1)
    font.setPixelSize(int(size * 0.36))
    font.setBold(True)
    p.setFont(font)
    p.setPen(QColor("white"))
    p.drawText(QRectF(r.left(), r.top() + size * 0.08, r.width(), size * 0.5),
               Qt.AlignmentFlag.AlignCenter, "文A")
    p.end()
    return img


if __name__ == "__main__":
    app = QGuiApplication(sys.argv)
    draw(256).save(str(HERE / "app.png"))
    draw(256).save(str(HERE / "app.ico"))
    print("wrote", HERE / "app.png", HERE / "app.ico")
