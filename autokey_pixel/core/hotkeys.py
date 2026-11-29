"""Global hotkeys (work with any window focused).

Binding bookkeeping, pause/resume and combination recording live here; the
actual OS hook comes from the platform backend's ``HotkeyEngine``.
"""

from __future__ import annotations

import logging
import threading
from typing import Callable

from ..platform import HotkeyEngine, get_backend

log = logging.getLogger(__name__)


def normalize(combo: str) -> str:
    return "+".join(p.strip().lower() for p in combo.split("+") if p.strip())


class HotkeyManager:
    def __init__(self, engine: HotkeyEngine | None = None) -> None:
        self._engine = engine
        self._bindings: dict[str, tuple[str, Callable[[], None]]] = {}
        self._handles: dict[str, object] = {}
        self._paused = False

    @property
    def engine(self) -> HotkeyEngine:
        if self._engine is None:  # lazy: a plataforma só é consultada quando precisa
            self._engine = get_backend().hotkey_engine()
        return self._engine

    def set(self, name: str, combo: str, callback: Callable[[], None]) -> None:
        """Bind (or rebind) ``name`` to ``combo``. An empty combo just unbinds."""
        self._remove(name)
        combo = normalize(combo)
        if combo:
            self._bindings[name] = (combo, callback)
            if not self._paused:
                self._add(name)
        else:
            self._bindings.pop(name, None)

    def pause(self) -> None:
        self._paused = True
        for name in list(self._handles):
            self._remove(name)

    def resume(self) -> None:
        self._paused = False
        for name in self._bindings:
            if name not in self._handles:
                self._add(name)

    def clear(self) -> None:
        for name in list(self._handles):
            self._remove(name)
        self._bindings.clear()

    def _add(self, name: str) -> None:
        combo, cb = self._bindings[name]
        log.debug("Vinculando hotkey %s = %s", name, combo)
        self._handles[name] = self.engine.add(combo, cb, name)

    def _remove(self, name: str) -> None:
        handle = self._handles.pop(name, None)
        if handle is not None:
            self.engine.remove(handle)

    def record(self, on_done: Callable[[str | None], None]) -> None:
        """Wait (in a thread) for the user to press a combination.

        Calls ``on_done(combo)`` from that thread, or ``on_done(None)`` when
        Esc is pressed. Existing hotkeys are paused while recording.
        """
        self.pause()

        def worker() -> None:
            combo: str | None = None
            try:
                combo = normalize(self.engine.read_combo())
                log.info("Combinação gravada: %s", combo)
                if combo in ("esc", "escape"):
                    combo = None
            except Exception:
                log.exception("Falha ao gravar combinação de hotkey")
                raise
            finally:
                self.resume()
                on_done(combo)

        threading.Thread(target=worker, name="hotkey-record", daemon=True).start()
