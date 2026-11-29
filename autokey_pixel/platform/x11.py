"""Backend X11 (Xorg e apps sob Xwayland): XTest para teclas, pynput para hotkeys, Xlib para a tela.

Fontes: https://pynput.readthedocs.io/en/latest/limitations.html (X precisa de ``$DISPLAY``).
Em coordenadas físicas: ``query_pointer`` e ``get_image`` da janela raiz usam a mesma
grade de pixels, então não há conversão de ``devicePixelRatio``.
"""

from __future__ import annotations

import ctypes.util
import logging
import os
import threading
from typing import Callable

from . import keys
from .base import Backend, Capabilities, HotkeyEngine

log = logging.getLogger(__name__)

# key_id -> nome do keysym X11 (letras, dígitos e F1..F24 são tratados à parte)
_KEYSYMS = {
    "backspace": "BackSpace", "tab": "Tab", "enter": "Return", "shift": "Shift_L",
    "ctrl": "Control_L", "alt": "Alt_L", "pause": "Pause", "caps_lock": "Caps_Lock",
    "esc": "Escape", "space": "space", "page_up": "Prior", "page_down": "Next",
    "end": "End", "home": "Home", "left": "Left", "up": "Up", "right": "Right",
    "down": "Down", "print_screen": "Print", "insert": "Insert", "delete": "Delete",
    "win": "Super_L", "menu": "Menu", "num_lock": "Num_Lock", "scroll_lock": "Scroll_Lock",
    "num_multiply": "KP_Multiply", "num_add": "KP_Add", "num_subtract": "KP_Subtract",
    "num_decimal": "KP_Decimal", "num_divide": "KP_Divide",
}
_KEYSYMS.update({f"num{n}": f"KP_{n}" for n in range(10)})


def keysym_name(key_id: str) -> str:
    """Nome do keysym para um ``key_id`` portátil; ``""`` se o X11 não souber."""
    key_id = keys.normalize_key_id(key_id)
    if key_id in _KEYSYMS:
        return _KEYSYMS[key_id]
    if len(key_id) == 1 and key_id.isalnum():
        return key_id
    if key_id.startswith("f") and key_id[1:].isdigit() and key_id in keys.KEY_TO_VK:
        return key_id.upper()
    return ""


# --- formato do perfil <-> pynput -------------------------------------------------
_PYNPUT_ALIASES = {  # nomes do perfil que diferem dos do pynput
    "win": "cmd", "page_up": "page_up", "page_down": "page_down", "esc": "esc",
    "caps_lock": "caps_lock",
}
_MODIFIERS = {"ctrl", "shift", "alt", "cmd", "alt_gr"}


def to_pynput(combo: str) -> str:
    """``ctrl+shift+c`` -> ``<ctrl>+<shift>+c`` (o formato de ``GlobalHotKeys``)."""
    out = []
    for part in (p.strip().lower() for p in combo.split("+") if p.strip()):
        part = _PYNPUT_ALIASES.get(part, part)
        out.append(part if len(part) == 1 else f"<{part}>")
    return "+".join(out)


def from_pynput_key(key: object) -> str:
    """Tecla do pynput (``Key.f6``, ``KeyCode('c')``) -> nome do perfil (``f6``, ``c``)."""
    name = getattr(key, "name", None)
    if name:
        name = {"ctrl_l": "ctrl", "ctrl_r": "ctrl", "shift_l": "shift", "shift_r": "shift",
                "alt_l": "alt", "alt_r": "alt", "alt_gr": "alt", "cmd_l": "win",
                "cmd_r": "win", "cmd": "win"}.get(name, name)
        return name
    char = getattr(key, "char", None)
    return char.lower() if char else ""


# --- verificação do ambiente --------------------------------------------------------
def check_environment(env: dict | None = None) -> list[str]:
    """Problemas que impedem o backend X11 de funcionar, em português e com o comando de instalação."""
    env = os.environ if env is None else env
    problems: list[str] = []
    if not env.get("DISPLAY"):
        problems.append(
            "Não há uma sessão gráfica X11 ($DISPLAY vazio). Abra o programa dentro da sua "
            "sessão de desktop (ou use uma sessão Xorg / Xwayland)."
        )
        return problems
    if not ctypes.util.find_library("xcb-cursor"):
        problems.append(
            "Falta a biblioteca libxcb-cursor0, exigida pelo Qt 6.5+. Instale com: "
            "sudo apt install libxcb-cursor0 (Ubuntu/Debian) ou sudo dnf install xcb-util-cursor (Fedora)."
        )
    try:
        from Xlib import display as xdisplay  # noqa: PLC0415

        d = xdisplay.Display()
        try:
            for ext, label in (("XTEST", "XTest (envio de teclas)"), ("RECORD", "XRecord (hotkeys globais)")):
                if not d.has_extension(ext):
                    problems.append(
                        f"O servidor X não tem a extensão {label}. "
                        "Ative-a (ela vem ligada nos servidores X comuns) ou use outro servidor X."
                    )
        finally:
            d.close()
    except Exception as exc:  # noqa: BLE001
        problems.append(f"Não foi possível conectar ao servidor X ({os.environ.get('DISPLAY')}): {exc}")
    return problems


# --- hotkeys -------------------------------------------------------------------------
class PynputEngine(HotkeyEngine):
    def add(self, combo: str, callback: Callable[[], None], name: str = "") -> object:
        from pynput import keyboard  # noqa: PLC0415 - importar sem $DISPLAY levanta ImportError

        listener = keyboard.GlobalHotKeys({to_pynput(combo): callback})
        listener.daemon = True
        listener.start()
        return listener

    def remove(self, handle: object) -> None:
        try:
            handle.stop()  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            log.debug("Falha ao parar listener de hotkey", exc_info=True)

    def read_combo(self) -> str:
        """Espera a primeira tecla que não seja modificador e devolve a combinação."""
        from pynput import keyboard  # noqa: PLC0415

        done = threading.Event()
        held: list[str] = []
        result: list[str] = []

        def on_press(key):
            name = from_pynput_key(listener.canonical(key))
            if not name:
                return None
            if name in ("ctrl", "shift", "alt", "win"):
                if name not in held:
                    held.append(name)
                return None
            result.append("+".join([*held, name]))
            done.set()
            return False

        def on_release(key):
            name = from_pynput_key(listener.canonical(key))
            if name in held:
                held.remove(name)

        with keyboard.Listener(on_press=on_press, on_release=on_release) as listener:
            done.wait()
        return result[0] if result else ""


# --- backend ------------------------------------------------------------------------
class X11Backend(Backend):
    name = "x11"
    capabilities = Capabilities(
        send_key=True, hotkeys=True, cursor_pos=True, pixel=True,
        scancode_mode=False, always_on_top=True, elevation=False,
    )

    def __init__(self) -> None:
        self._display = None
        self._lock = threading.RLock()  # python-xlib não é thread-safe

    def _disp(self):
        if self._display is None:
            if not os.environ.get("DISPLAY"):
                raise OSError(check_environment()[0])
            from Xlib import display as xdisplay  # noqa: PLC0415

            self._display = xdisplay.Display()
        return self._display

    def send_key(self, key_id: str, up: bool, use_scancode: bool = True) -> None:
        from Xlib import X, XK  # noqa: PLC0415
        from Xlib.ext import xtest  # noqa: PLC0415

        name = keysym_name(key_id)
        if not name:
            raise OSError(f"A tecla {key_id!r} não existe no X11.")
        with self._lock:
            d = self._disp()
            code = d.keysym_to_keycode(XK.string_to_keysym(name))
            if not code:
                raise OSError(f"O teclado atual não tem a tecla {key_id!r}.")
            xtest.fake_input(d, X.KeyRelease if up else X.KeyPress, code)
            d.sync()

    def hotkey_engine(self) -> HotkeyEngine:
        return PynputEngine()

    def cursor_pos(self) -> tuple[int, int]:
        with self._lock:
            p = self._disp().screen().root.query_pointer()
        return p.root_x, p.root_y

    def pixel_at(self, x: int, y: int) -> tuple[int, int, int]:
        from Xlib import X  # noqa: PLC0415
        from Xlib.error import BadMatch  # noqa: PLC0415

        with self._lock:
            root = self._disp().screen().root
            try:
                img = root.get_image(x, y, 1, 1, X.ZPixmap, 0xFFFFFFFF)
            except BadMatch as exc:
                raise OSError(f"Não foi possível ler o pixel em ({x}, {y}).") from exc
        data = img.data
        if len(data) < 3:
            raise OSError(f"Não foi possível ler o pixel em ({x}, {y}).")
        return data[2], data[1], data[0]  # ZPixmap de 24/32 bits vem como B, G, R, (X)
