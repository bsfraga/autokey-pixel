"""Backend Wayland contra um portal *simulado* num barramento D-Bus privado.

Isto confere o nosso lado do protocolo (Request/Response, token, registro, atalhos). Que os
portais reais se comportam assim foi medido nas VMs (issue #7); o teste real fica no checklist.
"""

import asyncio
import os
import shutil
import stat
import subprocess
import threading
import time

import pytest

pytest.importorskip("dbus_fast")
pytestmark = pytest.mark.skipif(not shutil.which("dbus-daemon"), reason="precisa do dbus-daemon")

from dbus_fast import Message, Variant  # noqa: E402
from dbus_fast.aio import MessageBus  # noqa: E402
from dbus_fast.service import ServiceInterface, method  # noqa: E402

from autokey_pixel.core.hotkeys import HotkeyManager  # noqa: E402
from autokey_pixel.platform import wayland  # noqa: E402
from autokey_pixel.platform.portal import PortalError  # noqa: E402
from autokey_pixel.platform.wayland import PortalState, WaylandBackend, to_trigger  # noqa: E402

PATH = "/org/freedesktop/portal/desktop"


class MockPortal:
    """Faz o papel do xdg-desktop-portal: responde pelo sinal Request.Response."""

    def __init__(self):
        self.keys, self.registered, self.bound, self.rd_selects = [], [], {}, []
        self.rd_start_code = 0
        self.bad_token = None  # token que o portal "não reconhece"
        self.bind_code = 0
        self.screenshot_code, self.screenshot_uri, self.screenshot_options = 0, "", {}
        self._sender = None
        self.bus = None
        self.loop = asyncio.new_event_loop()
        self.ready = threading.Event()

    # -- infraestrutura -------------------------------------------------------------
    def start(self):
        threading.Thread(target=self._run, daemon=True).start()
        assert self.ready.wait(10)

    def _run(self):
        asyncio.set_event_loop(self.loop)
        self.loop.run_until_complete(self._serve())
        self.ready.set()
        self.loop.run_forever()

    async def _serve(self):
        self.bus = await MessageBus().connect()
        self.bus.add_message_handler(self._remember_sender)
        mock = self
        for iface in (_RemoteDesktop(mock), _GlobalShortcuts(mock), _Screenshot(mock), _Registry(mock)):
            self.bus.export(PATH, iface)
        await self.bus.request_name("org.freedesktop.portal.Desktop")

    def _remember_sender(self, msg):
        if msg.message_type.name == "METHOD_CALL":
            self._sender = msg.sender

    def respond(self, options, code, results):
        """Devolve o caminho do Request e dispara o Response logo depois."""
        token = options["handle_token"].value
        path = f"/org/freedesktop/portal/desktop/request/{self._sender.lstrip(':').replace('.', '_')}/{token}"

        async def later():
            await asyncio.sleep(0.05)
            await self.bus.send(Message.new_signal(
                path, "org.freedesktop.portal.Request", "Response", "ua{sv}", [code, results]))

        self.loop.create_task(later())
        return path

    def activate(self, shortcut_id):
        async def go():
            await self.bus.send(Message.new_signal(
                PATH, "org.freedesktop.portal.GlobalShortcuts", "Activated", "osta{sv}",
                [PATH + "/session/x", shortcut_id, 0, {}]))

        asyncio.run_coroutine_threadsafe(go(), self.loop).result(5)


class _RemoteDesktop(ServiceInterface):
    def __init__(self, mock):
        super().__init__("org.freedesktop.portal.RemoteDesktop")
        self.m = mock

    @method()
    def CreateSession(self, options: "a{sv}") -> "o":
        return self.m.respond(options, 0, {"session_handle": Variant("s", PATH + "/session/rd")})

    @method()
    def SelectDevices(self, session: "o", options: "a{sv}") -> "o":
        self.m.rd_selects.append({k: v.value for k, v in options.items() if k != "handle_token"})
        return self.m.respond(options, 0, {})

    @method()
    def Start(self, session: "o", parent: "s", options: "a{sv}") -> "o":
        token = self.m.rd_selects[-1].get("restore_token")
        if self.m.rd_start_code or (token and token == self.m.bad_token):
            return self.m.respond(options, self.m.rd_start_code or 2, {})
        return self.m.respond(options, 0, {"restore_token": Variant("s", "tok-" + str(len(self.m.rd_selects)))})

    @method()
    def NotifyKeyboardKeycode(self, session: "o", options: "a{sv}", keycode: "i", state: "u"):
        self.m.keys.append((keycode, state))


class _GlobalShortcuts(ServiceInterface):
    def __init__(self, mock):
        super().__init__("org.freedesktop.portal.GlobalShortcuts")
        self.m = mock

    @method()
    def CreateSession(self, options: "a{sv}") -> "o":
        return self.m.respond(options, 0, {"session_handle": Variant("s", PATH + "/session/gs")})

    @method()
    def BindShortcuts(self, session: "o", shortcuts: "a(sa{sv})", parent: "s", options: "a{sv}") -> "o":
        if self.m.bind_code:
            return self.m.respond(options, self.m.bind_code, {})
        self.m.bound = {sid: info["preferred_trigger"].value for sid, info in shortcuts}
        granted = [[sid, {"trigger_description": Variant("s", t)}] for sid, t in self.m.bound.items()]
        return self.m.respond(options, 0, {"shortcuts": Variant("a(sa{sv})", granted)})


class _Screenshot(ServiceInterface):
    def __init__(self, mock):
        super().__init__("org.freedesktop.portal.Screenshot")
        self.m = mock

    @method()
    def Screenshot(self, parent: "s", options: "a{sv}") -> "o":
        self.m.screenshot_options = {k: v.value for k, v in options.items() if k != "handle_token"}
        if self.m.screenshot_code:
            return self.m.respond(options, self.m.screenshot_code, {})
        return self.m.respond(options, 0, {"uri": Variant("s", self.m.screenshot_uri)})


class _Registry(ServiceInterface):
    def __init__(self, mock):
        super().__init__("org.freedesktop.host.portal.Registry")
        self.m = mock

    @method()
    def Register(self, app_id: "s", options: "a{sv}"):
        self.m.registered.append(app_id)


@pytest.fixture
def portal(monkeypatch, tmp_path):
    daemon = subprocess.Popen(["dbus-daemon", "--session", "--nofork", "--print-address=1"],
                              stdout=subprocess.PIPE, text=True)
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", daemon.stdout.readline().strip())
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.delenv("FLATPAK_ID", raising=False)
    mock = MockPortal()
    mock.start()
    yield mock
    daemon.terminate()
    daemon.wait(5)


def _backend(tmp_path):
    return WaylandBackend(PortalState(tmp_path / "cfg"))


def wait_for(cond, secs=5):
    end = time.time() + secs
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_to_trigger():
    assert to_trigger("ctrl+shift+c") == "CTRL+SHIFT+c"
    assert to_trigger("f6") == "F6"
    assert to_trigger("win+space") == "LOGO+space"
    assert to_trigger("") == ""


def test_send_keys_and_persist_token(portal, tmp_path):
    b = _backend(tmp_path)
    b.prepare_input()
    b.send_key("e", False)
    b.send_key("e", True)
    assert portal.keys == [(18, 1), (18, 0)]  # evdev KEY_E, pressionada e solta
    token_file = tmp_path / "cfg" / "portal.json"
    assert "tok-" in token_file.read_text()
    if os.name == "posix":
        assert stat.S_IMODE(token_file.stat().st_mode) == 0o600
    b.shutdown()

    b2 = _backend(tmp_path)  # outra execução: reaproveita o token, sem novo diálogo
    b2.prepare_input()
    assert portal.rd_selects[-1]["restore_token"].startswith("tok-")
    assert portal.rd_selects[-1]["persist_mode"] == 2
    b2.shutdown()


def test_invalid_saved_token_is_replaced(portal, tmp_path):
    state = PortalState(tmp_path / "cfg")
    state.set("remote_desktop_token", "velho")
    portal.bad_token = "velho"
    b = WaylandBackend(state)
    b.prepare_input()
    assert [s.get("restore_token") for s in portal.rd_selects] == ["velho", None]
    assert state.get("remote_desktop_token").startswith("tok-")
    b.shutdown()


def test_denied_permission_is_a_clear_error(portal, tmp_path):
    portal.rd_start_code = 1
    b = _backend(tmp_path)
    with pytest.raises(PortalError, match="não permitiu"):
        b.prepare_input()
    b.shutdown()


def test_unknown_key(portal, tmp_path):
    b = _backend(tmp_path)
    with pytest.raises(PortalError, match="não tem código"):
        b.send_key("vk:0xba", False)


def test_hotkeys_bind_once_and_fire(portal, tmp_path):
    b = _backend(tmp_path)
    mgr = HotkeyManager(b.hotkey_engine())
    hits = []
    mgr.set("capture", "ctrl+shift+c", lambda: hits.append("capture"))
    mgr.set("toggle", "f6", lambda: hits.append("toggle"))
    mgr.set("stop", "f12", lambda: hits.append("stop"))
    assert wait_for(lambda: len(portal.bound) == 3)
    assert portal.bound == {"capture": "CTRL+SHIFT+c", "toggle": "F6", "stop": "F12"}
    assert portal.registered == [wayland.APP_ID]
    desktop = tmp_path / "data" / "applications" / f"{wayland.APP_ID}.desktop"
    assert "Exec=" in desktop.read_text()
    portal.activate("toggle")
    assert wait_for(lambda: hits == ["toggle"])
    assert wait_for(lambda: b.hotkey_engine().triggers.get("toggle") == "F6")
    b.shutdown()


def test_pause_resume_rebinds_only_when_changed(portal, tmp_path):
    b = _backend(tmp_path)
    mgr = HotkeyManager(b.hotkey_engine())
    mgr.set("toggle", "f6", lambda: None)
    assert wait_for(lambda: portal.bound == {"toggle": "F6"})
    mgr.pause()
    mgr.resume()  # tira e recoloca o mesmo atalho: nada novo para o portal
    time.sleep(0.6)
    assert portal.bound == {"toggle": "F6"}
    b.shutdown()


def test_bind_refused_is_reported(portal, tmp_path):
    portal.bind_code = 2
    b = _backend(tmp_path)
    eng = b.hotkey_engine()
    eng.add("f6", lambda: None, "toggle")
    assert wait_for(lambda: eng.last_error is not None)
    assert "não permitiu" in eng.last_error
    b.shutdown()


def test_recording_is_explained(portal, tmp_path):
    with pytest.raises(PortalError, match="configurações"):
        _backend(tmp_path).hotkey_engine().read_combo()


def test_grab_screen_returns_the_png_path(portal, tmp_path):
    portal.screenshot_uri = "file:///tmp/Captura%20de%20tela.png"
    b = _backend(tmp_path)
    assert b.grab_screen() == "/tmp/Captura de tela.png"
    assert portal.screenshot_options == {"interactive": False}  # sem a interface do sistema
    assert portal.registered == [wayland.APP_ID]
    b.shutdown()


def test_grab_screen_denied(portal, tmp_path):
    portal.screenshot_code = 1
    b = _backend(tmp_path)
    with pytest.raises(PortalError, match="não permitiu capturar"):
        b.grab_screen()
    b.shutdown()


def test_app_is_registered_only_once_per_connection(portal, tmp_path):
    portal.screenshot_uri = "file:///tmp/x.png"
    b = _backend(tmp_path)
    b.grab_screen()
    b.grab_screen()
    eng = b.hotkey_engine()
    eng.add("f6", lambda: None, "toggle")
    assert wait_for(lambda: portal.bound == {"toggle": "F6"})
    assert portal.registered == [wayland.APP_ID]  # o portal reclama de registro repetido
    b.shutdown()
