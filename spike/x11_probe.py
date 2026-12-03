"""Spike descartavel: valida pynput + python-xlib sob Xvfb (X11)."""

import json
import os
import platform
import statistics
import sys
import time

res = {"python": sys.version, "platform": platform.platform(), "display": os.environ.get("DISPLAY")}


def step(name, fn):
    try:
        res[name] = fn()
    except Exception as exc:  # noqa: BLE001
        res[name] = f"ERRO {type(exc).__name__}: {exc}"


def listener_sees_injection():
    from pynput import keyboard

    events = []
    lst = keyboard.Listener(
        on_press=lambda k: events.append(["down", str(k)]),
        on_release=lambda k: events.append(["up", str(k)]),
    )
    lst.start()
    lst.wait()
    time.sleep(0.5)
    ctl = keyboard.Controller()
    ctl.press("e")
    time.sleep(0.05)
    ctl.release("e")
    time.sleep(0.5)
    lst.stop()
    return events


def hotkey():
    from pynput import keyboard

    fired = []
    hk = keyboard.GlobalHotKeys({"<f6>": lambda: fired.append(1)})
    hk.start()
    hk.wait()
    time.sleep(0.5)
    ctl = keyboard.Controller()
    ctl.press(keyboard.Key.f6)
    ctl.release(keyboard.Key.f6)
    time.sleep(0.5)
    hk.stop()
    return len(fired)


def pixel_and_pointer():
    from Xlib import X, display
    from Xlib.ext import xtest

    d = display.Display()
    root = d.screen().root
    before = root.query_pointer()
    xtest.fake_input(d, X.MotionNotify, x=200, y=150)
    d.sync()
    after = root.query_pointer()
    img = root.get_image(10, 10, 1, 1, X.ZPixmap, 0xFFFFFFFF)
    return {
        "pointer_before": [before.root_x, before.root_y],
        "pointer_after": [after.root_x, after.root_y],
        "pixel_bytes": img.data.hex(),
    }


def sleep_accuracy():
    from autokey_pixel.core import timing

    errs = []
    for _ in range(50):
        t0 = time.perf_counter()
        timing.interruptible_sleep(20, lambda: False)
        errs.append((time.perf_counter() - t0) * 1000 - 20)
    return {"mean_err_ms": round(statistics.mean(errs), 3), "max_err_ms": round(max(errs), 3)}


for name, fn in [
    ("pynput_listener_sees_injected_key", listener_sees_injection),
    ("pynput_globalhotkey_f6_fired", hotkey),
    ("xlib_pointer_and_pixel", pixel_and_pointer),
    ("sleep_20ms_accuracy", sleep_accuracy),
]:
    step(name, fn)

print("PROBE_RESULT " + json.dumps(res, ensure_ascii=False, default=str), flush=True)
