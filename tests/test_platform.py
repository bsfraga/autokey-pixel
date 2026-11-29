import json

import pytest

from autokey_pixel import platform as plat
from autokey_pixel.config.profile import PROFILE_VERSION, Profile, ProfileStore, config_dir
from autokey_pixel.core.hotkeys import HotkeyManager
from autokey_pixel.platform import keys
from autokey_pixel.platform.unavailable import UnavailableBackend


@pytest.mark.parametrize("platform,env,expected", [
    ("win32", {}, "windows"),
    ("linux", {"XDG_SESSION_TYPE": "wayland", "DISPLAY": ":0"}, "wayland"),
    ("linux", {"XDG_SESSION_TYPE": "x11"}, "x11"),
    ("linux", {"WAYLAND_DISPLAY": "wayland-0"}, "wayland"),
    ("linux", {"DISPLAY": ":0"}, "x11"),
    ("linux", {}, "x11"),
    ("darwin", {}, "unsupported"),
])
def test_detect(platform, env, expected):
    assert plat.detect(platform, env) == expected


def test_unavailable_backend_explains_itself():
    b = UnavailableBackend("x11", "ainda não")
    assert not any([b.capabilities.send_key, b.capabilities.hotkeys, b.capabilities.pixel])
    with pytest.raises(OSError, match="ainda não"):
        b.send_key("e", False)
    with pytest.raises(OSError, match="ainda não"):
        HotkeyManager(b.hotkey_engine()).set("t", "f6", lambda: None)


def test_key_table_round_trip():
    for key_id, vk in keys.KEY_TO_VK.items():
        assert keys.vk_from_key_id(key_id) == vk
    assert keys.key_id_from_vk(0x45) == "e"
    assert keys.key_id_from_vk(0x70) == "f1"
    assert keys.key_id_from_vk(0x20) == "space"
    assert keys.key_id_from_vk(0x60) == "num0"


def test_unmapped_vk_survives_as_escape():
    kid = keys.key_id_from_vk(0xBA)
    assert kid == "vk:0xba" and keys.is_valid_key_id(kid)
    assert keys.vk_from_key_id("VK:0xBA") == 0xBA


def test_v1_profile_migrates_without_loss():
    p, warnings = Profile.from_dict_checked(
        {"key_vk": 0x46, "key_name": "F", "interval_ms": 250, "send_mode": "vk"})
    assert (p.key_id, p.key_name, p.interval_ms, p.send_mode) == ("f", "F", 250, "vk")
    assert p.version == PROFILE_VERSION and not warnings


def test_v1_function_key_and_unknown_vk():
    assert Profile.from_dict({"key_vk": 0x75}).key_id == "f6"
    assert Profile.from_dict({"key_vk": 0xBA}).key_id == "vk:0xba"


def test_v2_saved_file_has_no_vk(tmp_path):
    store = ProfileStore(tmp_path)
    store.save("a", Profile(key_id="space", key_name="Space"))
    data = json.loads((tmp_path / "profiles" / "a.json").read_text(encoding="utf-8"))
    assert data["version"] == 2 and data["key_id"] == "space" and "key_vk" not in data
    assert store.load("a").key_id == "space"


def test_invalid_key_id_is_reset_with_warning():
    p, warnings = Profile.from_dict_checked({"version": 2, "key_id": "nao-existe"})
    assert p.key_id == "" and any("key_id" in w for w in warnings)


def test_config_dir_follows_xdg(monkeypatch, tmp_path):
    monkeypatch.setattr("autokey_pixel.config.profile.sys.platform", "linux")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert config_dir() == tmp_path / "AutoKeyPixel"
    monkeypatch.setenv("XDG_CONFIG_HOME", "relativo")
    assert config_dir().name == "AutoKeyPixel" and config_dir().is_absolute()


def test_selftest_passes_offscreen(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")  # restaurado ao fim do teste
    from autokey_pixel.core import selftest

    out = []
    assert selftest.run(out.append) == 0, out
    assert out[-1] == "selftest ok"


def test_missing_key_name_is_derived_from_the_key():
    # v1 sem key_name: a tela não pode mostrar "E" (o padrão) enquanto o app envia F
    p = Profile.from_dict({"key_vk": 0x46})
    assert (p.key_id, p.key_name) == ("f", "F")
    assert Profile.from_dict({"key_vk": 0x75}).key_name == "F6"
    assert Profile.from_dict({"version": 2, "key_id": "space"}).key_name == "Space"
    # com key_name no arquivo, o nome do arquivo vale
    assert Profile.from_dict({"key_vk": 0x46, "key_name": "Efe"}).key_name == "Efe"


# --------------------------------------------------- #3: robustez do HotkeyManager
class _Engine:
    def __init__(self, bad=(), combo="ctrl+x", fail_read=False):
        self.bad, self.combo, self.fail_read = set(bad), combo, fail_read
        self.added, self.removed = [], []

    def add(self, combo, cb, name=""):
        if combo in self.bad:
            raise ValueError(f"combinação inválida: {combo}")
        self.added.append(combo)
        return combo

    def remove(self, handle):
        self.removed.append(handle)

    def read_combo(self):
        if self.fail_read:
            raise RuntimeError("hook indisponível")
        return self.combo


def test_bad_hotkey_does_not_block_the_next_ones():
    eng = _Engine(bad={"zzz"})
    m = HotkeyManager(eng)
    with pytest.raises(ValueError):
        m.set("a", "zzz", lambda: None)
    m.set("b", "f6", lambda: None)
    assert eng.added == ["f6"] and "a" in m.errors and "b" not in m.errors
    m.set("a", "", lambda: None)  # limpar o inválido tira o erro
    assert "a" not in m.errors


def test_resume_survives_a_failing_binding():
    eng = _Engine(bad={"zzz"})
    m = HotkeyManager(eng)
    m.pause()
    m.set("a", "zzz", lambda: None)
    m.set("b", "f6", lambda: None)
    m.resume()  # não levanta
    assert eng.added == ["f6"]


def test_record_always_calls_on_done_even_when_reading_fails():
    import threading
    done = threading.Event()
    got = []
    eng = _Engine(fail_read=True)
    m = HotkeyManager(eng)
    m.set("a", "f6", lambda: None)
    m.record(lambda c: (got.append(c), done.set()))
    assert done.wait(2) and got == [None]
    assert eng.added == ["f6", "f6"]  # hotkeys voltaram depois da gravação


def test_record_returns_combo_and_esc_cancels():
    import threading
    for combo, want in (("Ctrl+X", "ctrl+x"), ("esc", None)):
        done, got = threading.Event(), []
        HotkeyManager(_Engine(combo=combo)).record(lambda c: (got.append(c), done.set()))
        assert done.wait(2) and got == [want]


# ------------------------------------------- hotkey não pode depender das outras teclas
class _Ev:
    def __init__(self, name, kind):
        self.name, self.event_type = name, kind


class _FakeKb:
    """Imita o mínimo da lib ``keyboard``: hooks por tecla e is_pressed."""

    def __init__(self):
        self.hooks, self.pressed = {}, set()

    def hook_key(self, key, cb, suppress=False):
        self.hooks.setdefault(key, []).append(cb)
        return lambda: self.hooks[key].remove(cb)

    def is_pressed(self, key):
        return key in self.pressed

    def send(self, name, kind):
        (self.pressed.add if kind == "down" else self.pressed.discard)(name)
        for cb in list(self.hooks.get(name, [])):
            cb(_Ev(name, kind))


@pytest.fixture
def fakekb(monkeypatch):
    from autokey_pixel.platform import windows as w

    kb = _FakeKb()
    monkeypatch.setattr(w, "_kb", lambda: kb)
    return kb, w.KeyboardLibEngine()


def test_f12_fires_even_while_another_key_is_held(fakekb):
    kb, eng = fakekb
    hits = []
    eng.add("f12", lambda: hits.append(1))
    kb.send("e", "down")  # a tecla repetida está pressionada (injetada)
    kb.send("f12", "down")
    kb.send("f12", "up")
    kb.send("e", "up")
    assert hits == [1]


def test_hotkey_needs_its_modifiers_but_ignores_unrelated_keys(fakekb):
    kb, eng = fakekb
    hits = []
    eng.add("ctrl+shift+c", lambda: hits.append(1))
    kb.send("c", "down"); kb.send("c", "up")
    assert hits == []  # sem modificadores
    kb.send("ctrl", "down"); kb.send("shift", "down"); kb.send("e", "down")
    kb.send("c", "down")
    assert hits == [1]


def test_held_trigger_does_not_autorepeat_and_removal_works(fakekb):
    kb, eng = fakekb
    hits = []
    handle = eng.add("f6", lambda: hits.append(1))
    for _ in range(5):
        kb.send("f6", "down")  # auto-repetição do teclado
    kb.send("f6", "up")
    assert hits == [1]
    eng.remove(handle)
    kb.send("f6", "down")
    assert hits == [1]
