"""Spike descartavel: valida no Windows (nativo) e sob Wine o que o AutoKey Pixel usa.

Imprime uma linha `PROBE_RESULT {json}`. Nunca falha: cada passo registra o proprio erro.
"""

import ctypes
import json
import platform
import statistics
import sys
import time

res = {"python": sys.version, "platform": platform.platform()}


def step(name, fn):
    try:
        res[name] = fn()
    except Exception as exc:  # noqa: BLE001
        res[name] = f"ERRO {type(exc).__name__}: {exc}"


from autokey_pixel.core import timing, win32  # noqa: E402


def screen():
    u = ctypes.windll.user32
    return [u.GetSystemMetrics(0), u.GetSystemMetrics(1)]


def cursor():
    ok = bool(ctypes.windll.user32.SetCursorPos(200, 150))
    time.sleep(0.1)
    return {"SetCursorPos": ok, "GetCursorPos": list(win32.get_cursor_pos())}


def pixel():
    return list(win32.get_pixel(200, 150))


def hook():
    import keyboard

    events = []
    keyboard.hook(lambda e: events.append([e.name, e.event_type, e.scan_code]))
    time.sleep(1)
    win32.send_key(0x45, False, True)
    time.sleep(0.05)
    win32.send_key(0x45, True, True)
    time.sleep(0.2)
    win32.send_key(0x46, False, False)
    time.sleep(0.05)
    win32.send_key(0x46, True, False)
    time.sleep(1)
    keyboard.unhook_all()
    return events


def hotkey():
    import keyboard

    fired = []
    keyboard.add_hotkey("f6", lambda: fired.append(1))
    time.sleep(1)
    win32.send_key(0x75, False, True)
    time.sleep(0.05)
    win32.send_key(0x75, True, True)
    time.sleep(1)
    keyboard.unhook_all()
    return len(fired)


def sleep_accuracy():
    errs = []
    for _ in range(50):
        t0 = time.perf_counter()
        timing.interruptible_sleep(20, lambda: False)
        errs.append((time.perf_counter() - t0) * 1000 - 20)
    return {"mean_err_ms": round(statistics.mean(errs), 3), "max_err_ms": round(max(errs), 3)}


for name, fn in [
    ("screen", screen),
    ("cursor", cursor),
    ("getpixel", pixel),
    ("keyboard_hook_sees_sendinput", hook),
    ("keyboard_hotkey_f6_fired", hotkey),
    ("sleep_20ms_accuracy", sleep_accuracy),
]:
    step(name, fn)

print("PROBE_RESULT " + json.dumps(res, ensure_ascii=False, default=str), flush=True)
