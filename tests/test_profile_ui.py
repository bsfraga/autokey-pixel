"""Interface: perfil com BOM aplica os valores e arquivo ilegível nunca é sobrescrito (#3)."""

import json
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtWidgets")

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from autokey_pixel.config.profile import Profile, ProfileStore  # noqa: E402
from autokey_pixel.ui import main_window as mw  # noqa: E402

BOM = b"\xef\xbb\xbf"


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
def _no_dialogs(monkeypatch):
    monkeypatch.setattr(mw, "HotkeyManager", _FakeHotkeys)
    shown = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: shown.append(a[2]))
    return shown


def _put(store, name, raw):
    store.profiles_dir.mkdir(parents=True, exist_ok=True)
    store._path(name).write_bytes(raw)


def test_window_applies_profile_saved_with_bom(app, tmp_path):
    store = ProfileStore(tmp_path)
    data = json.dumps({"interval_ms": 321, "hold_ms": 77, "repeat_limit": 12, "key_name": "F",
                       "key_vk": 0x46}).encode()
    _put(store, "Jogo", BOM + data)
    store.set_last_used("Jogo")
    w = mw.MainWindow(ProfileStore(tmp_path))
    assert w.profile_name == "Jogo"
    assert (w.interval_spin.value(), w.hold_spin.value(), w.limit_spin.value()) == (321, 77, 12)
    assert w.key_name == "F" and w.key_id == "f"  # key_vk (v1) migrado
    assert w.last_load is not None and not w.last_load.problem
    w.close()


def test_unreadable_profile_warns_and_is_not_overwritten_on_close(app, tmp_path, _no_dialogs):
    store = ProfileStore(tmp_path)
    _put(store, "Padrão", b'["nao e um perfil"]')
    w = mw.MainWindow(ProfileStore(tmp_path))
    assert w.last_load.unreadable and _no_dialogs  # usuário foi avisado
    assert "Padrão.json" in w.statusBar().currentMessage()
    w.close()
    assert store._path("Padrão").read_bytes() == b'["nao e um perfil"]'
    assert any(p.name.startswith("Padrão.json.bak") for p in store.profiles_dir.iterdir())


def test_explicit_save_after_failure_replaces_the_file(app, tmp_path):
    store = ProfileStore(tmp_path)
    _put(store, "Padrão", b"{quebrado")
    w = mw.MainWindow(ProfileStore(tmp_path))
    w.interval_spin.setValue(400)
    w._save()
    w.close()
    assert ProfileStore(tmp_path).load("Padrão").interval_ms == 400
    assert Profile().interval_ms != 400


def test_window_disables_what_the_backend_cannot_do(app, tmp_path):
    # no Linux de teste o backend é o "indisponível": nada de captura, envio ou modo scan code
    w = mw.MainWindow(ProfileStore(tmp_path))
    caps = w.backend.capabilities
    assert w.capture_box.isEnabled() == (caps.cursor_pos and caps.pixel)
    assert w.start_btn.isEnabled() == caps.send_key
    assert w.mode_scan.isEnabled() == caps.scancode_mode
    assert w.on_top_check.isEnabled() == caps.always_on_top
    assert w._profile_from_ui().send_mode == "scancode"  # não sobrescreve o modo do perfil
    w.close()


# --------------------------------------------------- #3: alterações não salvas e hotkeys
def _window(tmp_path, answer=None, calls=None):
    w = mw.MainWindow(ProfileStore(tmp_path))
    if answer is not None:
        def ask(action):
            if calls is not None:
                calls.append(action)
            return answer
        w._ask_unsaved = ask
    return w


def test_clean_window_closes_and_switches_without_asking(app, tmp_path):
    calls = []
    w = _window(tmp_path, "cancel", calls)
    assert not w._is_dirty()
    assert w._confirm_discard("fechar") and calls == []
    w.close()
    assert calls == []


def test_edit_marks_dirty_and_save_clears_it(app, tmp_path):
    w = _window(tmp_path)
    w.interval_spin.setValue(w.interval_spin.value() + 7)
    assert w._is_dirty()
    w._save()
    assert not w._is_dirty()
    w.close()


def test_close_with_pending_edits_cancel_keeps_window_and_file(app, tmp_path):
    store = ProfileStore(tmp_path)
    store.save("Padrão", Profile(interval_ms=200))
    calls = []
    w = _window(tmp_path, "cancel", calls)
    w.interval_spin.setValue(333)
    assert w.close() is False
    assert calls == ["fechar"]
    assert ProfileStore(tmp_path).load("Padrão").interval_ms == 200
    w._ask_unsaved = lambda a: "discard"
    assert w.close() is True


def test_close_discard_does_not_write(app, tmp_path):
    store = ProfileStore(tmp_path)
    store.save("Padrão", Profile(interval_ms=200))
    w = _window(tmp_path, "discard")
    w.interval_spin.setValue(333)
    w.close()
    assert ProfileStore(tmp_path).load("Padrão").interval_ms == 200


def test_close_save_writes(app, tmp_path):
    w = _window(tmp_path, "save")
    w.interval_spin.setValue(333)
    w.close()
    assert ProfileStore(tmp_path).load("Padrão").interval_ms == 333


def test_switching_profile_asks_and_cancel_restores_combo(app, tmp_path):
    store = ProfileStore(tmp_path)
    store.save("Padrão", Profile(interval_ms=200))
    store.save("Outro", Profile(interval_ms=900))
    calls = []
    w = _window(tmp_path, "cancel", calls)
    w.interval_spin.setValue(333)
    w.profile_combo.setCurrentText("Outro")
    w._on_profile_chosen(w.profile_combo.currentIndex())
    assert calls == ["trocar de perfil"]
    assert w.profile_name == "Padrão" and w.profile_combo.currentText() == "Padrão"
    assert w.interval_spin.value() == 333  # edição preservada
    w._ask_unsaved = lambda a: "discard"
    w.profile_combo.setCurrentText("Outro")
    w._on_profile_chosen(w.profile_combo.currentIndex())
    assert w.profile_name == "Outro" and w.interval_spin.value() == 900
    assert not w._is_dirty()
    w.close()


def test_switching_profile_save_writes_the_old_one_first(app, tmp_path):
    store = ProfileStore(tmp_path)
    store.save("Padrão", Profile(interval_ms=200))
    store.save("Outro", Profile(interval_ms=900))
    w = _window(tmp_path, "save")
    w.interval_spin.setValue(333)
    w.profile_combo.setCurrentText("Outro")
    w._on_profile_chosen(w.profile_combo.currentIndex())
    assert ProfileStore(tmp_path).load("Padrão").interval_ms == 333
    assert w.profile_name == "Outro"
    w.close()


def test_conflict_uses_key_id_not_the_localized_name(app, tmp_path):
    w = _window(tmp_path, "discard")
    w._set_key("f6", "Ｆ６ (nome localizado)")
    w.toggle_field.set_combo("f6")
    assert w._conflicts_with_hotkey() == "iniciar/parar"
    w._set_key("page_up", "Bild auf")
    w.stop_field.set_combo("page up")
    assert w._conflicts_with_hotkey() == "emergência"
    w._set_key("e", "E")
    assert w._conflicts_with_hotkey() is None
    w.close()


def test_window_on_wayland_disables_recording_and_pixel(app, tmp_path):
    from autokey_pixel import platform as plat
    from autokey_pixel.platform.wayland import WaylandBackend

    plat.set_backend(WaylandBackend())
    try:
        w = mw.MainWindow(ProfileStore(tmp_path))
        assert w.capture_box.isEnabled() and not w.pick_btn.isHidden()  # escolhe o ponto numa captura
        assert w.start_btn.isEnabled()  # RemoteDesktop envia teclas
        assert not w.toggle_field.record_btn.isEnabled()
        assert not w.on_top_check.isEnabled()
        w.close()
    finally:
        plat.set_backend(None)


def test_wayland_style_pick_flow(app, tmp_path):
    """Sem cursor/cor diretos: o botão tira a captura, o seletor abre e o clique vira amostra."""
    import time

    from PySide6.QtGui import QColor, QImage

    from autokey_pixel import platform as plat
    from autokey_pixel.platform.base import Capabilities
    from autokey_pixel.platform.unavailable import UnavailableBackend

    shot = tmp_path / "shot.png"
    img = QImage(120, 80, QImage.Format_RGB32)
    img.fill(QColor("#102030"))
    img.setPixelColor(30, 40, QColor("#ff8040"))
    assert img.save(str(shot))

    class Picker(UnavailableBackend):
        def grab_screen(self):
            return str(shot)

    fake = Picker("fake", "teste")
    fake.capabilities = Capabilities(send_key=True, hotkeys=True, screen_picker=True)
    plat.set_backend(fake)
    try:
        w = mw.MainWindow(ProfileStore(tmp_path / "cfg"))
        assert w.capture_box.isEnabled() and not w.pick_btn.isHidden()
        w.pick_btn.click()
        end = time.time() + 5
        while getattr(w, "_picker", None) is None and time.time() < end:
            app.processEvents()
            time.sleep(0.01)
        assert w._picker is not None
        w._picker.picked.emit(30, 40)
        w._picker.close()
        assert (w.lbl_x.text(), w.lbl_y.text(), w.lbl_hex.text()) == ("30", "40", "#FF8040")
        w.close()
    finally:
        plat.set_backend(None)


def test_window_fits_short_screens(app, tmp_path):
    """Em tela de 768 px o conteúdo rola em vez de ser espremido (rótulos cortados no Fedora)."""
    from PySide6.QtWidgets import QScrollArea

    w = mw.MainWindow(ProfileStore(tmp_path))
    scroll = w.centralWidget()
    assert isinstance(scroll, QScrollArea)
    assert scroll.minimumSizeHint().height() < 400  # pode ser menor que o conteúdo (~790)
    assert w._root.sizeHint().height() > 500  # o conteúdo continua inteiro, só rola
    w.close()
