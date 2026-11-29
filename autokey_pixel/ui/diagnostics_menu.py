"""Menu Ajuda: exportar diagnóstico, copiar resumo, abrir pasta de logs e log detalhado."""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import QFileDialog, QMainWindow, QMessageBox

from ..core import diagnostics, logging_setup

log = logging.getLogger(__name__)


def install_help_menu(window: QMainWindow) -> None:
    menu = window.menuBar().addMenu("&Ajuda")
    window.act_check_update = menu.addAction("Verificar atualizações agora")
    menu.addSeparator()
    window.act_export_diag = menu.addAction("Exportar diagnóstico…")
    window.act_copy_summary = menu.addAction("Copiar resumo do sistema")
    window.act_open_logs = menu.addAction("Abrir pasta de logs")
    menu.addSeparator()
    window.act_verbose = menu.addAction("Log detalhado (DEBUG)")
    window.act_verbose.setCheckable(True)
    window.act_verbose.setChecked(logging_setup.read_debug_flag())
    window.act_verbose.setToolTip("Registra cada ciclo da repetição e cada captura. Gera arquivos maiores.")

    def export() -> None:
        suggested = diagnostics.default_export_dir() / diagnostics.default_filename()
        chosen, _ = QFileDialog.getSaveFileName(window, "Exportar diagnóstico", str(suggested), "Pacote (*.zip)")
        if not chosen:
            return
        try:
            path = diagnostics.create_bundle(Path(chosen))
        except OSError as exc:
            log.exception("Falha ao exportar o diagnóstico")
            QMessageBox.warning(window, "Erro ao exportar", str(exc))
            return
        window.statusBar().showMessage(f"Diagnóstico salvo em {path}. Anexe o arquivo na issue.", 10000)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))

    def copy_summary() -> None:
        QGuiApplication.clipboard().setText(diagnostics.summary_text())
        window.statusBar().showMessage("Resumo copiado. Cole na issue.", 4000)

    def open_logs() -> None:
        folder = logging_setup.log_dir()
        folder.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def verbose(on: bool) -> None:
        import logging as _logging  # noqa: PLC0415

        logging_setup.write_debug_flag(on)
        logging_setup.set_level(_logging.DEBUG if on else _logging.INFO)
        log.info("Log detalhado %s", "ligado" if on else "desligado")

    window.act_export_diag.triggered.connect(export)
    window.act_copy_summary.triggered.connect(copy_summary)
    window.act_open_logs.triggered.connect(open_logs)
    window.act_verbose.toggled.connect(verbose)
    window._export_diagnostics = export  # exposto para testes
