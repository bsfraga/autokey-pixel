"""O app contra o sistema real: teclas, hotkeys, repetição, cursor e pixel (#11)."""

from __future__ import annotations

import statistics
import sys
import threading
import time

import pytest

from autokey_pixel.core.hotkeys import HotkeyManager
from autokey_pixel.core.repeater import Repeater, RepeatSettings

pytestmark = pytest.mark.integration


def tap(backend, key, hold=0.04):
    backend.send_key(key, False, True)
    time.sleep(hold)
    backend.send_key(key, True, True)


def run_repeat(backend, rec, **kw):
    """Roda uma repetição curta de 'e' no backend real e devolve (settings, contagem)."""
    done = threading.Event()
    out = {}
    s = RepeatSettings(key_id="e", use_scancode=True, interval_ms=kw.pop("interval", 40), hold_ms=kw.pop("hold", 30),
                       interval_jitter_ms=kw.pop("ij", 0), hold_jitter_ms=kw.pop("hj", 0),
                       distribution=kw.pop("dist", "uniform"), limit=kw.pop("limit", 40))
    rep = Repeater(backend.send_key, on_stopped=lambda n, err: (out.update(n=n, err=err), done.set()))
    rep.start(s)
    assert done.wait(30), "a repetição não terminou"
    assert out["err"] is None, out["err"]
    time.sleep(0.3)  # o hook entrega com um pequeno atraso
    return s, out["n"]


def test_injected_key_reaches_the_global_hook_in_order(backend, recorder):
    tap(backend, "e")
    assert recorder.wait_for(lambda: len(recorder.of("e")) >= 2)
    kinds = [k for _, k in recorder.of("e")]
    assert kinds[:2] == ["down", "up"]


def test_f6_starts_and_f12_stops_and_the_key_is_always_released(backend, recorder):
    rep = Repeater(backend.send_key)
    hk = HotkeyManager(backend.hotkey_engine())
    settings = RepeatSettings("e", True, 30, 20, 0, 0, "uniform", limit=0)
    hk.set("toggle", "f6", lambda: rep.stop() if rep.running else rep.start(settings))
    hk.set("stop", "f12", rep.stop)
    try:
        time.sleep(0.5)
        tap(backend, "f6")
        assert recorder.wait_for(lambda: rep.running and len(recorder.of("e")) >= 6), "F6 não iniciou a repetição"
        # F12 com a tecla repetida PRESSIONADA no instante (regressão do teste manual: a lib
        # `keyboard` ignorava o hotkey quando havia outra tecla pressionada)
        assert recorder.wait_for(lambda: recorder.of("e") and recorder.of("e")[-1][1] == "down", 2.0)
        t0 = time.perf_counter()
        tap(backend, "f12", hold=0.005)
        assert recorder.wait_for(lambda: not rep.running, 2.0), "F12 não parou a repetição"
        stopped_in = time.perf_counter() - t0
        time.sleep(0.3)
        events = recorder.of("e")
        assert events[-1][1] == "up", "a tecla ficou pressionada ao parar"
        assert sum(k == "down" for _, k in events) == sum(k == "up" for _, k in events)
        assert stopped_in < 1.0
    finally:
        hk.clear()
        rep.stop(wait=True)


def _intervals(rec):
    ev = rec.of("e")
    downs = [t for t, k in ev if k == "down"]
    ups = [t for t, k in ev if k == "up"]
    n = min(len(downs), len(ups))
    holds = [(ups[i] - downs[i]) * 1000 for i in range(n)]
    periods = [(downs[i + 1] - downs[i]) * 1000 for i in range(len(downs) - 1)]
    return holds, periods


def test_measured_timing_matches_the_request_without_jitter(backend, recorder, report):
    s, n = run_repeat(backend, recorder, interval=40, hold=30, limit=40)
    holds, periods = _intervals(recorder)
    assert len(holds) >= 38, f"o hook só viu {len(holds)} de {n} ciclos"
    hold_err = [h - 30 for h in holds]
    period_err = [p - 70 for p in periods]
    report["sem jitter (pressionada 30 ms, pausa 40 ms)"] = {
        "ciclos": len(holds),
        "erro_pressionada_ms": {"media": round(statistics.mean(hold_err), 2), "max": round(max(hold_err), 2)},
        "erro_ciclo_ms": {"media": round(statistics.mean(period_err), 2), "max": round(max(period_err), 2)},
    }
    # tolerância folgada: runners compartilhados têm ruído; o relatório mostra os números reais
    assert abs(statistics.mean(hold_err)) < 10
    assert abs(statistics.mean(period_err)) < 15
    assert statistics.median(abs(e) for e in hold_err) < 10


@pytest.mark.parametrize("dist", ["uniform", "gaussian"])
def test_measured_jitter_stays_inside_the_range(backend, recorder, report, dist):
    run_repeat(backend, recorder, interval=60, hold=40, ij=20, hj=15, dist=dist, limit=60)
    holds, periods = _intervals(recorder)
    assert len(holds) >= 55
    tol = 15  # ruído do sistema, em ms
    inside = sum(1 for h in holds if 40 - 15 - tol <= h <= 40 + 15 + tol) / len(holds)
    assert inside >= 0.9, f"só {inside:.0%} das pressionadas ficaram na faixa pedida"
    assert statistics.pstdev(holds) > 1.0, "o jitter não variou nada"
    report[f"jitter {dist} (pressionada 40±15 ms)"] = {
        "ciclos": len(holds),
        "min_ms": round(min(holds), 1), "max_ms": round(max(holds), 1),
        "desvio_ms": round(statistics.pstdev(holds), 2),
    }


# ----------------------------------------------------------- cursor e pixel
COLOR = (0x33, 0x66, 0x99)


def _move_cursor(backend, x, y):
    if sys.platform == "win32":
        import ctypes

        assert ctypes.windll.user32.SetCursorPos(x, y)
    else:
        from Xlib import X, display
        from Xlib.ext import xtest

        d = display.Display()
        xtest.fake_input(d, X.MotionNotify, x=x, y=y)
        d.sync()
        d.close()
    time.sleep(0.2)


@pytest.fixture
def color_window():
    """Janela sem borda de cor conhecida em (200,150)-(300,250)."""
    pytest.importorskip("PySide6.QtWidgets")
    import os

    os.environ.pop("QT_QPA_PLATFORM", None)
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import QApplication, QWidget

    app = QApplication.instance() or QApplication([])
    w = QWidget()
    w.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
    w.setAttribute(Qt.WA_ShowWithoutActivating)
    w.setAutoFillBackground(True)
    pal = w.palette()
    pal.setColor(w.backgroundRole(), QColor(*COLOR))
    w.setPalette(pal)
    w.setGeometry(200, 150, 100, 100)
    w.show()
    end = time.perf_counter() + 3
    while time.perf_counter() < end:
        app.processEvents()
        time.sleep(0.02)
    yield w
    w.close()
    app.processEvents()


def test_cursor_position_and_pixel_color_are_read_correctly(backend, color_window):
    from autokey_pixel.core import pixel

    caps = backend.capabilities
    if not (caps.cursor_pos and caps.pixel):
        pytest.skip("backend sem cursor/pixel")
    _move_cursor(backend, 250, 200)
    assert backend.cursor_pos() == (250, 200)
    deadline = time.perf_counter() + 5
    got = None
    while time.perf_counter() < deadline:
        sample = pixel.capture()
        got = (sample.r, sample.g, sample.b)
        if got == COLOR:
            break
        time.sleep(0.1)
    assert got == COLOR, f"cor lida {got}, esperada {COLOR}"
    assert (sample.x, sample.y) == (250, 200)
    assert sample.hex == "#336699"
