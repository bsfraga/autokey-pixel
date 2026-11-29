"""Interface comum dos backends de plataforma (Windows, X11, Wayland)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class Capabilities:
    """O que o backend consegue fazer; a interface desabilita o que faltar."""

    send_key: bool = False
    hotkeys: bool = False
    hotkey_recording: bool = True  # gravar a combinação no app (no Wayland o sistema escolhe)
    cursor_pos: bool = False  # posição X/Y do cursor (indisponível no Wayland)
    pixel: bool = False  # cor do pixel
    screen_picker: bool = False  # sem cursor/cor diretos: o usuário escolhe o ponto numa captura de tela
    scancode_mode: bool = False  # envio por scan code além de virtual key
    always_on_top: bool = False
    elevation: bool = False  # "reiniciar como administrador" faz sentido
    reason: str = ""  # por que algo falta (mostrado ao usuário)


class HotkeyEngine(ABC):
    """Baixo nível: registra combinações globais (``ctrl+shift+c``) e grava uma nova."""

    @abstractmethod
    def add(self, combo: str, callback: Callable[[], None], name: str = "") -> object:
        """Registra ``combo``; devolve um identificador para ``remove``.

        ``name`` é um identificador estável (capture/toggle/stop) para backends em que o
        sistema guarda as escolhas do usuário por id (Wayland).
        """

    @abstractmethod
    def remove(self, handle: object) -> None: ...

    @abstractmethod
    def read_combo(self) -> str:
        """Bloqueia até o usuário pressionar uma combinação e a devolve no formato do perfil."""


class Backend(ABC):
    name: str = "?"
    capabilities: Capabilities = Capabilities()

    # --- teclado -----------------------------------------------------------
    @abstractmethod
    def send_key(self, key_id: str, up: bool, use_scancode: bool = True) -> None:
        """Um evento de tecla pressionada/solta para o ``key_id`` portátil."""

    @abstractmethod
    def hotkey_engine(self) -> HotkeyEngine: ...

    # --- tela --------------------------------------------------------------
    @abstractmethod
    def cursor_pos(self) -> tuple[int, int]: ...

    @abstractmethod
    def pixel_at(self, x: int, y: int) -> tuple[int, int, int]: ...

    # --- processo ----------------------------------------------------------
    def set_dpi_awareness(self) -> None:
        """Antes de carregar o Qt; só o Windows precisa."""

    def is_elevated(self) -> bool:
        return False

    def relaunch_elevated(self) -> bool:
        return False

    def message_box(self, text: str, title: str = "AutoKey Pixel") -> None:
        """Aviso quando não há console (exe sem janela de terminal)."""

    def grab_screen(self) -> str:
        """Captura a tela inteira e devolve o caminho de uma imagem PNG (``screen_picker``)."""
        raise OSError("Captura de tela não disponível neste sistema.")

    def prepare_input(self) -> None:
        """Antes de enviar teclas (Wayland pede permissão ao usuário na primeira vez)."""

    def shutdown(self) -> None:
        """Ao fechar o app."""
