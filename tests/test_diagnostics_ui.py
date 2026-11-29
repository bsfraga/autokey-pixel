"""Menu Ajuda e captura de exceções em slots do Qt."""

import os
import sys
import zipfile

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtWidgets")

from PySide6.QtCore import QObject, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication, QFileDialog  # noqa: E402

from autokey_pixel.config.profile import ProfileStore  # noqa: E402
from autokey_pixel.core import logging_setup as ls  # noqa: E402
from autokey_pixel.ui import main_window as mw  # noqa: E402


class _FakeHotkeys:
    def set(self, *a): ...
    def clear(self): ...
    def pause(self): ...
    def resume(self): ...
    def record(self, cb): ...


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(app, tmp_path, monkeypatch):
    monkeypatch.setattr(mw, "HotkeyManager", _FakeHotkeys)
    monkeypatch.setenv("APPDATA", str(tmp_path / "cfg"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    ls.setup_logging(level="DEBUG", root=tmp_path / "cfg" / "AutoKeyPixel")
    w = mw.MainWindow(ProfileStore(tmp_path / "cfg" / "AutoKeyPixel"))
    yield w
    w.close()
    ls.shutdown_logging()


def test_help_menu_actions_exist(window):
    titles = [a.text() for a in window.menuBar().actions()]
    assert any("Ajuda" in t for t in titles)
    assert window.act_export_diag.text().startswith("Exportar")
    assert window.act_verbose.isCheckable()


def test_export_action_writes_zip(window, tmp_path, monkeypatch):
    target = tmp_path / "diag.zip"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(target), "zip"))
    monkeypatch.setattr("autokey_pixel.ui.diagnostics_menu.QDesktopServices.openUrl", lambda *a: True)
    monkeypatch.setattr("autokey_pixel.core.diagnostics.config_dir", lambda: tmp_path / "cfg" / "AutoKeyPixel")
    window._export_diagnostics()
    with zipfile.ZipFile(target) as z:
        assert "system.json" in z.namelist()


def test_exception_inside_qt_slot_is_logged(window, tmp_path, monkeypatch):
    """Num .exe --windowed isso sumia: agora vai para o log."""
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    ls._state["hooks"] = False
    ls.install_exception_hooks(tmp_path / "cfg" / "AutoKeyPixel")

    class Emitter(QObject):
        ping = Signal()

    e = Emitter()

    def bad_slot():
        raise RuntimeError("slot-quebrado-123")

    e.ping.connect(bad_slot)
    e.ping.emit()
    ls._state["handler"].flush()
    text = (tmp_path / "cfg" / "AutoKeyPixel" / "logs" / ls.LOG_FILE).read_text(encoding="utf-8")
    ls._state["hooks"] = False
    import faulthandler
    faulthandler.disable()
    assert "slot-quebrado-123" in text
