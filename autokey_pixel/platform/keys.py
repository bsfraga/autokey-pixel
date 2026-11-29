"""Identificadores de tecla portáteis (``key_id``) e a tabela para Virtual Keys do Windows.

O perfil guarda a tecla como um nome normalizado (``e``, ``f5``, ``space``) em vez do
código do Windows, para que o mesmo perfil funcione em qualquer sistema. Este módulo é
dados puros: pode ser importado (e testado) em qualquer OS.

Teclas que não têm nome portátil ainda funcionam no Windows pelo formato ``vk:0xNN``
(escape para não perder nada ao migrar perfis antigos); outros sistemas as recusam.
"""

from __future__ import annotations

import re

VK_PREFIX = "vk:"

# key_id -> Virtual Key do Windows
_NAMED: dict[str, int] = {
    "backspace": 0x08, "tab": 0x09, "enter": 0x0D, "shift": 0x10, "ctrl": 0x11, "alt": 0x12,
    "pause": 0x13, "caps_lock": 0x14, "esc": 0x1B, "space": 0x20, "page_up": 0x21,
    "page_down": 0x22, "end": 0x23, "home": 0x24, "left": 0x25, "up": 0x26, "right": 0x27,
    "down": 0x28, "print_screen": 0x2C, "insert": 0x2D, "delete": 0x2E, "win": 0x5B,
    "menu": 0x5D, "num_lock": 0x90, "scroll_lock": 0x91,
    "num_multiply": 0x6A, "num_add": 0x6B, "num_subtract": 0x6D, "num_decimal": 0x6E,
    "num_divide": 0x6F,
}
# letras e dígitos: o VK é o código ASCII maiúsculo
_NAMED.update({chr(c).lower(): c for c in range(ord("A"), ord("Z") + 1)})
_NAMED.update({str(d): 0x30 + d for d in range(10)})
_NAMED.update({f"f{n}": 0x70 + n - 1 for n in range(1, 25)})
_NAMED.update({f"num{n}": 0x60 + n for n in range(10)})

KEY_TO_VK: dict[str, int] = dict(_NAMED)
VK_TO_KEY: dict[int, str] = {}
for _k, _v in KEY_TO_VK.items():
    VK_TO_KEY.setdefault(_v, _k)

_VK_RE = re.compile(r"^vk:0x([0-9a-f]{1,2})$")

# nome mostrado ao usuário quando a tecla vem de um perfil (a captura já grava o seu)
_DISPLAY = {
    "caps_lock": "Caps Lock", "page_up": "Page Up", "page_down": "Page Down",
    "print_screen": "Print Screen", "num_lock": "Num Lock", "scroll_lock": "Scroll Lock",
    "win": "Win", "esc": "Esc",
}


def normalize_key_id(key_id: str) -> str:
    """Minúsculas, sem espaços; aceita ``vk:0x45`` com qualquer capitalização."""
    key_id = (key_id or "").strip().lower().replace(" ", "_")
    m = _VK_RE.match(key_id)
    if m:
        return f"{VK_PREFIX}0x{int(m.group(1), 16):02x}"
    return key_id


def is_valid_key_id(key_id: str) -> bool:
    return key_id in KEY_TO_VK or bool(_VK_RE.match(key_id))


def vk_from_key_id(key_id: str) -> int:
    """Virtual Key do Windows para um ``key_id``; ``0`` se desconhecido."""
    key_id = normalize_key_id(key_id)
    m = _VK_RE.match(key_id)
    if m:
        return int(m.group(1), 16)
    return KEY_TO_VK.get(key_id, 0)


def key_id_from_vk(vk: int) -> str:
    """Migração de perfis antigos (``key_vk``): nome portátil, ou ``vk:0xNN`` se não houver."""
    vk = int(vk) & 0xFF
    if not vk:
        return ""
    return VK_TO_KEY.get(vk) or f"{VK_PREFIX}0x{vk:02x}"


def display_name(key_id: str) -> str:
    key_id = normalize_key_id(key_id)
    if key_id in _DISPLAY:
        return _DISPLAY[key_id]
    m = _VK_RE.match(key_id)
    if m:
        return f"VK 0x{int(m.group(1), 16):02X}"
    if key_id.startswith("num") and key_id[3:].isdigit():
        return f"Num {key_id[3:]}"
    return key_id.upper() if len(key_id) <= 3 else key_id.replace("_", " ").title()


# --- códigos evdev (Linux input-event-codes.h) ---------------------------------------
# Usados pelo Wayland (RemoteDesktop.NotifyKeyboardKeycode). São códigos *físicos*,
# como o scan code do Windows: a tecla "E" é a que fica na posição do E num teclado QWERTY.
_EVDEV: dict[str, int] = {
    "a": 30, "b": 48, "c": 46, "d": 32, "e": 18, "f": 33, "g": 34, "h": 35, "i": 23,
    "j": 36, "k": 37, "l": 38, "m": 50, "n": 49, "o": 24, "p": 25, "q": 16, "r": 19,
    "s": 31, "t": 20, "u": 22, "v": 47, "w": 17, "x": 45, "y": 21, "z": 44,
    "1": 2, "2": 3, "3": 4, "4": 5, "5": 6, "6": 7, "7": 8, "8": 9, "9": 10, "0": 11,
    "backspace": 14, "tab": 15, "enter": 28, "shift": 42, "ctrl": 29, "alt": 56,
    "pause": 119, "caps_lock": 58, "esc": 1, "space": 57, "page_up": 104, "page_down": 109,
    "end": 107, "home": 102, "left": 105, "up": 103, "right": 106, "down": 108,
    "print_screen": 99, "insert": 110, "delete": 111, "win": 125, "menu": 127,
    "num_lock": 69, "scroll_lock": 70,
    "num0": 82, "num1": 79, "num2": 80, "num3": 81, "num4": 75, "num5": 76, "num6": 77,
    "num7": 71, "num8": 72, "num9": 73, "num_multiply": 55, "num_add": 78,
    "num_subtract": 74, "num_decimal": 83, "num_divide": 98,
}
_EVDEV.update({f"f{n}": 59 + n - 1 for n in range(1, 11)})  # F1..F10 = 59..68
_EVDEV.update({"f11": 87, "f12": 88})
_EVDEV.update({f"f{n}": 183 + n - 13 for n in range(13, 25)})  # F13..F24 = 183..194


def evdev_from_key_id(key_id: str) -> int:
    """Código evdev para um ``key_id`` portátil; ``0`` se não houver."""
    return _EVDEV.get(normalize_key_id(key_id), 0)
