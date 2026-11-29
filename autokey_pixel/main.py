"""Entry point."""

from __future__ import annotations

import logging
import sys
from dataclasses import dataclass
from pathlib import Path

from . import __version__
from .core import diagnostics, logging_setup
from .platform import get_backend, x11

log = logging.getLogger("autokey_pixel.main")  # fixo: __name__ vira "__main__" com python -m

USAGE = """AutoKey Pixel
  --diagnostics [CAMINHO]  gera o pacote de diagnóstico (.zip) sem abrir a janela
  --debug                  log detalhado (DEBUG) nesta execução
  --selftest               confere o pacote (Qt, perfis, repetição, plataforma) sem abrir tela
  --selftest-out ARQUIVO   grava o resultado do --selftest também neste arquivo
  --no-update              não consulta nem instala atualizações nesta execução
  --version                mostra a versão
"""


@dataclass
class Options:
    debug: bool = False
    version: bool = False
    no_update: bool = False
    selftest: bool = False
    selftest_out: Path | None = None
    help: bool = False
    diagnostics: Path | None | bool = False  # False = não pedido, None = destino padrão
    rest: list[str] | None = None


def parse_args(args: list[str]) -> Options:
    """Tiny parser: no argparse because the windowed exe has no stdout/stderr to print errors to."""
    opts = Options(rest=[])
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--debug":
            opts.debug = True
        elif a == "--no-update":
            opts.no_update = True
        elif a == "--version":
            opts.version = True
        elif a == "--selftest":
            opts.selftest = True
        elif a == "--selftest-out" and i + 1 < len(args):
            opts.selftest_out = Path(args[i + 1])
            i += 1
        elif a in ("--help", "-h"):
            opts.help = True
        elif a == "--diagnostics":
            nxt = args[i + 1] if i + 1 < len(args) else None
            if nxt and not nxt.startswith("-"):
                opts.diagnostics = Path(nxt)
                i += 1
            else:
                opts.diagnostics = None
        else:
            opts.rest.append(a)
        i += 1
    return opts


def _say(text: str) -> None:
    if sys.stdout is not None:
        print(text)
    else:  # windowed exe: no console, so show a box instead (no-op fora do Windows)
        get_backend().message_box(text)


def _selftest_writer(out: Path | None):
    """Saída do selftest: console quando há, arquivo quando pedido. Nunca uma caixa de diálogo
    (o .exe do CI não tem ninguém para clicar nela)."""
    if out is not None:
        try:
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text("", encoding="utf-8")
        except OSError:
            out = None

    def write(line: str) -> None:
        if sys.stdout is not None:
            print(line)
        if out is not None:
            with out.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")

    return write


def _apply_pending_update() -> bool:
    """Instala uma atualização já baixada (e verificada) antes de abrir a janela.

    ``True`` = o programa novo foi aberto e este processo deve sair. Qualquer falha só é
    registrada: nunca impede o programa de abrir.
    """
    try:
        from .config.settings import SettingsStore  # noqa: PLC0415
        from .core import updater  # noqa: PLC0415

        return updater.apply_pending_on_startup(SettingsStore(), updater.detect_target())
    except Exception:  # noqa: BLE001
        log.exception("Falha ao aplicar a atualização pendente")
        return False


def run_diagnostics(dest: Path | None) -> int:
    try:
        path = diagnostics.create_bundle(dest)
    except OSError as exc:
        log.exception("Falha ao gerar o diagnóstico")
        _say(f"Falha ao gerar o diagnóstico: {exc}")
        return 1
    _say(f"Diagnóstico gerado: {path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    opts = parse_args(argv[1:])
    if opts.version:
        _say(__version__)
        return 0
    if opts.help:
        _say(USAGE)
        return 0

    if opts.selftest:
        from .core import selftest  # noqa: PLC0415

        return selftest.run(_selftest_writer(opts.selftest_out))

    logging_setup.setup_logging(level="DEBUG" if opts.debug else None)
    logging_setup.install_exception_hooks()
    logging_setup.log_startup(log)
    if opts.diagnostics is not False:
        return run_diagnostics(opts.diagnostics)

    if not opts.no_update and _apply_pending_update():
        return 0
    if get_backend().name == "x11":
        problems = x11.check_environment()
        if problems:
            log.error("Ambiente X11 incompleto: %s", problems)
            _say("O AutoKey Pixel não pode abrir:\n- " + "\n- ".join(problems))
            return 1

    try:
        # Must happen before Qt (or any DPI-aware library) is imported/initialised,
        # otherwise cursor coordinates and pixel colors are wrong on scaled displays.
        get_backend().set_dpi_awareness()

        from PySide6.QtWidgets import QApplication  # noqa: PLC0415

        from .ui.main_window import MainWindow  # noqa: PLC0415

        logging_setup.install_qt_message_handler()
        app = QApplication([argv[0], *opts.rest])
        app.setApplicationName("AutoKey Pixel")
        if sys.platform.startswith("linux"):
            # No Wayland o app_id da janela tem de ser o mesmo registrado no portal: sem isso o
            # GNOME recusa o diálogo de permissão ("só o app em foco pode mostrar diálogo").
            from PySide6.QtGui import QGuiApplication  # noqa: PLC0415

            from .platform.wayland import APP_ID  # noqa: PLC0415

            QGuiApplication.setDesktopFileName(APP_ID)
        info = logging_setup.system_info()
        log.info("Qt iniciado: plataforma=%s, telas=%s", info.get("plataforma_qt"), info.get("telas"))
        window = MainWindow()
        window.show()
        if opts.no_update:
            log.info("--no-update: nenhuma consulta de atualização nesta execução.")
        else:
            window.start_update_check()
        code = app.exec()
    except Exception:
        log.critical("Falha fatal ao iniciar ou executar a aplicação", exc_info=True)
        raise
    log.info("AutoKey Pixel encerrado (código %s)", code)
    return code


if __name__ == "__main__":
    sys.exit(main())
