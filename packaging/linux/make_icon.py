"""Gera o ícone do app (PNG 256x256) sem depender de arquivos binários no repositório.

Uso: python packaging/linux/make_icon.py caminho/saida.png
"""

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPen  # noqa: E402


def main(out: str) -> None:
    _app = QGuiApplication([])
    size = 256
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor("#1f2937"))
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(QRectF(8, 8, size - 16, size - 16), 48, 48)
    p.setBrush(QColor("#34d399"))  # o "pixel" capturado
    p.drawRect(QRectF(104, 104, 48, 48))
    pen = QPen(QColor("#f9fafb"), 10)
    pen.setCapStyle(Qt.RoundCap)
    p.setPen(pen)
    c = size / 2
    for a, b in (((c, 44), (c, 92)), ((c, 164), (c, 212)), ((44, c), (92, c)), ((164, c), (212, c))):
        p.drawLine(QPointF(*a), QPointF(*b))
    p.end()
    if not img.save(out):
        raise SystemExit(f"não foi possível gravar {out}")


if __name__ == "__main__":
    main(sys.argv[1])
