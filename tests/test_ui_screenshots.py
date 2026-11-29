"""Interface offscreen: ida e volta de um perfil completo e capturas de tela como artefato (#11)."""

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtWidgets")

from PySide6.QtWidgets import QApplication  # noqa: E402

from autokey_pixel.config.profile import Profile, ProfileStore  # noqa: E402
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


@pytest.fixture(autouse=True)
def _fake(monkeypatch):
    monkeypatch.setattr(mw, "HotkeyManager", _FakeHotkeys)


def _shot(w, name):
    out = os.environ.get("AUTOKEY_REPORT_DIR")
    pix = w.grab()
    assert not pix.isNull() and pix.width() > 300 and pix.height() > 200
    if out:
        Path(out).mkdir(parents=True, exist_ok=True)
        assert pix.save(str(Path(out) / f"ui-{name}.png"))


def test_full_profile_roundtrip_through_the_window_with_screenshots(app, tmp_path):
    prof = Profile(interval_ms=1500, hold_ms=35, interval_jitter_ms=200, hold_jitter_ms=8,
                   distribution="gaussian", repeat_limit=250, key_id="f5", key_name="F5",
                   capture_hotkey="ctrl+alt+p", toggle_hotkey="f7", stop_hotkey="f11")
    ProfileStore(tmp_path).save("Completo", prof)
    ProfileStore(tmp_path).set_last_used("Completo")
    w = mw.MainWindow(ProfileStore(tmp_path))
    w.show()
    app.processEvents()
    assert w._profile_from_ui() == prof.normalized()
    _shot(w, "perfil-carregado")
    w.interval_spin.setValue(2000)
    w.hold_spin.setValue(45)
    app.processEvents()
    _shot(w, "perfil-editado")
    w._save()
    w.close()
    again = ProfileStore(tmp_path).load("Completo")
    assert (again.interval_ms, again.hold_ms) == (2000, 45)
    assert again.repeat_limit == 250 and again.distribution == "gaussian"
