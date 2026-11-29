"""Small reusable widgets."""

from __future__ import annotations

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QPushButton, QWidget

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
