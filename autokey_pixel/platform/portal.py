"""Cliente mínimo do xdg-desktop-portal sobre ``dbus-fast`` (sem root, sem libs de sistema).

Roda um laço asyncio numa thread própria e oferece uma API síncrona, para ser usada de
qualquer thread do app (a da repetição, a de hotkeys, a da interface).

Convenção dos portais: métodos como ``CreateSession`` e ``Start`` devolvem o caminho de um
objeto *Request*; o resultado chega depois no sinal ``Response(code, results)`` desse objeto.
O caminho é previsível (``.../request/<remetente>/<handle_token>``), então assinamos o sinal
**antes** de chamar o método, para não perder respostas rápidas.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import threading
from dataclasses import dataclass
from typing import Any, Callable

log = logging.getLogger(__name__)

DEST = "org.freedesktop.portal.Desktop"
PATH = "/org/freedesktop/portal/desktop"
REQUEST_IFACE = "org.freedesktop.portal.Request"

# código de resposta do portal
RESPONSE_OK, RESPONSE_CANCELLED, RESPONSE_OTHER = 0, 1, 2
_RESPONSE_TEXT = {
    RESPONSE_OK: "permitido",
    RESPONSE_CANCELLED: "negado ou cancelado pelo usuário",
    RESPONSE_OTHER: "falhou (o portal recusou, sem diálogo)",
}


class PortalError(OSError):
    """Falha ao falar com o portal (indisponível, negado, expirou…)."""


@dataclass
class Response:
    code: int
    results: dict[str, Any]

    @property
    def ok(self) -> bool:
        return self.code == RESPONSE_OK

    @property
    def text(self) -> str:
        return _RESPONSE_TEXT.get(self.code, f"código {self.code}")


def new_token() -> str:
    return "akp" + secrets.token_hex(6)


def unwrap(value: Any) -> Any:
    """Variants do dbus-fast -> valores Python simples (recursivo)."""
    from dbus_fast import Variant  # noqa: PLC0415

    if isinstance(value, Variant):
        return unwrap(value.value)
    if isinstance(value, dict):
        return {k: unwrap(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [unwrap(v) for v in value]
    return value


class PortalClient:
    """Conexão com o barramento de sessão e com o portal, com chamadas bloqueantes."""

    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._bus = None
        self._lock = threading.Lock()
        self._signal_handlers: list[tuple[str, str, Callable[[list], None]]] = []
        self._pending: dict[str, asyncio.Future] = {}
        self.app_registered = False  # Registry.Register já feito nesta conexão

    # -- ciclo de vida ----------------------------------------------------------------
    def connect(self, timeout: float = 10.0) -> None:
        with self._lock:
            if self._bus is not None:
                return
            ready = threading.Event()
            self._loop = asyncio.new_event_loop()

            def run() -> None:
                asyncio.set_event_loop(self._loop)
                ready.set()
                self._loop.run_forever()

            self._thread = threading.Thread(target=run, name="portal-dbus", daemon=True)
            self._thread.start()
            ready.wait()
            try:
                self._bus = self._run(self._connect(), timeout)
            except Exception as exc:  # noqa: BLE001
                self._stop_loop()
                raise PortalError(
                    f"Não foi possível conectar ao barramento D-Bus da sessão: {exc}"
                ) from exc

    async def _connect(self):
        from dbus_fast import BusType  # noqa: PLC0415
        from dbus_fast.aio import MessageBus  # noqa: PLC0415

        bus = await MessageBus(bus_type=BusType.SESSION).connect()
        bus.add_message_handler(self._on_message)
        return bus

    def close(self) -> None:
        with self._lock:
            bus, self._bus = self._bus, None
        if bus is not None and self._loop is not None:
            try:
                self._run(self._disconnect(bus), 3.0)
            except Exception:  # noqa: BLE001 - encerrando de qualquer jeito
                log.debug("Falha ao desconectar do D-Bus", exc_info=True)
        self._stop_loop()

    @staticmethod
    async def _disconnect(bus) -> None:
        bus.disconnect()
        await asyncio.wait_for(bus.wait_for_disconnect(), 2.0)

    def _stop_loop(self) -> None:
        loop, self._loop = self._loop, None
        if loop is not None:
            loop.call_soon_threadsafe(loop.stop)

    @property
    def connected(self) -> bool:
        return self._bus is not None

    @property
    def unique_name(self) -> str:
        return self._bus.unique_name

    def _run(self, coro, timeout: float | None):
        assert self._loop is not None
        fut = asyncio.run_coroutine_threadsafe(coro, self._loop)
        try:
            return fut.result(timeout)
        except TimeoutError as exc:
            fut.cancel()
            raise PortalError("O portal não respondeu a tempo.") from exc

    # -- chamadas ---------------------------------------------------------------------
    def call(self, interface: str, method: str, signature: str, body: list,
             timeout: float = 10.0, path: str = PATH) -> list:
        """Chamada simples (sem Request/Response). Devolve o corpo da resposta."""
        return self._run(self._call(interface, method, signature, body, path), timeout)

    async def _call(self, interface, method, signature, body, path=PATH):
        from dbus_fast import Message, MessageType  # noqa: PLC0415

        reply = await self._bus.call(Message(
            destination=DEST, path=path, interface=interface, member=method,
            signature=signature, body=body))
        if reply.message_type == MessageType.ERROR:
            raise PortalError(f"{interface}.{method}: {reply.error_name}: {reply.body}")
        return reply.body

    def get_property(self, interface: str, name: str, timeout: float = 5.0) -> Any:
        body = self.call("org.freedesktop.DBus.Properties", "Get", "ss", [interface, name], timeout)
        return unwrap(body[0])

    def request(self, interface: str, method: str, signature: str,
                build_body: Callable[[dict], list], options: dict | None = None,
                timeout: float = 180.0) -> Response:
        """Chama um método que devolve um Request e espera o ``Response``.

        ``build_body(options)`` monta o corpo; ``options`` já traz ``handle_token``.
        O timeout é longo de propósito: o usuário pode demorar a responder ao diálogo.
        """
        return self._run(self._request(interface, method, signature, build_body, options or {}),
                         timeout)

    async def _request(self, interface, method, signature, build_body, options):
        from dbus_fast import Variant  # noqa: PLC0415

        token = new_token()
        sender = self._bus.unique_name.lstrip(":").replace(".", "_")
        request_path = f"/org/freedesktop/portal/desktop/request/{sender}/{token}"
        loop = asyncio.get_running_loop()
        done: asyncio.Future = loop.create_future()
        self._pending[request_path] = done
        await self._add_match(f"type='signal',interface='{REQUEST_IFACE}',member='Response',"
                              f"path='{request_path}'")
        opts = {**options, "handle_token": Variant("s", token)}
        try:
            await self._call(interface, method, signature, build_body(opts))
            code, results = await done
        finally:
            self._pending.pop(request_path, None)
        return Response(code, unwrap(results))

    async def _add_match(self, rule: str) -> None:
        from dbus_fast import Message  # noqa: PLC0415

        await self._bus.call(Message(
            destination="org.freedesktop.DBus", path="/org/freedesktop/DBus",
            interface="org.freedesktop.DBus", member="AddMatch", signature="s", body=[rule]))

    # -- sinais -------------------------------------------------------------------------
    def subscribe(self, interface: str, member: str, callback: Callable[[list], None],
                  timeout: float = 5.0) -> None:
        """Chama ``callback(corpo)`` (na thread do D-Bus) a cada sinal ``interface.member``."""
        self._signal_handlers.append((interface, member, callback))
        self._run(self._add_match(
            f"type='signal',sender='{DEST}',interface='{interface}',member='{member}'"), timeout)

    def _on_message(self, msg) -> None:
        if msg.interface == REQUEST_IFACE and msg.member == "Response":
            fut = self._pending.get(msg.path)
            if fut is not None and not fut.done():
                fut.set_result((msg.body[0], msg.body[1]))
            return
        for interface, member, callback in list(self._signal_handlers):
            if msg.interface == interface and msg.member == member:
                try:
                    callback(msg.body)
                except Exception:  # noqa: BLE001 - um callback ruim não derruba o laço
                    log.exception("Erro ao tratar o sinal %s.%s", interface, member)
