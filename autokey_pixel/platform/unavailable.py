"""Backend sem implementação (ainda): X11 e Wayland chegam em issues próprias."""

from __future__ import annotations

from typing import Callable

from .base import Backend, Capabilities, HotkeyEngine


class _NoHotkeys(HotkeyEngine):
    def __init__(self, reason: str) -> None:
        self._reason = reason

    def add(self, combo: str, callback: Callable[[], None], name: str = "") -> object:
        raise OSError(self._reason)

    def remove(self, handle: object) -> None:
        pass

    def read_combo(self) -> str:
        raise OSError(self._reason)


class UnavailableBackend(Backend):
    """Tudo desligado e com uma mensagem clara do motivo, para a interface abrir mesmo assim."""

    def __init__(self, name: str, reason: str) -> None:
        self.name = name
        self.reason = reason
        self.capabilities = Capabilities(reason=reason)

    def _fail(self) -> OSError:
        return OSError(self.reason)

    def send_key(self, key_id: str, up: bool, use_scancode: bool = True) -> None:
        raise self._fail()

    def hotkey_engine(self) -> HotkeyEngine:
        return _NoHotkeys(self.reason)

    def cursor_pos(self) -> tuple[int, int]:
        raise self._fail()

    def pixel_at(self, x: int, y: int) -> tuple[int, int, int]:
        raise self._fail()
