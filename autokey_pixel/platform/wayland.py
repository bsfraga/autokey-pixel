"""Backend Wayland: tudo pelos portais do xdg-desktop-portal (sem root, sem libs de sistema).

| Necessidade        | Portal                                            |
|--------------------|---------------------------------------------------|
| hotkey global      | GlobalShortcuts (exige Registry.Register + .desktop) |
| enviar tecla       | RemoteDesktop ``NotifyKeyboardKeycode`` (token persistente) |
| cor / posição      | indisponíveis aqui (etapa seguinte: seletor por captura de tela) |

Medido em Ubuntu/Fedora GNOME 49 e Kubuntu KDE 6.4 (issue #7): jitter de 0,6 a 1,5 ms nas
1000 teclas a 20 ms, token persistente após reiniciar, e o ``BindShortcuts`` falha em
silêncio (código 2, sem diálogo) se o app não estiver registrado.
"""

from __future__ import annotations

import json
import logging
import os
import sys
import threading
from pathlib import Path
from typing import Callable

from . import keys
from .base import Backend, Capabilities, HotkeyEngine
from .portal import PortalClient, PortalError, Response, new_token

log = logging.getLogger(__name__)

APP_ID = "io.github.bsfraga.AutoKeyPixel"
RD = "org.freedesktop.portal.RemoteDesktop"
GS = "org.freedesktop.portal.GlobalShortcuts"
REGISTRY = "org.freedesktop.host.portal.Registry"

DEVICE_KEYBOARD = 1
PERSIST_UNTIL_REVOKED = 2

SHORTCUT_DESCRIPTIONS = {
    "capture": "Capturar o pixel",
    "toggle": "Iniciar/parar a repetição",
    "stop": "Parar (emergência)",
}
_TRIGGER_MODS = {"ctrl": "CTRL", "shift": "SHIFT", "alt": "ALT", "win": "LOGO"}

NO_RECORDING = (
    "No Wayland quem escolhe o atalho é o sistema: o programa só sugere uma combinação. "
    "Para trocar, abra as configurações de atalhos do seu ambiente (GNOME: Configurações > "
    "Aplicativos; KDE: Configurações do Sistema > Atalhos)."
)


# --- estado persistente (token do RemoteDesktop) ---------------------------------------
class PortalState:
    """Guarda o ``restore_token`` num arquivo só do usuário (0600), separado dos perfis."""

    def __init__(self, root: Path | None = None) -> None:
        from ..config.profile import config_dir  # noqa: PLC0415

        self.path = (root or config_dir()) / "portal.json"

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8-sig"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def get(self, key: str) -> str | None:
        value = self._read().get(key)
        return value if isinstance(value, str) and value else None

    def set(self, key: str, value: str | None) -> None:
        data = self._read()
        if value:
            data[key] = value
        else:
            data.pop(key, None)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh)
        except OSError:
            log.exception("Não foi possível guardar %s", self.path)


# --- registro do app no portal -------------------------------------------------------------
def desktop_exec() -> str:
    """Linha ``Exec=`` que inicia este app (AppImage, executável congelado ou código-fonte)."""
    if os.environ.get("APPIMAGE"):
        return os.environ["APPIMAGE"]
    if getattr(sys, "frozen", False):
        return sys.executable
    return f"{sys.executable} -m autokey_pixel.main"


def desktop_entry() -> str:
    return (
        "[Desktop Entry]\nType=Application\nName=AutoKey Pixel\n"
        "Comment=Repetidor de tecla com jitter e captura de pixel\n"
        f"Exec={desktop_exec()}\nTerminal=false\nCategories=Utility;\n"
    )


def ensure_desktop_file(applications_dir: Path | None = None) -> Path:
    """Cria/atualiza ``~/.local/share/applications/<app_id>.desktop`` (exigido pelo portal)."""
    base = applications_dir or Path(
        os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "applications"
    path = base / f"{APP_ID}.desktop"
    text = desktop_entry()
    try:
        if path.read_text(encoding="utf-8") == text:
            return path
    except OSError:
        pass
    base.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    log.info("Arquivo .desktop do portal gravado em %s", path)
    return path


def register_app(client: PortalClient) -> None:
    """Sem isso o ``BindShortcuts`` volta código 2, sem diálogo nenhum (falha silenciosa)."""
    if os.environ.get("FLATPAK_ID") or getattr(client, "app_registered", False):
        return  # num Flatpak o portal já conhece o app; e a conexão só se registra uma vez
    ensure_desktop_file()
    try:
        client.call(REGISTRY, "Register", "sa{sv}", [APP_ID, {}])
        client.app_registered = True
        log.info("Portal: app %s registrado", APP_ID)
    except PortalError as exc:
        # já registrado, ou portal sem a interface (versões antigas): segue e deixa o bind falar
        log.warning("Portal: registro do app não concluído (%s)", exc)


# --- tradução de atalhos ---------------------------------------------------------------------
def to_trigger(combo: str) -> str:
    """``ctrl+shift+c`` -> ``CTRL+SHIFT+c`` (formato ``preferred_trigger`` do portal)."""
    from .x11 import keysym_name  # noqa: PLC0415 - tabela pura de nomes de keysym

    mods, key = [], ""
    for part in (p.strip().lower() for p in combo.split("+") if p.strip()):
        if part in _TRIGGER_MODS:
            mods.append(_TRIGGER_MODS[part])
        else:
            key = part if len(part) == 1 else (keysym_name(part) or part)
    return "+".join([*mods, key]) if key else ""


def _describe(response: Response, what: str) -> None:
    level = logging.INFO if response.ok else logging.WARNING
    log.log(level, "Portal %s: %s", what, response.text)


# --- hotkeys (GlobalShortcuts) --------------------------------------------------------------
class PortalHotkeyEngine(HotkeyEngine):
    """Vários atalhos num só ``BindShortcuts``: o portal os trata como um conjunto."""

    def __init__(self, client_factory: Callable[[], PortalClient]) -> None:
        self._client_factory = client_factory
        self._shortcuts: dict[str, tuple[str, Callable[[], None]]] = {}
        self._lock = threading.Lock()  # só protege o dicionário; nunca segurar durante chamadas ao portal
        self._bind_lock = threading.Lock()  # serializa os BindShortcuts
        self._session: str | None = None
        self._bound: dict[str, str] | None = None
        self._timer: threading.Timer | None = None
        self.triggers: dict[str, str] = {}  # o que o sistema realmente atribuiu
        self.last_error: str | None = None

    def add(self, combo: str, callback: Callable[[], None], name: str = "") -> object:
        name = name or f"akp-{new_token()}"
        trigger = to_trigger(combo)
        if not trigger:
            raise PortalError(f"Atalho inválido: {combo!r}")
        with self._lock:
            self._shortcuts[name] = (trigger, callback)
        self._schedule_bind()
        return name

    def remove(self, handle: object) -> None:
        with self._lock:
            self._shortcuts.pop(str(handle), None)
        self._schedule_bind()

    def read_combo(self) -> str:
        raise PortalError(NO_RECORDING)

    # o HotkeyManager pausa/retoma removendo e recolocando tudo: junta numa só chamada
    def _schedule_bind(self) -> None:
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
            self._timer = threading.Timer(0.3, self._bind)
            self._timer.daemon = True
            self._timer.start()

    def _bind(self) -> None:
        with self._bind_lock:
            with self._lock:
                wanted = {n: t for n, (t, _cb) in self._shortcuts.items()}
            if not wanted or wanted == self._bound:
                return
            try:
                client = self._client_factory()
                if self._session is None:
                    self._session = self._create_session(client)
                shortcuts = [
                    (name, {
                        "description": _variant("s", SHORTCUT_DESCRIPTIONS.get(name, name)),
                        "preferred_trigger": _variant("s", trigger),
                    })
                    for name, trigger in wanted.items()
                ]
                response = client.request(
                    GS, "BindShortcuts", "oa(sa{sv})sa{sv}",
                    lambda opts: [self._session, shortcuts, "", opts])
                _describe(response, "GlobalShortcuts.BindShortcuts")
                if not response.ok:
                    self.last_error = (
                        "O sistema não permitiu os atalhos globais"
                        + (" (o usuário cancelou o diálogo)." if response.code == 1 else ".")
                    )
                    return
                self.last_error = None
                self._bound = wanted
                self.triggers = {
                    sid: str(info.get("trigger_description", ""))
                    for sid, info in response.results.get("shortcuts", [])
                }
                log.info("Atalhos atribuídos pelo sistema: %s", self.triggers)
            except PortalError as exc:
                self.last_error = str(exc)
                log.error("Atalhos globais indisponíveis: %s", exc)

    def _create_session(self, client: PortalClient) -> str:
        register_app(client)
        client.subscribe(GS, "Activated", self._on_activated)
        token = new_token()
        response = client.request(
            GS, "CreateSession", "a{sv}",
            lambda opts: [{**opts, "session_handle_token": _variant("s", token)}])
        _describe(response, "GlobalShortcuts.CreateSession")
        if not response.ok:
            raise PortalError("O portal de atalhos globais recusou a sessão.")
        return str(response.results["session_handle"])

    def _on_activated(self, body: list) -> None:
        shortcut_id = body[1]
        with self._lock:
            entry = self._shortcuts.get(shortcut_id)
        if entry is not None:
            entry[1]()


# --- backend --------------------------------------------------------------------------------
def _variant(sig: str, value):
    from dbus_fast import Variant  # noqa: PLC0415

    return Variant(sig, value)


class WaylandBackend(Backend):
    name = "wayland"
    capabilities = Capabilities(
        send_key=True, hotkeys=True, hotkey_recording=False,
        cursor_pos=False, pixel=False, screen_picker=True, scancode_mode=False,
        always_on_top=False, elevation=False,
        reason="No Wayland o programa não vê o cursor: o ponto é escolhido numa captura da tela.",
    )

    def __init__(self, state: PortalState | None = None) -> None:
        self._state = state
        self._client: PortalClient | None = None
        self._client_lock = threading.Lock()
        self._rd_session: str | None = None
        self._rd_lock = threading.Lock()
        self._engine: PortalHotkeyEngine | None = None

    @property
    def state(self) -> PortalState:
        if self._state is None:
            self._state = PortalState()
        return self._state

    def client(self) -> PortalClient:
        with self._client_lock:
            if self._client is None:
                client = PortalClient()
                client.connect()
                self._client = client
            return self._client

    # --- teclas --------------------------------------------------------------------------
    def prepare_input(self) -> None:
        """Abre a sessão de RemoteDesktop (pode mostrar um diálogo na primeira vez)."""
        self._ensure_rd_session()

    def _ensure_rd_session(self) -> str:
        with self._rd_lock:
            if self._rd_session is not None:
                return self._rd_session
            client = self.client()
            token = self.state.get("remote_desktop_token")
            for attempt_token in ([token, None] if token else [None]):
                session = self._start_rd(client, attempt_token)
                if session:
                    self._rd_session = session
                    return session
                if attempt_token:
                    log.warning("Portal: token do RemoteDesktop inválido; pedindo permissão de novo")
                    self.state.set("remote_desktop_token", None)
            raise PortalError(
                "O sistema não permitiu o envio de teclas. Aceite o diálogo "
                "\"Controle remoto\" quando ele aparecer e tente de novo."
            )

    def _start_rd(self, client: PortalClient, restore_token: str | None) -> str | None:
        session_token = new_token()
        created = client.request(
            RD, "CreateSession", "a{sv}",
            lambda opts: [{**opts, "session_handle_token": _variant("s", session_token)}])
        _describe(created, "RemoteDesktop.CreateSession")
        if not created.ok:
            raise PortalError("O portal RemoteDesktop recusou criar a sessão.")
        session = str(created.results["session_handle"])
        select_opts = {
            "types": _variant("u", DEVICE_KEYBOARD),
            "persist_mode": _variant("u", PERSIST_UNTIL_REVOKED),
        }
        if restore_token:
            select_opts["restore_token"] = _variant("s", restore_token)
        selected = client.request(
            RD, "SelectDevices", "oa{sv}", lambda opts: [session, {**select_opts, **opts}])
        _describe(selected, "RemoteDesktop.SelectDevices")
        if not selected.ok:
            return None
        started = client.request(RD, "Start", "osa{sv}", lambda opts: [session, "", opts])
        _describe(started, "RemoteDesktop.Start")
        if not started.ok:
            return None
        new_restore = started.results.get("restore_token")
        if new_restore:
            self.state.set("remote_desktop_token", str(new_restore))
        return session

    def send_key(self, key_id: str, up: bool, use_scancode: bool = True) -> None:
        code = keys.evdev_from_key_id(key_id)
        if not code:
            raise PortalError(f"A tecla {key_id!r} não tem código no Linux.")
        session = self._ensure_rd_session()
        self.client().call(RD, "NotifyKeyboardKeycode", "oa{sv}iu",
                           [session, {}, code, 0 if up else 1], timeout=5.0)

    # --- hotkeys -------------------------------------------------------------------------
    def hotkey_engine(self) -> HotkeyEngine:
        if self._engine is None:
            self._engine = PortalHotkeyEngine(self.client)
        return self._engine

    # --- tela ------------------------------------------------------------------------------
    def cursor_pos(self) -> tuple[int, int]:
        raise PortalError(
            "No Wayland o programa não vê a posição do cursor; escolha o ponto no seletor de tela."
        )

    def pixel_at(self, x: int, y: int) -> tuple[int, int, int]:
        raise PortalError("No Wayland a cor é lida da captura de tela, não direto do pixel.")

    def grab_screen(self) -> str:
        """Screenshot sem interação (a 1ª vez o sistema pede permissão). Devolve o caminho do PNG."""
        client = self.client()
        register_app(client)  # a permissão fica ligada ao app_id
        response = client.request(
            "org.freedesktop.portal.Screenshot", "Screenshot", "sa{sv}",
            lambda opts: ["", {**opts, "interactive": _variant("b", False)}])
        _describe(response, "Screenshot.Screenshot")
        uri = response.results.get("uri") if response.ok else None
        if not uri:
            raise PortalError(
                "O sistema não permitiu capturar a tela. Aceite o pedido de permissão "
                "quando ele aparecer e tente de novo."
            )
        from urllib.parse import unquote, urlparse  # noqa: PLC0415

        parsed = urlparse(str(uri))
        if parsed.scheme != "file":
            raise PortalError(f"Resposta inesperada do portal de captura: {uri}")
        return unquote(parsed.path)

    def shutdown(self) -> None:
        if self._client is not None:
            self._client.close()
