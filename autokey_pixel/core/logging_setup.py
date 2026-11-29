"""Log em arquivo rotativo, captura de erros que de outra forma somem e dados do sistema.

O executável é gerado com ``--windowed`` (sem console, ``sys.stderr`` é ``None``),
então qualquer exceção em slot do Qt ou em thread desapareceria sem rastro.
Aqui tudo vai para ``<pasta de configuração>/logs/autokey-pixel.log``.
"""

from __future__ import annotations

import faulthandler
import json
import locale
import logging
import os
import platform
import sys
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .. import __version__
from ..config.profile import config_dir
from ..platform import get_backend

LOGGER_NAME = "autokey_pixel"
LOG_FILE = "autokey-pixel.log"
FAULT_FILE = "faulthandler.log"
LOG_SETTINGS_FILE = "log_settings.json"
MAX_BYTES = 1_000_000
BACKUPS = 5
ENV_LEVEL = "AUTOKEY_LOG_LEVEL"
FORMAT = "%(asctime)s.%(msecs)03d %(levelname)-8s [%(threadName)s] %(name)s: %(message)s"
DATEFMT = "%Y-%m-%d %H:%M:%S"

log = logging.getLogger(__name__)

_state: dict = {"handler": None, "fault_file": None, "hooks": False, "qt_handler": False}


def log_dir(root: Path | None = None) -> Path:
    return (root or config_dir()) / "logs"


def _parse_level(value: str | None) -> int | None:
    if not value:
        return None
    value = value.strip().upper()
    if value.isdigit():
        return int(value)
    level = logging.getLevelName(value)
    return level if isinstance(level, int) else None


def read_debug_flag(root: Path | None = None) -> bool:
    try:
        data = json.loads(((root or config_dir()) / LOG_SETTINGS_FILE).read_text(encoding="utf-8-sig"))
        return bool(isinstance(data, dict) and data.get("debug"))
    except (OSError, ValueError):
        return False


def write_debug_flag(enabled: bool, root: Path | None = None) -> None:
    base = root or config_dir()
    try:
        base.mkdir(parents=True, exist_ok=True)
        (base / LOG_SETTINGS_FILE).write_text(json.dumps({"debug": bool(enabled)}), encoding="utf-8")
    except OSError:
        log.exception("Não foi possível gravar %s", LOG_SETTINGS_FILE)


def resolve_level(explicit: int | str | None = None, root: Path | None = None) -> int:
    """Prioridade: argumento > variável AUTOKEY_LOG_LEVEL > opção "Log detalhado" > INFO."""
    if isinstance(explicit, int):
        return explicit
    for candidate in (explicit, os.environ.get(ENV_LEVEL)):
        level = _parse_level(candidate)
        if level is not None:
            return level
    return logging.DEBUG if read_debug_flag(root) else logging.INFO


def setup_logging(
    level: int | str | None = None,
    root: Path | None = None,
    max_bytes: int = MAX_BYTES,
    backups: int = BACKUPS,
) -> Path:
    """Configure the rotating file log. Safe to call more than once (reconfigures)."""
    directory = log_dir(root)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / LOG_FILE
    logger = logging.getLogger(LOGGER_NAME)
    shutdown_logging()
    handler = RotatingFileHandler(path, maxBytes=max_bytes, backupCount=backups, encoding="utf-8")
    handler.setFormatter(logging.Formatter(FORMAT, DATEFMT))
    logger.addHandler(handler)
    logger.setLevel(resolve_level(level, root))
    _state["handler"] = handler
    return path


def set_level(level: int) -> None:
    logging.getLogger(LOGGER_NAME).setLevel(level)


def shutdown_logging() -> None:
    handler = _state.get("handler")
    if handler is not None:
        logging.getLogger(LOGGER_NAME).removeHandler(handler)
        try:
            handler.close()
        except OSError:
            pass
        _state["handler"] = None


# --------------------------------------------------------------- erros que somem
def install_exception_hooks(root: Path | None = None) -> None:
    """Send uncaught exceptions (main thread, other threads, Qt slots) to the log."""
    if _state["hooks"]:
        return
    _state["hooks"] = True
    previous = sys.excepthook

    def excepthook(exc_type, exc, tb):
        if issubclass(exc_type, KeyboardInterrupt):
            previous(exc_type, exc, tb)
            return
        log.critical("Exceção não tratada", exc_info=(exc_type, exc, tb))
        if sys.stderr is not None:
            previous(exc_type, exc, tb)

    sys.excepthook = excepthook

    previous_thread = threading.excepthook

    def thread_hook(args):
        if args.exc_type is SystemExit:
            return
        name = args.thread.name if args.thread else "?"
        log.critical(
            "Exceção não tratada na thread %s", name,
            exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
        )
        if sys.stderr is not None:
            previous_thread(args)

    threading.excepthook = thread_hook

    def unraisable(u):
        log.error(
            "Exceção ignorada em %r: %s", u.object, u.err_msg or "",
            exc_info=(u.exc_type, u.exc_value, u.exc_traceback) if u.exc_type else None,
        )

    sys.unraisablehook = unraisable

    try:  # queda nativa (segfault etc.) deixa o rastreio em faulthandler.log
        directory = log_dir(root)
        directory.mkdir(parents=True, exist_ok=True)
        fault = open(directory / FAULT_FILE, "a", encoding="utf-8")  # noqa: SIM115 - fica aberto de propósito
        fault.write(f"\n--- início {platform.platform()} v{__version__} ---\n")
        fault.flush()
        faulthandler.enable(file=fault, all_threads=True)
        _state["fault_file"] = fault
    except (OSError, RuntimeError, ValueError):
        log.exception("faulthandler indisponível")


def install_qt_message_handler() -> None:
    """Route Qt's own warnings/errors to the log (call after PySide6 is importable)."""
    if _state["qt_handler"]:
        return
    from PySide6.QtCore import QtMsgType, qInstallMessageHandler  # noqa: PLC0415

    levels = {
        QtMsgType.QtDebugMsg: logging.DEBUG,
        QtMsgType.QtInfoMsg: logging.INFO,
        QtMsgType.QtWarningMsg: logging.WARNING,
        QtMsgType.QtCriticalMsg: logging.ERROR,
        QtMsgType.QtFatalMsg: logging.CRITICAL,
    }
    qt_log = logging.getLogger(f"{LOGGER_NAME}.qt")

    def handler(mode, context, message):
        qt_log.log(levels.get(mode, logging.WARNING), "%s", message)

    qInstallMessageHandler(handler)
    _state["qt_handler"] = True


# --------------------------------------------------------------- dados do sistema
def _safe(fn, default=None):
    try:
        return fn()
    except Exception:  # noqa: BLE001 - diagnóstico nunca pode derrubar o app
        return default


def system_info(root: Path | None = None) -> dict:
    """Environment facts that help reproduce a bug report (no personal data)."""
    base = root or config_dir()
    info: dict = {
        "app_version": __version__,
        "python": sys.version.replace("\n", " "),
        "executable_congelado": bool(getattr(sys, "frozen", False)),
        "sistema": platform.platform(),
        "maquina": platform.machine(),
        "locale": _safe(lambda: ".".join(str(p) for p in locale.getlocale() if p) or "?", "?"),
        "pasta_de_configuracao": str(base),
        "pasta_de_logs": str(log_dir(root)),
        "nivel_de_log": logging.getLevelName(logging.getLogger(LOGGER_NAME).getEffectiveLevel()),
        "backend": _safe(lambda: get_backend().name, "?"),
        "admin": _safe(get_backend().is_elevated, False) if sys.platform == "win32" else None,
    }
    if sys.platform.startswith("linux"):
        osr = _safe(platform.freedesktop_os_release, {}) or {}
        info.update(
            distro=osr.get("PRETTY_NAME") or osr.get("NAME"),
            kernel=platform.release(),
            sessao=os.environ.get("XDG_SESSION_TYPE"),
            desktop=os.environ.get("XDG_CURRENT_DESKTOP"),
            wayland_display=bool(os.environ.get("WAYLAND_DISPLAY")),
            x_display=bool(os.environ.get("DISPLAY")),
            appimage=bool(os.environ.get("APPIMAGE")),
            flatpak=bool(os.environ.get("FLATPAK_ID")),
        )
    elif sys.platform == "win32":
        info["windows"] = _safe(lambda: " ".join(platform.win32_ver()[:2]), "?")

    def qt_versions():
        import PySide6  # noqa: PLC0415
        from PySide6 import QtCore  # noqa: PLC0415

        return {"pyside6": PySide6.__version__, "qt": QtCore.qVersion()}

    info.update(_safe(qt_versions, {}) or {})

    def screens():
        from PySide6.QtGui import QGuiApplication  # noqa: PLC0415

        if QGuiApplication.instance() is None:
            return None
        return [
            {
                "nome": s.name(),
                "tamanho": f"{s.size().width()}x{s.size().height()}",
                "escala": s.devicePixelRatio(),
                "dpi": round(s.logicalDotsPerInch()),
            }
            for s in QGuiApplication.screens()
        ]

    info["telas"] = _safe(screens)

    def qt_platform():
        from PySide6.QtGui import QGuiApplication  # noqa: PLC0415

        return QGuiApplication.platformName() if QGuiApplication.instance() else None

    info["plataforma_qt"] = _safe(qt_platform)
    return info


def log_startup(logger: logging.Logger | None = None, root: Path | None = None) -> None:
    logger = logger or log
    logger.info("=" * 60)
    logger.info("AutoKey Pixel %s iniciando", __version__)
    for key, value in system_info(root).items():
        if value not in (None, {}, []):
            logger.info("  %s: %s", key, value)
