"""Escolha do backend de plataforma em tempo de execução."""

from __future__ import annotations

import os
import sys
from typing import Mapping

from .base import Backend, Capabilities, HotkeyEngine

__all__ = ["Backend", "Capabilities", "HotkeyEngine", "detect", "get_backend", "set_backend"]

_backend: Backend | None = None


def detect(platform: str | None = None, env: Mapping[str, str] | None = None) -> str:
    """Nome do backend para este sistema: ``windows``, ``x11``, ``wayland`` ou ``unsupported``.

    Em Linux vale ``XDG_SESSION_TYPE``; se faltar, ``WAYLAND_DISPLAY`` e depois ``DISPLAY``.
    """
    platform = sys.platform if platform is None else platform
    env = os.environ if env is None else env
    if platform == "win32":
        return "windows"
    if platform.startswith("linux"):
        session = (env.get("XDG_SESSION_TYPE") or "").lower()
        if session == "wayland":
            return "wayland"
        if session == "x11":
            return "x11"
        if env.get("WAYLAND_DISPLAY"):
            return "wayland"
        if env.get("DISPLAY"):
            return "x11"
        return "x11"  # sem pista nenhuma: o backend X11 explica a falta de $DISPLAY
    return "unsupported"


def _create(name: str) -> Backend:
    if name == "windows":
        from .windows import WindowsBackend  # noqa: PLC0415

        return WindowsBackend()
    if name == "x11":
        from .x11 import X11Backend  # noqa: PLC0415

        return X11Backend()
    from .unavailable import UnavailableBackend  # noqa: PLC0415

    if name == "wayland":
        return UnavailableBackend(
            name, "O backend Wayland do Linux ainda não foi implementado nesta versão."
        )
    return UnavailableBackend(name, f"Sistema não suportado: {sys.platform}.")


def get_backend() -> Backend:
    global _backend
    if _backend is None:
        _backend = _create(detect())
    return _backend


def set_backend(backend: Backend | None) -> None:
    """Para testes: troca (ou limpa) o backend em uso."""
    global _backend
    _backend = backend
