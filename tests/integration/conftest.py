"""Testes de integração com o sistema de verdade (#11).

Rodam o app contra as APIs reais: ``SendInput`` + hook global no Windows (e sob Wine),
XTest + XRecord no X11 (Xvfb). Ficam desligados nos testes normais (que rodam em qualquer
máquina): ligue com ``AUTOKEY_INTEGRATION=1``. Cada relatório de precisão vai para
``$AUTOKEY_REPORT_DIR`` (o CI publica no resumo do job).
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path

import pytest

ENABLED = os.environ.get("AUTOKEY_INTEGRATION") == "1"


def pytest_collection_modifyitems(config, items):
    if ENABLED:
        return
    skip = pytest.mark.skip(reason="integração desligada (defina AUTOKEY_INTEGRATION=1)")
    for item in items:
        if "tests/integration" in str(item.fspath).replace("\\", "/"):
            item.add_marker(skip)


@pytest.fixture(scope="session")
def backend():
    from autokey_pixel.platform import get_backend

    b = get_backend()
    if b.name not in ("windows", "x11"):
        pytest.skip(f"sem backend de integração para {b.name!r}")
    if not (b.capabilities.send_key and b.capabilities.hotkeys):
        pytest.skip(b.capabilities.reason or "backend sem envio de tecla/hotkeys")
    return b


class KeyRecorder:
    """Hook global: registra (instante, tecla, "down"/"up") de tudo que o sistema entrega."""

    def __init__(self) -> None:
        self.events: list[tuple[float, str, str]] = []
        self._lock = threading.Lock()
        self._stop = lambda: None

    def _add(self, name: str, kind: str) -> None:
        with self._lock:
            self.events.append((time.perf_counter(), (name or "").lower(), kind))

    def start(self) -> "KeyRecorder":
        if sys.platform == "win32":
            import keyboard

            keyboard.hook(lambda e: self._add(e.name, "down" if e.event_type == "down" else "up"))
            self._stop = keyboard.unhook_all
        else:
            from pynput import keyboard

            def name(k):
                return getattr(k, "name", None) or getattr(k, "char", "") or ""

            lst = keyboard.Listener(on_press=lambda k: self._add(name(k), "down"),
                                    on_release=lambda k: self._add(name(k), "up"))
            lst.daemon = True
            lst.start()
            lst.wait()
            self._stop = lst.stop
        time.sleep(0.5)  # o hook precisa estar de fato ativo antes de injetar
        return self

    def stop(self) -> None:
        self._stop()

    def of(self, key: str) -> list[tuple[float, str]]:
        with self._lock:
            return [(t, k) for t, n, k in self.events if n == key]

    def wait_for(self, predicate, timeout: float = 5.0) -> bool:
        end = time.perf_counter() + timeout
        while time.perf_counter() < end:
            if predicate():
                return True
            time.sleep(0.01)
        return False


@pytest.fixture
def recorder():
    rec = KeyRecorder().start()
    yield rec
    rec.stop()


@pytest.fixture(scope="session")
def report():
    """Acumula números por teste e grava ``report-<sistema>.json`` no fim."""
    data: dict = {"sistema": _system_label()}
    yield data
    out = os.environ.get("AUTOKEY_REPORT_DIR")
    if out:
        path = Path(out)
        path.mkdir(parents=True, exist_ok=True)
        label = os.environ.get("AUTOKEY_REPORT_NAME", data["sistema"].split()[0].lower())
        (path / f"report-{label}.json").write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def _system_label() -> str:
    import platform

    wine = " (Wine)" if os.environ.get("WINELOADER") or os.environ.get("WINEPREFIX") else ""
    return f"{platform.system() or sys.platform}{wine} {platform.release()}"
