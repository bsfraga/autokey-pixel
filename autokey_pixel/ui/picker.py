"""Seletor de pixel sobre uma captura de tela congelada (usado onde não há cursor/cor diretos, como no Wayland).

O usuário vê a captura inteira, move o mouse (ou usa as setas para ajustar de 1 em 1 pixel) e
clica no ponto. As coordenadas devolvidas são as da própria captura, em pixels físicos.
"""

from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen
from PySide6.QtWidgets import QWidget

LOUPE_CELLS = 11  # a lupa mostra 11x11 pixels da captura
LOUPE_CELL_PX = 12


class PixelPicker(QWidget):
    picked = Signal(int, int)  # x, y na captura
    cancelled = Signal()

    def __init__(self, image: QImage, parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.Window | Qt.FramelessWindowHint)
        self.setWindowTitle("Escolha o pixel")
        self.image = image
        self.point = QPoint(image.width() // 2, image.height() // 2)
        self.setMouseTracking(True)
        self.setCursor(Qt.CrossCursor)
        self.setFocusPolicy(Qt.StrongFocus)

    # -- geometria: imagem encaixada na janela, sem distorcer ---------------------------
    def _scale(self) -> float:
        return min(self.width() / self.image.width(), self.height() / self.image.height())

    def _origin(self) -> tuple[float, float]:
        s = self._scale()
        return ((self.width() - self.image.width() * s) / 2, (self.height() - self.image.height() * s) / 2)

    def widget_to_image(self, pos: QPoint) -> QPoint | None:
        """Ponto da janela -> pixel da captura; ``None`` se cair fora da imagem (nas bordas)."""
        s = self._scale()
        ox, oy = self._origin()
        x, y = int((pos.x() - ox) // s), int((pos.y() - oy) // s)
        if 0 <= x < self.image.width() and 0 <= y < self.image.height():
            return QPoint(x, y)
        return None

    def image_to_widget(self, p: QPoint) -> tuple[float, float]:
        s = self._scale()
        ox, oy = self._origin()
        return ox + (p.x() + 0.5) * s, oy + (p.y() + 0.5) * s

    def color_at(self, p: QPoint) -> QColor:
        return self.image.pixelColor(p.x(), p.y())

    def move_point(self, dx: int, dy: int) -> None:
        self.point = QPoint(
            min(max(self.point.x() + dx, 0), self.image.width() - 1),
            min(max(self.point.y() + dy, 0), self.image.height() - 1),
        )
        self.update()

    # -- eventos -------------------------------------------------------------------------
    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        p = self.widget_to_image(e.position().toPoint())
        if p is not None:
            self.point = p
            self.update()

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.LeftButton:
            p = self.widget_to_image(e.position().toPoint())
            if p is not None:
                self.point = p
                self.picked.emit(p.x(), p.y())
                self.close()
        elif e.button() == Qt.RightButton:
            self._cancel()

    def keyPressEvent(self, e) -> None:  # noqa: N802
        step = 10 if e.modifiers() & Qt.ShiftModifier else 1
        key = e.key()
        moves = {Qt.Key_Left: (-step, 0), Qt.Key_Right: (step, 0),
                 Qt.Key_Up: (0, -step), Qt.Key_Down: (0, step)}
        if key in moves:
            self.move_point(*moves[key])
        elif key in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.picked.emit(self.point.x(), self.point.y())
            self.close()
        elif key == Qt.Key_Escape:
            self._cancel()
        else:
            super().keyPressEvent(e)

    def _cancel(self) -> None:
        self.cancelled.emit()
        self.close()

    # -- desenho -------------------------------------------------------------------------
    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#101418"))
        s = self._scale()
        ox, oy = self._origin()
        target = QRectF(ox, oy, self.image.width() * s, self.image.height() * s)
        p.setRenderHint(QPainter.SmoothPixmapTransform, s < 1)
        p.drawImage(target, self.image)

        cx, cy = self.image_to_widget(self.point)
        p.setPen(QPen(QColor("#f43f5e"), 1))
        p.drawLine(int(cx) - 14, int(cy), int(cx) + 14, int(cy))
        p.drawLine(int(cx), int(cy) - 14, int(cx), int(cy) + 14)

        self._paint_loupe(p, cx, cy)
        self._paint_help(p)
        p.end()

    def _paint_loupe(self, p: QPainter, cx: float, cy: float) -> None:
        size = LOUPE_CELLS * LOUPE_CELL_PX
        x = int(cx) + 24 if cx + 24 + size < self.width() else int(cx) - 24 - size
        y = int(cy) + 24 if cy + 24 + size + 40 < self.height() else int(cy) - 24 - size - 40
        half = LOUPE_CELLS // 2
        for j in range(LOUPE_CELLS):
            for i in range(LOUPE_CELLS):
                px, py = self.point.x() - half + i, self.point.y() - half + j
                inside = 0 <= px < self.image.width() and 0 <= py < self.image.height()
                color = self.image.pixelColor(px, py) if inside else QColor("#101418")
                p.fillRect(x + i * LOUPE_CELL_PX, y + j * LOUPE_CELL_PX, LOUPE_CELL_PX, LOUPE_CELL_PX, color)
        p.setPen(QPen(QColor("#ffffff"), 2))
        p.drawRect(QRect(x, y, size, size))
        p.setPen(QPen(QColor("#f43f5e"), 2))
        p.drawRect(QRect(x + half * LOUPE_CELL_PX, y + half * LOUPE_CELL_PX, LOUPE_CELL_PX, LOUPE_CELL_PX))
        c = self.color_at(self.point)
        p.fillRect(x, y + size, size, 36, QColor("#101418"))
        p.setPen(QColor("#ffffff"))
        p.setFont(QFont(self.font().family(), 10))
        p.drawText(QRect(x, y + size, size, 36), Qt.AlignCenter,
                   f"{c.name().upper()}  ({self.point.x()}, {self.point.y()})")

    def _paint_help(self, p: QPainter) -> None:
        text = "Clique no pixel · setas ajustam 1 px (Shift: 10 px) · Enter confirma · Esc cancela"
        p.fillRect(QRect(0, 0, self.width(), 30), QColor(16, 20, 24, 220))
        p.setPen(QColor("#f9fafb"))
        p.drawText(QRect(0, 0, self.width(), 30), Qt.AlignCenter, text)
