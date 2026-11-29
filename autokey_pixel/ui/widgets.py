"""Small reusable widgets."""

from __future__ import annotations

import re

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QKeyEvent, QValidator
from PySide6.QtWidgets import QAbstractSpinBox, QHBoxLayout, QLineEdit, QPushButton, QSpinBox, QWidget

from ..platform import get_backend, keys

_QT_NAMED = {
    Qt.Key_Space: "space", Qt.Key_Return: "enter", Qt.Key_Enter: "enter", Qt.Key_Tab: "tab",
    Qt.Key_Backspace: "backspace", Qt.Key_Left: "left", Qt.Key_Up: "up", Qt.Key_Right: "right",
    Qt.Key_Down: "down", Qt.Key_Shift: "shift", Qt.Key_Control: "ctrl", Qt.Key_Alt: "alt",
    Qt.Key_Meta: "win", Qt.Key_CapsLock: "caps_lock", Qt.Key_Insert: "insert",
    Qt.Key_Delete: "delete", Qt.Key_Home: "home", Qt.Key_End: "end", Qt.Key_PageUp: "page_up",
    Qt.Key_PageDown: "page_down", Qt.Key_Pause: "pause", Qt.Key_Print: "print_screen",
    Qt.Key_NumLock: "num_lock", Qt.Key_ScrollLock: "scroll_lock", Qt.Key_Menu: "menu",
}
_QT_NUMPAD_OPS = {
    Qt.Key_Asterisk: "num_multiply", Qt.Key_Plus: "num_add", Qt.Key_Minus: "num_subtract",
    Qt.Key_Period: "num_decimal", Qt.Key_Slash: "num_divide",
}


def qt_key_to_key_id(key: int, keypad: bool = False) -> str:
    """Qt key code -> portable ``key_id`` ("" when there is no portable name).

    Uses only Qt's own (layout independent) key codes, never native codes, so the
    same profile works on Windows, X11 and Wayland.
    """
    if keypad:
        if Qt.Key_0 <= key <= Qt.Key_9:
            return f"num{key - Qt.Key_0}"
        if key in _QT_NUMPAD_OPS:
            return _QT_NUMPAD_OPS[key]
    if Qt.Key_A <= key <= Qt.Key_Z:
        return chr(ord("a") + key - Qt.Key_A)
    if Qt.Key_0 <= key <= Qt.Key_9:
        return chr(ord("0") + key - Qt.Key_0)
    if Qt.Key_F1 <= key <= Qt.Key_F24:
        return f"f{key - Qt.Key_F1 + 1}"
    return _QT_NAMED.get(key, "")


class HotkeyField(QWidget):
    """Read-only display of a global hotkey + Record / Clear buttons."""

    record_requested = Signal()
    cleared = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.edit = QLineEdit(readOnly=True)
        self.edit.setPlaceholderText("(nenhuma)")
        self.record_btn = QPushButton("● Gravar")
        self.clear_btn = QPushButton("Limpar")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.edit, 1)
        lay.addWidget(self.record_btn)
        lay.addWidget(self.clear_btn)
        self.record_btn.clicked.connect(self.record_requested)
        self.clear_btn.clicked.connect(self._clear)

    def _clear(self) -> None:
        self.set_combo("")
        self.cleared.emit()

    def combo(self) -> str:
        return self.edit.text().replace(" + ", "+").lower()

    def set_combo(self, combo: str) -> None:
        self.edit.setText(" + ".join(p.capitalize() if len(p) > 1 else p.upper() for p in combo.split("+") if p))

    def set_recording(self, on: bool) -> None:
        self.record_btn.setEnabled(not on)
        self.clear_btn.setEnabled(not on)
        if on:
            self.edit.setText("Pressione a combinação… (Esc cancela)")


class KeyCaptureButton(QPushButton):
    """Click, then press a key: emits ``key_captured(key_id, display_name)``."""

    key_captured = Signal(str, str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("● Gravar", parent)
        self._capturing = False
        self.clicked.connect(self._begin)

    def _begin(self) -> None:
        self._capturing = True
        self.setText("Pressione uma tecla… (Esc cancela)")
        self.setFocus()
        self.grabKeyboard()

    def _end(self) -> None:
        self._capturing = False
        self.releaseKeyboard()
        self.setText("● Gravar")

    def event(self, e: QEvent) -> bool:  # catch Tab before focus navigation
        if self._capturing and e.type() == QEvent.KeyPress:
            self.keyPressEvent(e)  # type: ignore[arg-type]
            return True
        return super().event(e)

    def keyPressEvent(self, e: QKeyEvent) -> None:  # noqa: N802
        if not self._capturing:
            super().keyPressEvent(e)
            return
        key = e.key()
        if key == Qt.Key_Escape:
            self._end()
            return
        key_id = qt_key_to_key_id(key, bool(e.modifiers() & Qt.KeypadModifier))
        if not key_id and get_backend().name == "windows" and e.nativeVirtualKey():
            # sem nome portátil (pontuação etc.): no Windows ainda dá para usar a VK
            key_id = f"{keys.VK_PREFIX}0x{e.nativeVirtualKey() & 0xFF:02x}"
        if not key_id:
            self.setText("Tecla não suportada — tente outra")
            return
        name = keys.display_name(key_id)
        if key_id.startswith(keys.VK_PREFIX) and e.text().strip():
            name = e.text().upper()
        self._end()
        self.key_captured.emit(key_id, name)

    def focusOutEvent(self, e) -> None:  # noqa: N802
        if self._capturing:
            self._end()
        super().focusOutEvent(e)


_DURATION_RE = re.compile(r"^\s*(\d+(?:[.,]\d+)?)\s*(ms|s|seg|min|m)?\s*$", re.IGNORECASE)
_UNIT_MS = {"": 1.0, "ms": 1.0, "s": 1000.0, "seg": 1000.0, "m": 60_000.0, "min": 60_000.0}


def format_duration(ms: int) -> str:
    """``250 ms``, ``1.5 s``, ``2 min``: o formato mais curto que não perde nenhum ms."""
    ms = int(ms)
    if ms >= 60_000 and ms % 60_000 == 0:
        return f"{ms // 60_000} min"
    if ms >= 1000 and ms % 1000 == 0:
        return f"{ms // 1000} s"
    if ms >= 1000 and ms % 100 == 0:
        return f"{ms / 1000:.1f} s".replace(".", ",")
    return f"{ms} ms"


def parse_duration(text: str) -> int | None:
    """Inverso de ``format_duration``; número sem unidade vale ms. ``None`` se inválido."""
    m = _DURATION_RE.match(text or "")
    if not m:
        return None
    value = float(m.group(1).replace(",", ".")) * _UNIT_MS[(m.group(2) or "").lower()]
    return int(round(value))


class DurationSpinBox(QSpinBox):
    """Spin box in milliseconds that shows and accepts ``ms``, ``s`` and ``min``.

    The value is always an integer number of ms (what the profile stores); only the
    text is friendlier, so an interval of several minutes stays readable.
    """

    def __init__(self, lo: int, hi: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setRange(lo, hi)
        self.setAccelerated(True)
        self.setKeyboardTracking(False)
        self.setStepType(QAbstractSpinBox.AdaptiveDecimalStepType)

    def textFromValue(self, value: int) -> str:  # noqa: N802
        return format_duration(value)

    def valueFromText(self, text: str) -> int:  # noqa: N802
        v = parse_duration(text)
        return self.value() if v is None else max(self.minimum(), min(self.maximum(), v))

    def validate(self, text: str, pos: int):  # noqa: A003
        if parse_duration(text) is not None:
            return QValidator.Acceptable, text, pos
        # enquanto digita ("1,", "2 m") ainda é intermediário
        if re.match(r"^\s*\d*[.,]?\d*\s*[a-zA-Z]*\s*$", text or ""):
            return QValidator.Intermediate, text, pos
        return QValidator.Invalid, text, pos
