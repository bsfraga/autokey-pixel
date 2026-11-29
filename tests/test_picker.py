import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from autokey_pixel.core.pixel import sample_from_image  # noqa: E402
from autokey_pixel.ui.picker import PixelPicker  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _image():
    img = QImage(200, 100, QImage.Format_RGB32)
    img.fill(QColor("#102030"))
    img.setPixelColor(20, 10, QColor("#ff8040"))
    return img


def test_sample_from_image_uses_image_coordinates():
    s = sample_from_image(_image(), 20, 10)
    assert (s.x, s.y, s.hex) == (20, 10, "#FF8040")
    with pytest.raises(OSError, match="fora da captura"):
        sample_from_image(_image(), 200, 0)


def test_widget_to_image_scales_and_letterboxes(app):
    w = PixelPicker(_image())
    w.resize(400, 400)  # imagem 2x, centralizada na vertical (faixa de 100 px em cima e embaixo)
    assert w.widget_to_image(QPoint(41, 121)) == QPoint(20, 10)
    assert w.widget_to_image(QPoint(41, 10)) is None  # na faixa preta
    assert w.image_to_widget(QPoint(20, 10)) == (41.0, 121.0)


def test_click_picks_and_keys_nudge(app):
    w = PixelPicker(_image())
    w.resize(400, 400)
    w.show()
    hits = []
    w.picked.connect(lambda x, y: hits.append((x, y)))
    QTest.mouseMove(w, QPoint(41, 121))
    QTest.mouseClick(w, Qt.LeftButton, pos=QPoint(41, 121))
    assert hits == [(20, 10)]

    w2 = PixelPicker(_image())
    w2.resize(400, 400)
    w2.show()
    w2.point = QPoint(5, 5)
    QTest.keyClick(w2, Qt.Key_Right)
    QTest.keyClick(w2, Qt.Key_Down, Qt.ShiftModifier)
    assert (w2.point.x(), w2.point.y()) == (6, 15)
    got = []
    w2.picked.connect(lambda x, y: got.append((x, y)))
    QTest.keyClick(w2, Qt.Key_Return)
    assert got == [(6, 15)]


def test_escape_cancels(app):
    w = PixelPicker(_image())
    w.show()
    flags = []
    w.cancelled.connect(lambda: flags.append(True))
    QTest.keyClick(w, Qt.Key_Escape)
    assert flags == [True]


def test_edges_are_clamped(app):
    w = PixelPicker(_image())
    w.point = QPoint(0, 0)
    w.move_point(-5, -5)
    assert (w.point.x(), w.point.y()) == (0, 0)
    w.point = QPoint(199, 99)
    w.move_point(50, 50)
    assert (w.point.x(), w.point.y()) == (199, 99)
