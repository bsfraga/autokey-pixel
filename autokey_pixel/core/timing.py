"""Jitter calculation and interruptible high-resolution waits."""

from __future__ import annotations

import random
import time
from typing import Callable

UNIFORM = "uniform"
GAUSSIAN = "gaussian"
DISTRIBUTIONS = {UNIFORM: "Uniforme", GAUSSIAN: "Gaussiana limitada"}

MIN_MS = 1.0
MAX_JITTER_RATIO = 0.5  # jitter may be at most 50% of the base value

# Única fonte dos limites (ms; repetições em unidades): perfil, interface e testes derivam daqui.
LIMITS = {
    "interval_ms": (10, 3_600_000),  # 10 ms a 60 min
    "hold_ms": (10, 10_000),  # mínimo 10 ms; abaixo de WARN_HOLD_MS avisa
    "repeat_limit": (0, 1_000_000),  # 0 = infinito
}
# Jogos costumam ler o teclado uma vez por quadro (16,7 ms a 60 FPS): pressionadas mais
# curtas que ~2 quadros podem passar despercebidas. Só aviso, não bloqueio.
WARN_HOLD_MS = 20

_MAX_RESAMPLE = 64


def max_jitter(base_ms: float) -> int:
    return int(base_ms * MAX_JITTER_RATIO)


def jitter(
    base_ms: float,
    amplitude_ms: float,
    distribution: str = UNIFORM,
    rng: random.Random | None = None,
) -> float:
    """Return ``base_ms`` shifted by a random offset in ``[-amplitude, +amplitude]``.

    * uniform: every offset in the range is equally likely.
    * gaussian: normal distribution with sigma = amplitude / 2, truncated to the range by
      resampling (values cluster around the base, closer to human timing; nothing piles
      up on the edges, which clamping would do to ~4.5% of the values).

    The result is never below ``MIN_MS``.
    """
    rng = rng or random
    amplitude_ms = max(0.0, float(amplitude_ms))
    if amplitude_ms == 0:
        offset = 0.0
    elif distribution == GAUSSIAN:
        for _ in range(_MAX_RESAMPLE):
            offset = rng.gauss(0.0, amplitude_ms / 2.0)
            if -amplitude_ms <= offset <= amplitude_ms:
                break
        else:  # praticamente impossível (0,045^64); mantém a garantia da faixa
            offset = rng.uniform(-amplitude_ms, amplitude_ms)
    elif distribution == UNIFORM:
        offset = rng.uniform(-amplitude_ms, amplitude_ms)
    else:
        raise ValueError(f"Distribuição desconhecida: {distribution!r}")
    return max(MIN_MS, float(base_ms) + offset)


def effective_range(
    interval_ms: float, interval_jitter: float, hold_ms: float, hold_jitter: float
) -> tuple[float, float]:
    """Min/max duration of one full cycle (hold + interval), in ms."""
    lo = max(MIN_MS, hold_ms - hold_jitter) + max(MIN_MS, interval_ms - interval_jitter)
    hi = hold_ms + hold_jitter + interval_ms + interval_jitter
    return lo, hi


def interruptible_sleep(
    ms: float,
    should_stop: Callable[[], bool],
    chunk_s: float = 0.010,
    clock: Callable[[], float] = time.perf_counter,
    sleeper: Callable[[float], None] = time.sleep,
) -> bool:
    """Sleep ``ms`` milliseconds, checking ``should_stop`` at least every ``chunk_s``.

    Uses ``time.sleep`` (a high-resolution waitable timer on Windows since
    Python 3.11) against a ``perf_counter`` deadline, so precision does not
    depend on the 15.6 ms system tick. Returns ``False`` if interrupted.
    """
    deadline = clock() + ms / 1000.0
    while True:
        if should_stop():
            return False
        remaining = deadline - clock()
        if remaining <= 0:
            return True
        sleeper(min(remaining, chunk_s))
