"""Backend X11: converters são puros; o resto roda sob Xvfb (``xvfb-run -a pytest``)."""

import os
import threading
import time

import pytest

from autokey_pixel.platform import keys
from autokey_pixel.platform import x11

# --- sem servidor X ------------------------------------------------------------


@pytest.mark.parametrize("combo,expected", [
    ("ctrl+shift+c", "<ctrl>+<shift>+c"),
    ("f6", "<f6>"),
    ("alt+page_up", "<alt>+<page_up>"),
    ("win+e", "<cmd>+e"),
    (" Ctrl + F12 ", "<ctrl>+<f12>"),
])
def test_to_pynput(combo, expected):
    assert x11.to_pynput(combo) == expected


def test_every_portable_key_has_a_keysym():
    missing = [k for k in keys.KEY_TO_VK if not x11.keysym_name(k)]
    assert not missing
    assert x11.keysym_name("vk:0xba") == ""  # escape do Windows não existe no X11
    assert x11.keysym_name("f6") == "F6" and x11.keysym_name("e") == "e"


def test_check_environment_without_display():
    problems = x11.check_environment({})
    assert len(problems) == 1 and "$DISPLAY" in problems[0]


# --- com servidor X (Xvfb) -------------------------------------------------------
xlib = pytest.importorskip("Xlib")
needs_x = pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="precisa de um servidor X (use xvfb-run)")


@pytest.fixture
def backend():
    return x11.X11Backend()


def _window(color: int):
    from Xlib import X, display

    d = display.Display()
    win = d.screen().root.create_window(
        0, 0, 200, 200, 0, d.screen().root_depth,
        background_pixel=color, event_mask=X.KeyPressMask | X.KeyReleaseMask,
        override_redirect=True,
    )
    win.map()
    win.set_input_focus(X.RevertToParent, X.CurrentTime)
    d.sync()
    return d, win


@needs_x
def test_send_key_reaches_focused_window(backend):
    from Xlib import X, XK

    d, win = _window(0x000000)
    try:
        backend.send_key("e", False)
        backend.send_key("e", True)
        time.sleep(0.2)
        expected = d.keysym_to_keycode(XK.string_to_keysym("e"))
        seen = []
        while d.pending_events():
            ev = d.next_event()
            if ev.type in (X.KeyPress, X.KeyRelease):
                seen.append((ev.type, ev.detail))
        assert seen == [(X.KeyPress, expected), (X.KeyRelease, expected)]
    finally:
        d.close()


@needs_x
def test_unknown_key_is_an_error(backend):
    with pytest.raises(OSError, match="não existe"):
        backend.send_key("vk:0xba", False)


@needs_x
def test_cursor_and_pixel(backend):
    from Xlib import X
    from Xlib.ext import xtest

    d, win = _window(0xFF8040)
    try:
        xtest.fake_input(d, X.MotionNotify, x=50, y=60)
        d.sync()
        time.sleep(0.2)
        assert backend.cursor_pos() == (50, 60)
        assert backend.pixel_at(50, 60) == (0xFF, 0x80, 0x40)
    finally:
        d.close()


@needs_x
def test_global_hotkey_fires_and_can_be_removed(backend):
    from autokey_pixel.core.hotkeys import HotkeyManager

    hit = threading.Event()
    mgr = HotkeyManager(backend.hotkey_engine())
    mgr.set("toggle", "f6", hit.set)
    time.sleep(0.5)  # o listener leva um instante para assinar o XRecord
    backend.send_key("f6", False)
    backend.send_key("f6", True)
    assert hit.wait(3)
    mgr.clear()


@needs_x
def test_record_combo(backend):
    eng = backend.hotkey_engine()
    out = []
    t = threading.Thread(target=lambda: out.append(eng.read_combo()), daemon=True)
    t.start()
    time.sleep(0.5)
    for k, up in (("ctrl", False), ("shift", False), ("c", False), ("c", True),
                  ("shift", True), ("ctrl", True)):
        backend.send_key(k, up)
        time.sleep(0.05)
    t.join(3)
    assert out == ["ctrl+shift+c"]
