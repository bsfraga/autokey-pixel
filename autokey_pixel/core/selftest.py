"""``--selftest``: confere que o pacote (exe/AppImage) tem tudo o que precisa, sem depender de tela.

Roda o Qt em modo offscreen, abre e fecha a janela principal com uma pasta temporária e
confere os plugins de plataforma do Qt. Sai com código 0 só se tudo passar; o CI usa isso
para barrar um pacote quebrado antes de publicar.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from typing import Callable

from .. import __version__


def _check_profiles() -> str:
    from ..config.profile import Profile, ProfileStore  # noqa: PLC0415

    with tempfile.TemporaryDirectory() as tmp:
        store = ProfileStore(Path(tmp))
        store.save("selftest", Profile(key_id="f5", key_name="F5"))
        if store.load("selftest").key_id != "f5":
            raise RuntimeError("o perfil gravado não voltou igual")
    return "perfil gravado e lido"


def _check_repeat() -> str:
    """Uma repetição de verdade (3 ciclos) contra um backend de mentira: pares pressiona/solta."""
    import threading  # noqa: PLC0415

    from .repeater import Repeater, RepeatSettings  # noqa: PLC0415

    events: list[tuple[str, bool]] = []
    done = threading.Event()
    result: list[object] = []

    def on_stopped(count, error):
        result.extend([count, error])
        done.set()

    rep = Repeater(lambda key, up, scan: events.append((key, up)), on_stopped=on_stopped)
    rep.start(RepeatSettings("f5", False, 15, 10, 0, 0, "uniform", limit=3))
    if not done.wait(5):
        rep.stop()
        raise RuntimeError("a repetição de teste não terminou em 5 s")
    if result[1]:
        raise RuntimeError(f"erro na repetição de teste: {result[1]}")
    if events != [("f5", False), ("f5", True)] * 3:
        raise RuntimeError(f"sequência de teclas inesperada: {events}")
    return "3 ciclos, cada tecla pressionada e solta"


def _check_backend() -> str:
    from ..platform import get_backend  # noqa: PLC0415

    b = get_backend()
    if sys.platform.startswith("linux"):
        # pynput/Xlib carregam o backend por importação dinâmica: se o PyInstaller não os
        # empacotou, as hotkeys falham só em X11. Sem $DISPLAY o import falha por outro
        # motivo (ImportError sem "No module named"), e isso é aceitável aqui.
        import importlib  # noqa: PLC0415

        for mod in ("pynput.keyboard._xorg", "pynput.mouse._xorg", "Xlib.display"):
            try:
                importlib.import_module(mod)
            except ModuleNotFoundError as exc:
                raise RuntimeError(f"módulo {mod} ausente do pacote (hotkeys X11 não funcionariam)") from exc
            except Exception:  # noqa: BLE001 - sem X server; o módulo existe
                pass
    return f"backend {b.name}"


def _check_qt_plugins() -> str:
    from PySide6.QtCore import QLibraryInfo  # noqa: PLC0415

    plugins = Path(QLibraryInfo.path(QLibraryInfo.LibraryPath.PluginsPath)) / "platforms"
    names = sorted(p.name for p in plugins.glob("*")) if plugins.exists() else []
    if sys.platform.startswith("linux"):
        missing = [n for n in ("libqxcb.so",) if n not in names]
        if not any(n.startswith("libqwayland") for n in names):
            missing.append("libqwayland-*")
        if missing:
            raise RuntimeError(f"faltam plugins de plataforma do Qt: {', '.join(missing)}")
    return f"{len(names)} plugin(s) de plataforma do Qt"


class _NullEngine:
    """Hotkeys não fazem parte do selftest (não há sessão gráfica no CI)."""

    def add(self, combo, callback, name=""):
        return object()

    def remove(self, handle):
        pass

    def read_combo(self):
        return ""


def _check_window() -> str:
    from PySide6.QtWidgets import QApplication  # noqa: PLC0415

    from .hotkeys import HotkeyManager  # noqa: PLC0415

    from ..config.profile import ProfileStore  # noqa: PLC0415
    from ..ui.main_window import MainWindow  # noqa: PLC0415

    original = HotkeyManager.engine
    HotkeyManager.engine = property(lambda self: _NullEngine())  # type: ignore[assignment]
    try:
        app = QApplication.instance() or QApplication(sys.argv[:1])
        with tempfile.TemporaryDirectory() as tmp:
            window = MainWindow(ProfileStore(Path(tmp)))
            window.show()
            app.processEvents()
            window.close()
    finally:
        HotkeyManager.engine = original  # type: ignore[assignment]
    return "janela principal abriu e fechou"


CHECKS: list[tuple[str, Callable[[], str]]] = [
    ("perfis", _check_profiles),
    ("repetição", _check_repeat),
    ("plataforma", _check_backend),
    ("plugins do Qt", _check_qt_plugins),
    ("janela", _check_window),
]


def run(write: Callable[[str], None] = print) -> int:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"  # não depende de tela nem de sessão gráfica
    write(f"AutoKey Pixel {__version__} — selftest")
    failed = 0
    for name, check in CHECKS:
        try:
            write(f"  ok     {name}: {check()}")
        except Exception as exc:  # noqa: BLE001 - qualquer falha reprova o pacote
            failed += 1
            write(f"  FALHOU {name}: {type(exc).__name__}: {exc}")
    write("selftest ok" if not failed else f"selftest FALHOU ({failed})")
    return 1 if failed else 0
