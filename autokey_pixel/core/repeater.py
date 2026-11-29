"""Background thread that presses and releases a key repeatedly."""

from __future__ import annotations

import logging
import random
import threading
import time
from dataclasses import dataclass
from typing import Callable

from . import timing

log = logging.getLogger(__name__)


class TimingStats:
    """Requested vs measured durations (ms): lets a log show real accuracy per machine."""

    def __init__(self) -> None:
        self.hold_err: list[float] = []
        self.gap_err: list[float] = []

    @staticmethod
    def _fmt(errs: list[float]) -> str:
        if not errs:
            return "sem dados"
        return f"média {sum(errs) / len(errs):+.2f} / mín {min(errs):+.2f} / máx {max(errs):+.2f} ms"

    def summary(self) -> str:
        return f"erro da pressionada {self._fmt(self.hold_err)}; erro do intervalo {self._fmt(self.gap_err)}"


@dataclass(frozen=True)
class RepeatSettings:
    key_id: str
    use_scancode: bool
    interval_ms: float
    hold_ms: float
    interval_jitter_ms: float
    hold_jitter_ms: float
    distribution: str
    limit: int = 0  # 0 = infinite


KeyFn = Callable[[str, bool, bool], None]  # (key_id, up, use_scancode)


class Repeater:
    """Runs the press/hold/release/wait loop in a daemon thread.

    Callbacks are invoked from the worker thread; the GUI must marshal them
    to its own thread (the Qt bridge does this with signals).
    """

    def __init__(
        self,
        send_key: KeyFn,
        on_count: Callable[[int], None] | None = None,
        on_stopped: Callable[[int, str | None], None] | None = None,
        rng: random.Random | None = None,
        sleep: Callable[..., bool] = timing.interruptible_sleep,
        prepare: Callable[[], None] | None = None,
    ) -> None:
        self._send_key = send_key
        self._prepare = prepare  # ex.: pedir permissão ao sistema antes da primeira tecla
        self._on_count = on_count or (lambda n: None)
        self._on_stopped = on_stopped or (lambda n, err: None)
        self._rng = rng or random.Random()
        self._sleep = sleep
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self.last_stats = TimingStats()

    @property
    def running(self) -> bool:
        t = self._thread
        return t is not None and t.is_alive()

    def start(self, settings: RepeatSettings) -> bool:
        with self._lock:
            if self.running:
                return False
            self._stop.clear()
            self._thread = threading.Thread(
                target=self._run, args=(settings,), name="repeater", daemon=True
            )
            self._thread.start()
            return True

    def stop(self, wait: bool = False, timeout: float = 1.0) -> None:
        self._stop.set()
        t = self._thread
        if wait and t is not None and t is not threading.current_thread():
            t.join(timeout)

    def _run(self, s: RepeatSettings) -> None:
        count = 0
        error: str | None = None
        should_stop = self._stop.is_set
        stats = self.last_stats = TimingStats()
        clock = time.perf_counter
        try:
            if self._prepare is not None:
                self._prepare()
            while not should_stop():
                hold = timing.jitter(s.hold_ms, s.hold_jitter_ms, s.distribution, self._rng)
                t_down = clock()
                self._send_key(s.key_id, False, s.use_scancode)
                completed = False
                try:
                    completed = bool(self._sleep(hold, should_stop))
                finally:
                    # always release, even when interrupted mid-hold
                    self._send_key(s.key_id, True, s.use_scancode)
                hold_real = (clock() - t_down) * 1000
                if completed:
                    stats.hold_err.append(hold_real - hold)
                count += 1
                self._on_count(count)
                if s.limit and count >= s.limit:
                    break
                gap = timing.jitter(
                    s.interval_ms, s.interval_jitter_ms, s.distribution, self._rng
                )
                t_gap = clock()
                finished = self._sleep(gap, should_stop)
                gap_real = (clock() - t_gap) * 1000
                if finished:
                    stats.gap_err.append(gap_real - gap)
                if log.isEnabledFor(logging.DEBUG):
                    log.debug(
                        "ciclo %d: pressionada pedido=%.1f real=%.1f ms; intervalo pedido=%.1f real=%.1f ms",
                        count, hold, hold_real, gap, gap_real,
                    )
                if not finished:
                    break
        except Exception as exc:  # noqa: BLE001 - reported to the UI
            error = str(exc)
            log.exception("Erro durante a repetição")
        finally:
            log.info("Repetição terminou: %d ciclo(s); %s", count, stats.summary())
            self._on_stopped(count, error)
