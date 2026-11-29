"""Main application window."""

from __future__ import annotations

import logging
import os
import tempfile
import threading

from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QGuiApplication, QIcon, QImage, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..config.profile import DEFAULT_PROFILE, LIMITS, Profile, ProfileStore
from ..config.settings import SettingsStore
from ..core import pixel, timing, updater
from ..core.hotkeys import HotkeyManager
from ..core.pixel import PixelSample, sample_from_image
from ..core.repeater import Repeater, RepeatSettings
from ..platform import get_backend, keys
from .diagnostics_menu import install_help_menu
from .picker import PixelPicker
from .widgets import DurationSpinBox, HotkeyField, KeyCaptureButton, format_duration

log = logging.getLogger(__name__)

HISTORY_SIZE = 10
HOTKEY_FIELDS = ("capture", "toggle", "stop")


def _remove_if_temporary(path: str) -> None:
    """Apaga a captura que o portal criou só para nós (não mexe em arquivos do usuário)."""
    temp_roots = [tempfile.gettempdir(), os.environ.get("XDG_RUNTIME_DIR") or "/run/user"]
    real = os.path.realpath(path)
    if any(real.startswith(os.path.realpath(root) + os.sep) for root in temp_roots if root):
        try:
            os.unlink(real)
        except OSError:
            pass


class Bridge(QObject):
    """Carries events from worker / hook threads to the GUI thread."""

    captured = Signal(object)
    pick_requested = Signal()
    screen_grabbed = Signal(str)
    capture_failed = Signal(str)
    toggle_requested = Signal()
    stop_requested = Signal()
    count_changed = Signal(int)
    repeater_stopped = Signal(int, object)
    hotkey_recorded = Signal(str, object)
    update_checked = Signal(object, bool)  # (CheckResult, pedido pelo usuário)
    update_downloaded = Signal(object, object)  # (UpdateInfo, Path)
    update_failed = Signal(str, bool)


NO_HOTKEY_RECORDING = (
    "Neste sistema (Wayland) quem escolhe os atalhos é o ambiente: o programa só sugere uma "
    "combinação. Troque nas configurações de atalhos do sistema."
)


class MainWindow(QMainWindow):
    def __init__(self, store: ProfileStore | None = None) -> None:
        super().__init__()
        self.setWindowTitle("AutoKey Pixel")
        self.store = store or ProfileStore()
        self.settings = SettingsStore(self.store.root)
        self.bridge = Bridge()
        self.backend = get_backend()
        self.hotkeys = HotkeyManager()
        self.repeater = Repeater(
            send_key=self.backend.send_key,
            prepare=self.backend.prepare_input,
            on_count=self.bridge.count_changed.emit,
            on_stopped=self.bridge.repeater_stopped.emit,
        )
        self.key_id = ""
        self._loaded_send_mode = "scancode"
        self.key_name = ""
        self.profile_name = DEFAULT_PROFILE
        self._hotkeys_ok = True
        # True while the profile on screen came from an unreadable file: the
        # automatic save on close must not overwrite that file with defaults.
        self._load_failed = False
        self.last_load = None
        # perfil como estava ao carregar/salvar: serve para saber se há edições pendentes
        self._baseline: Profile | None = None
        # atualização baixada e verificada, esperando o usuário (ou a repetição terminar)
        self._update_ready: tuple[updater.UpdateInfo, object] | None = None
        self._skip_close_prompt = False
        self._closing = False
        self._update_busy = False

        self._build_ui()
        install_help_menu(self)
        self._connect()
        self._load_profile(self.store.last_used())

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        root = QWidget()
        main = QVBoxLayout(root)
        main.addWidget(self._build_capture_box())
        main.addWidget(self._build_key_box())

        row = QHBoxLayout()
        row.addWidget(self._build_times_box(), 1)
        row.addWidget(self._build_jitter_box(), 1)
        main.addLayout(row)

        main.addWidget(self._build_control_box())
        main.addLayout(self._build_footer())
        # Rolagem: em telas baixas (1366x768, 1280x720) o conteúdo todo não cabe, e sem isso o
        # compositor espreme o layout e os rótulos de "Captura de pixel" saem cortados.
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(root)
        self.setCentralWidget(scroll)
        self._root = root
        self._set_running(False)
        self._apply_capabilities()
        self.statusBar().showMessage("Pronto.")
        self._fit_to_screen()

    def _fit_to_screen(self) -> None:
        """Abre com o tamanho do conteúdo, mas nunca maior que a área útil da tela."""
        hint = self._root.sizeHint()
        screen = self.screen() or QGuiApplication.primaryScreen()
        avail = screen.availableGeometry() if screen else None
        chrome = 90  # barra de título, menu e barra de status
        height = hint.height() + chrome
        if avail is not None:
            height = min(height, max(avail.height() - 40, 300))
        self.resize(max(640, hint.width() + 20), height)

    def _apply_capabilities(self) -> None:
        """Disable what the current platform backend cannot do, saying why."""
        caps = self.backend.capabilities
        why = caps.reason or "Não disponível neste sistema."
        if caps.screen_picker:
            self.pick_btn.setVisible(True)
        elif not (caps.cursor_pos and caps.pixel):
            self.capture_box.setEnabled(False)
            self.capture_box.setToolTip(why)
        if not caps.scancode_mode:
            self.mode_scan.setEnabled(False)
            self.mode_vk.setEnabled(False)
            tip = "Não se aplica neste sistema."
            self.mode_scan.setToolTip(tip)
            self.mode_vk.setToolTip(tip)
        if not caps.hotkey_recording:
            for field in self._hotkey_fields().values():
                field.record_btn.setEnabled(False)
                field.record_btn.setToolTip(NO_HOTKEY_RECORDING)
        if not caps.always_on_top:
            self.on_top_check.setEnabled(False)
            self.on_top_check.setToolTip("Não disponível neste sistema.")
        if not caps.send_key:
            self.start_btn.setEnabled(False)
            self.start_btn.setToolTip(why)
        if why and not (caps.send_key and caps.hotkeys):
            self.statusBar().showMessage(why)

    def _build_capture_box(self) -> QGroupBox:
        box = QGroupBox("Captura de pixel")
        self.capture_box = box
        lay = QVBoxLayout(box)

        form = QFormLayout()
        self.capture_field = HotkeyField()
        form.addRow("Hotkey de captura:", self.capture_field)
        lay.addLayout(form)

        # onde o programa não vê o cursor (Wayland): o ponto é escolhido numa captura da tela
        self.pick_btn = QPushButton("Escolher pixel na tela…")
        self.pick_btn.setToolTip("Tira uma foto da tela; você clica no pixel desejado.")
        self.pick_btn.setVisible(False)
        lay.addWidget(self.pick_btn)

        info = QHBoxLayout()
        self.swatch = QFrame()
        self.swatch.setFixedSize(64, 64)
        self.swatch.setFrameShape(QFrame.Box)
        self._set_swatch(None)
        info.addWidget(self.swatch)

        grid = QGridLayout()
        self.lbl_x = QLabel("—")
        self.lbl_y = QLabel("—")
        self.lbl_rgb = QLabel("—")
        self.lbl_hex = QLabel("—")
        self.lbl_time = QLabel("Nenhuma captura ainda")
        for lbl in (self.lbl_x, self.lbl_y, self.lbl_rgb, self.lbl_hex):
            lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
            f = lbl.font()
            f.setBold(True)
            lbl.setFont(f)
        self.copy_btn = QPushButton("Copiar HEX")
        self.copy_btn.setEnabled(False)
        grid.addWidget(QLabel("X:"), 0, 0)
        grid.addWidget(self.lbl_x, 0, 1)
        grid.addWidget(QLabel("Y:"), 0, 2)
        grid.addWidget(self.lbl_y, 0, 3)
        grid.addWidget(QLabel("RGB:"), 1, 0)
        grid.addWidget(self.lbl_rgb, 1, 1)
        grid.addWidget(QLabel("HEX:"), 1, 2)
        grid.addWidget(self.lbl_hex, 1, 3)
        grid.addWidget(self.copy_btn, 1, 4)
        grid.addWidget(self.lbl_time, 2, 0, 1, 5)
        grid.setColumnStretch(5, 1)
        info.addLayout(grid, 1)
        lay.addLayout(info)

        lay.addWidget(QLabel("Histórico (duplo clique copia o HEX):"))
        self.history = QListWidget()
        self.history.setMaximumHeight(90)
        lay.addWidget(self.history)
        return box

    def _build_key_box(self) -> QGroupBox:
        box = QGroupBox("Tecla a repetir")
        lay = QHBoxLayout(box)
        lay.addWidget(QLabel("Tecla:"))
        self.key_label = QLabel("—")
        f = self.key_label.font()
        f.setBold(True)
        f.setPointSize(f.pointSize() + 2)
        self.key_label.setFont(f)
        self.key_label.setMinimumWidth(80)
        self.key_label.setAlignment(Qt.AlignCenter)
        self.key_label.setFrameShape(QFrame.StyledPanel)
        lay.addWidget(self.key_label)
        self.key_btn = KeyCaptureButton()
        lay.addWidget(self.key_btn)
        lay.addStretch(1)

        lay.addWidget(QLabel("Modo de envio:"))
        self.mode_scan = QRadioButton("Scan code")
        self.mode_scan.setToolTip("Recomendado: funciona na maioria dos jogos (DirectInput).")
        self.mode_vk = QRadioButton("Virtual key")
        self.mode_vk.setToolTip("Para apps comuns que não reagem a scan code.")
        self.mode_group = QButtonGroup(self)
        self.mode_group.addButton(self.mode_scan)
        self.mode_group.addButton(self.mode_vk)
        lay.addWidget(self.mode_scan)
        lay.addWidget(self.mode_vk)
        return box

    def _build_times_box(self) -> QGroupBox:
        box = QGroupBox("Tempos")
        form = QFormLayout(box)
        self.interval_spin = DurationSpinBox(*LIMITS["interval_ms"])
        self.hold_spin = DurationSpinBox(*LIMITS["hold_ms"])
        self.interval_spin.setToolTip(
            "Pausa entre soltar a tecla e apertá-la de novo.\n"
            "Aceita ms, s e min (ex.: 250, 1,5 s, 2 min).\n"
            f"De {format_duration(LIMITS['interval_ms'][0])} a {format_duration(LIMITS['interval_ms'][1])}."
        )
        self.hold_spin.setToolTip(
            "Quanto tempo a tecla fica pressionada em cada envio.\n"
            f"De {format_duration(LIMITS['hold_ms'][0])} a {format_duration(LIMITS['hold_ms'][1])}. "
            f"Abaixo de {timing.WARN_HOLD_MS} ms alguns jogos podem não perceber."
        )
        form.addRow("Pausa entre pressionadas:", self.interval_spin)
        form.addRow("Tempo pressionada:", self.hold_spin)
        self.hold_warn = QLabel(
            f"⚠ Abaixo de {timing.WARN_HOLD_MS} ms alguns jogos (que leem o teclado a cada quadro) "
            "podem não perceber a tecla."
        )
        self.hold_warn.setWordWrap(True)
        self.hold_warn.setStyleSheet("color: #b9770e;")
        self.hold_warn.setVisible(False)
        form.addRow(self.hold_warn)
        self.cycle_label = QLabel()
        self.cycle_label.setToolTip("Ciclo completo = tempo pressionada + pausa entre pressionadas.")
        form.addRow("Ciclo efetivo:", self.cycle_label)
        return box

    def _build_jitter_box(self) -> QGroupBox:
        box = QGroupBox("Jitter (variação aleatória ±)")
        form = QFormLayout(box)
        self.interval_jit_spin = DurationSpinBox(0, 0)
        self.hold_jit_spin = DurationSpinBox(0, 0)
        pct = int(timing.MAX_JITTER_RATIO * 100)
        self.interval_jit_spin.setToolTip(f"Máximo: {pct}% da pausa entre pressionadas.")
        self.hold_jit_spin.setToolTip(f"Máximo: {pct}% do tempo pressionada.")
        self.dist_combo = QComboBox()
        for key, label in timing.DISTRIBUTIONS.items():
            self.dist_combo.addItem(label, key)
        self.dist_combo.setToolTip(
            "Uniforme: qualquer valor na faixa.\n"
            "Gaussiana: valores concentrados perto do base (mais 'humano'), "
            "sempre dentro da faixa."
        )
        self.defaults_btn = QPushButton("Restaurar padrões")
        form.addRow("Pausa ±", self.interval_jit_spin)
        form.addRow("Pressionada ±", self.hold_jit_spin)
        form.addRow("Distribuição:", self.dist_combo)
        form.addRow(self.defaults_btn)
        return box

    def _build_control_box(self) -> QGroupBox:
        box = QGroupBox("Controle")
        lay = QVBoxLayout(box)
        form = QFormLayout()
        self.toggle_field = HotkeyField()
        self.stop_field = HotkeyField()
        form.addRow("Hotkey iniciar/parar:", self.toggle_field)
        form.addRow("Parada de emergência:", self.stop_field)
        lay.addLayout(form)

        limit_row = QHBoxLayout()
        limit_row.addWidget(QLabel("Limite:"))
        self.limit_inf = QRadioButton("Infinito")
        self.limit_n = QRadioButton("Parar após")
        self.limit_spin = QSpinBox()
        self.limit_spin.setRange(1, LIMITS["repeat_limit"][1])
        self.limit_spin.setSuffix(" repetições")
        limit_row.addWidget(self.limit_inf)
        limit_row.addWidget(self.limit_n)
        limit_row.addWidget(self.limit_spin)
        limit_row.addStretch(1)
        lay.addLayout(limit_row)

        run_row = QHBoxLayout()
        self.start_btn = QPushButton("▶  INICIAR")
        self.start_btn.setMinimumHeight(40)
        f = self.start_btn.font()
        f.setBold(True)
        self.start_btn.setFont(f)
        run_row.addWidget(self.start_btn, 1)
        self.status_label = QLabel()
        self.count_label = QLabel("Enviadas: 0")
        run_row.addSpacing(16)
        run_row.addWidget(self.status_label)
        run_row.addSpacing(16)
        run_row.addWidget(self.count_label)
        lay.addLayout(run_row)
        return box

    def _build_footer(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.addWidget(QLabel("Perfil:"))
        self.profile_combo = QComboBox()
        self.profile_combo.setMinimumWidth(140)
        row.addWidget(self.profile_combo)
        self.save_btn = QPushButton("Salvar")
        self.save_as_btn = QPushButton("Salvar como…")
        self.delete_btn = QPushButton("Excluir")
        row.addWidget(self.save_btn)
        row.addWidget(self.save_as_btn)
        row.addWidget(self.delete_btn)
        row.addStretch(1)
        self.auto_update_check = QCheckBox("Atualizar automaticamente")
        self.auto_update_check.setToolTip(
            "Uma vez por dia o programa consulta as Releases no GitHub e baixa a versão nova, "
            "conferindo o SHA256. Isso mostra o seu IP ao GitHub. Desmarcado, nenhuma consulta é feita."
        )
        self.auto_update_check.setChecked(self.settings.get_bool("auto_update"))
        row.addWidget(self.auto_update_check)
        self.on_top_check = QCheckBox("Sempre no topo")
        row.addWidget(self.on_top_check)
        self.admin_btn = QPushButton("Reiniciar como admin")
        self.admin_btn.setToolTip(
            "Necessário apenas se a janela alvo (ex.: o jogo) roda como administrador."
        )
        self.admin_btn.setVisible(
            self.backend.capabilities.elevation and not self.backend.is_elevated()
        )
        row.addWidget(self.admin_btn)
        row.addWidget(QLabel(f"v{__version__}"))
        return row

    # ------------------------------------------------------------- wiring
    def _connect(self) -> None:
        b = self.bridge
        b.captured.connect(self._show_sample)
        b.pick_requested.connect(self._begin_pick)
        b.screen_grabbed.connect(self._show_picker)
        self.pick_btn.clicked.connect(self._begin_pick)
        b.capture_failed.connect(lambda msg: self.statusBar().showMessage(f"Falha na captura: {msg}", 5000))
        b.toggle_requested.connect(self._toggle)
        b.stop_requested.connect(self._stop)
        b.count_changed.connect(lambda n: self.count_label.setText(f"Enviadas: {n}"))
        b.repeater_stopped.connect(self._on_repeater_stopped)
        b.hotkey_recorded.connect(self._on_hotkey_recorded)
        b.update_checked.connect(self._on_update_checked)
        b.update_downloaded.connect(self._on_update_downloaded)
        b.update_failed.connect(self._on_update_failed)
        self.auto_update_check.toggled.connect(self._set_auto_update)
        self.act_check_update.triggered.connect(lambda: self.start_update_check(manual=True))

        for name, field in self._hotkey_fields().items():
            field.record_requested.connect(lambda n=name: self._record_hotkey(n))
            field.cleared.connect(self._apply_hotkeys)

        self.copy_btn.clicked.connect(lambda: self._copy(self.lbl_hex.text()))
        self.history.itemDoubleClicked.connect(lambda it: self._copy(it.data(Qt.UserRole)))
        self.key_btn.key_captured.connect(self._set_key)

        self.interval_spin.valueChanged.connect(self._update_jitter_limits)
        self.hold_spin.valueChanged.connect(self._update_jitter_limits)
        self.interval_jit_spin.valueChanged.connect(self._update_cycle)
        self.hold_jit_spin.valueChanged.connect(self._update_cycle)
        self.defaults_btn.clicked.connect(self._restore_timing_defaults)

        self.limit_inf.toggled.connect(lambda on: self.limit_spin.setEnabled(not on))
        self.start_btn.clicked.connect(self._toggle)

        self.profile_combo.activated.connect(self._on_profile_chosen)
        self.save_btn.clicked.connect(self._save)
        self.save_as_btn.clicked.connect(self._save_as)
        self.delete_btn.clicked.connect(self._delete)
        self.on_top_check.toggled.connect(self._set_on_top)
        self.admin_btn.clicked.connect(self._relaunch_admin)

    def _hotkey_fields(self) -> dict[str, HotkeyField]:
        return {"capture": self.capture_field, "toggle": self.toggle_field, "stop": self.stop_field}

    # ------------------------------------------------------------ profile
    def _profile_from_ui(self) -> Profile:
        return Profile(
            capture_hotkey=self.capture_field.combo(),
            toggle_hotkey=self.toggle_field.combo(),
            stop_hotkey=self.stop_field.combo(),
            key_id=self.key_id,
            key_name=self.key_name,
            # sem scan code neste sistema, o perfil guarda o modo que veio dele (não o sobrescreve)
            send_mode=(
                ("scancode" if self.mode_scan.isChecked() else "vk")
                if self.backend.capabilities.scancode_mode
                else self._loaded_send_mode
            ),
            interval_ms=self.interval_spin.value(),
            hold_ms=self.hold_spin.value(),
            interval_jitter_ms=self.interval_jit_spin.value(),
            hold_jitter_ms=self.hold_jit_spin.value(),
            distribution=self.dist_combo.currentData(),
            repeat_limit=0 if self.limit_inf.isChecked() else self.limit_spin.value(),
            always_on_top=self.on_top_check.isChecked(),
        ).normalized()

    def _apply_profile(self, p: Profile) -> None:
        self.capture_field.set_combo(p.capture_hotkey)
        self.toggle_field.set_combo(p.toggle_hotkey)
        self.stop_field.set_combo(p.stop_hotkey)
        self._set_key(p.key_id, p.key_name or keys.display_name(p.key_id))
        self._loaded_send_mode = p.send_mode
        (self.mode_scan if p.send_mode == "scancode" else self.mode_vk).setChecked(True)
        self.interval_spin.setValue(p.interval_ms)
        self.hold_spin.setValue(p.hold_ms)
        self._update_jitter_limits()
        self.interval_jit_spin.setValue(p.interval_jitter_ms)
        self.hold_jit_spin.setValue(p.hold_jitter_ms)
        self.dist_combo.setCurrentIndex(max(0, self.dist_combo.findData(p.distribution)))
        if p.repeat_limit:
            self.limit_n.setChecked(True)
            self.limit_spin.setValue(p.repeat_limit)
        else:
            self.limit_inf.setChecked(True)
            self.limit_spin.setValue(100)
        self.limit_spin.setEnabled(bool(p.repeat_limit))
        self.on_top_check.setChecked(p.always_on_top)
        self._update_cycle()
        self._apply_hotkeys()

    # ------------------------------------------------- alterações não salvas
    def _is_dirty(self) -> bool:
        return self._baseline is not None and self._profile_from_ui() != self._baseline

    def _mark_clean(self) -> None:
        self._baseline = self._profile_from_ui()

    def _ask_unsaved(self, action: str) -> str:
        """Dialog: "save", "discard" or "cancel" (também ao fechar o diálogo)."""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle("Alterações não salvas")
        box.setText(f"O perfil “{self.profile_name}” tem alterações não salvas.")
        box.setInformativeText(f"O que fazer antes de {action}?")
        save = box.addButton("Salvar", QMessageBox.AcceptRole)
        discard = box.addButton("Descartar", QMessageBox.DestructiveRole)
        cancel = box.addButton("Cancelar", QMessageBox.RejectRole)
        box.setDefaultButton(save)
        box.setEscapeButton(cancel)
        box.exec()
        clicked = box.clickedButton()
        return "save" if clicked is save else "discard" if clicked is discard else "cancel"

    def _confirm_discard(self, action: str) -> bool:
        """Decide what happens to pending edits; ``True`` means go ahead with ``action``.

        Salvar grava e segue; Descartar segue sem gravar; Cancelar mantém tudo como está.
        Sem edições pendentes não pergunta nada.
        """
        if not self._is_dirty():
            return True
        choice = self._ask_unsaved(action)
        log.info("Alterações não salvas do perfil %s antes de %s: %s", self.profile_name, action, choice)
        if choice == "save":
            self._save()
            return not self._is_dirty()  # o salvamento pode falhar: então não segue
        return choice == "discard"

    def _on_profile_chosen(self, index: int) -> None:
        name = self.profile_combo.itemText(index)
        if name == self.profile_name:
            return
        if not self._confirm_discard("trocar de perfil"):
            self.profile_combo.setCurrentText(self.profile_name)
            return
        self._load_profile(name)

    def _refresh_profile_combo(self) -> None:
        self.profile_combo.clear()
        self.profile_combo.addItems(self.store.names())
        self.profile_combo.setCurrentText(self.profile_name)

    def _load_profile(self, name: str) -> None:
        if self.repeater.running:
            self._stop()
        self.profile_name = name
        try:
            result = self.store.load_result(name)
            self.last_load = result
            self._load_failed = result.unreadable
            self._apply_profile(result.profile)
        except Exception as exc:  # noqa: BLE001 - never fail silently in a Qt slot
            log.exception("Falha ao aplicar o perfil %s", name)
            self._load_failed = True
            self.statusBar().showMessage(f"Falha ao carregar o perfil “{name}”: {exc}")
            self._refresh_profile_combo()
            self._mark_clean()
            return
        self._refresh_profile_combo()
        self._mark_clean()
        self._remember_profile()
        if result.problem:
            self._notify_profile_problem(result.message(), result.unreadable)

    def _notify_profile_problem(self, message: str, serious: bool) -> None:
        """Make a load problem visible instead of silently showing defaults."""
        self.statusBar().showMessage(message)
        if serious:
            QMessageBox.warning(self, "Perfil não carregado", message)

    def _save(self) -> None:
        try:
            self.profile_name = self.store.save(self.profile_name, self._profile_from_ui())
        except OSError as exc:
            log.exception("Falha ao salvar o perfil %s", self.profile_name)
            self.statusBar().showMessage(f"Não foi possível salvar o perfil: {exc}")
            QMessageBox.warning(self, "Erro ao salvar", str(exc))
            return
        self._load_failed = False
        self._mark_clean()
        self._remember_profile()
        self.statusBar().showMessage(f"Perfil “{self.profile_name}” salvo.", 3000)

    def _save_as(self) -> None:
        name, ok = QInputDialog.getText(self, "Salvar perfil como", "Nome do perfil:")
        if ok and name.strip():
            self.profile_name = name.strip()
            self._save()
            self._refresh_profile_combo()

    def _delete(self) -> None:
        if self.profile_name == DEFAULT_PROFILE:
            self.store.delete(DEFAULT_PROFILE)
            self._load_profile(DEFAULT_PROFILE)
            self.statusBar().showMessage("Perfil padrão restaurado.", 3000)
            return
        if QMessageBox.question(self, "Excluir perfil", f"Excluir o perfil “{self.profile_name}”?") \
                == QMessageBox.Yes:
            self.store.delete(self.profile_name)
            self._load_profile(DEFAULT_PROFILE)

    def _remember_profile(self) -> None:
        try:
            self.store.set_last_used(self.profile_name)
        except OSError:
            pass

    # ------------------------------------------------------------ hotkeys
    def _apply_hotkeys(self) -> None:
        combos = {n: f.combo() for n, f in self._hotkey_fields().items()}
        set_combos = [c for c in combos.values() if c]
        if len(set_combos) != len(set(set_combos)):
            self.statusBar().showMessage("Atenção: há hotkeys repetidas.", 5000)
        callbacks = {
            "capture": self._capture_from_hook,
            "toggle": self.bridge.toggle_requested.emit,
            "stop": self.bridge.stop_requested.emit,
        }
        # cada hotkey é vinculada à parte: uma recusada não impede as seguintes
        failed: dict[str, str] = {}
        for name, combo in combos.items():
            try:
                self.hotkeys.set(name, combo, callbacks[name])
            except Exception as exc:  # noqa: BLE001 - e.g. unsupported platform
                log.exception("Falha ao vincular a hotkey %s = %s", name, combo)
                failed[name] = str(exc) or type(exc).__name__
        self._hotkeys_ok = not failed
        if failed:
            labels = {"capture": "captura", "toggle": "iniciar/parar", "stop": "parada"}
            detail = "; ".join(f"{labels[n]} ({combos[n]}): {m}" for n, m in failed.items())
            self.statusBar().showMessage(f"Hotkeys indisponíveis: {detail}")
        else:
            log.info("Hotkeys vinculadas: %s", combos)

    def _record_hotkey(self, name: str) -> None:
        if not self._hotkeys_ok:
            self.statusBar().showMessage("Hotkeys globais indisponíveis neste sistema.", 5000)
            return
        for f in self._hotkey_fields().values():
            f.record_btn.setEnabled(False)
        self._hotkey_fields()[name].set_recording(True)
        self.hotkeys.record(lambda combo: self.bridge.hotkey_recorded.emit(name, combo))

    def _on_hotkey_recorded(self, name: str, combo: str | None) -> None:
        field = self._hotkey_fields()[name]
        field.set_recording(False)
        for f in self._hotkey_fields().values():
            f.record_btn.setEnabled(True)
        if combo:
            field.set_combo(combo)
        else:
            self._apply_profile_field_back(name)
        self._apply_hotkeys()

    def _apply_profile_field_back(self, name: str) -> None:
        stored = self.store.load(self.profile_name)
        self._hotkey_fields()[name].set_combo(getattr(stored, f"{name}_hotkey"))

    def _capture_from_hook(self) -> None:
        # runs on the keyboard hook thread; capture is fast, UI update is marshalled
        if self.backend.capabilities.screen_picker:
            self.bridge.pick_requested.emit()  # a captura de tela é feita fora desta thread
            return
        try:
            self.bridge.captured.emit(pixel.capture())
        except Exception as exc:  # noqa: BLE001
            log.exception("Falha na captura de pixel")
            self.bridge.capture_failed.emit(str(exc))

    # ------------------------------------------------------------ pick on a frozen screen
    def _begin_pick(self) -> None:
        if getattr(self, "_picking", False):
            return
        self._picking = True
        self.statusBar().showMessage("Capturando a tela…")

        def work() -> None:
            try:
                self.bridge.screen_grabbed.emit(self.backend.grab_screen())
            except Exception as exc:  # noqa: BLE001 - mostrado ao usuário
                log.exception("Falha ao capturar a tela")
                self._picking = False
                self.bridge.capture_failed.emit(str(exc))

        threading.Thread(target=work, name="screen-grab", daemon=True).start()

    def _show_picker(self, path: str) -> None:
        image = QImage(path)
        _remove_if_temporary(path)
        if image.isNull():
            self._picking = False
            self.bridge.capture_failed.emit("a captura de tela veio vazia")
            return
        picker = PixelPicker(image)
        self._picker = picker  # mantém viva enquanto aberta
        picker.picked.connect(lambda x, y: self._on_picked(image, x, y))
        picker.destroyed.connect(lambda *_: setattr(self, "_picking", False))
        picker.setAttribute(Qt.WA_DeleteOnClose)
        self.statusBar().showMessage("Escolha o pixel na tela.")
        picker.showFullScreen()
        picker.setFocus()

    def _on_picked(self, image: QImage, x: int, y: int) -> None:
        try:
            self._show_sample(sample_from_image(image, x, y))
        except OSError as exc:
            self.bridge.capture_failed.emit(str(exc))

    # ------------------------------------------------------------ capture
    def _set_swatch(self, color: QColor | None) -> None:
        css = color.name() if color else "transparent"
        self.swatch.setStyleSheet(f"background-color: {css};")

    def _show_sample(self, s: PixelSample) -> None:
        log.debug("Captura: x=%s y=%s cor=%s", s.x, s.y, s.hex)
        self._set_swatch(QColor(s.r, s.g, s.b))
        self.lbl_x.setText(str(s.x))
        self.lbl_y.setText(str(s.y))
        self.lbl_rgb.setText(s.rgb)
        self.lbl_hex.setText(s.hex)
        self.lbl_time.setText(f"Capturado às {s.at:%H:%M:%S}")
        self.copy_btn.setEnabled(True)

        icon = QPixmap(14, 14)
        icon.fill(QColor(s.r, s.g, s.b))
        item = QListWidgetItem(QIcon(icon), s.summary())
        item.setData(Qt.UserRole, s.hex)
        self.history.insertItem(0, item)
        while self.history.count() > HISTORY_SIZE:
            self.history.takeItem(self.history.count() - 1)

    def _copy(self, text: str) -> None:
        if text and text != "—":
            QGuiApplication.clipboard().setText(text)
            self.statusBar().showMessage(f"{text} copiado.", 2000)

    # ------------------------------------------------------------- timing
    def _update_jitter_limits(self) -> None:
        self.interval_jit_spin.setMaximum(timing.max_jitter(self.interval_spin.value()))
        self.hold_jit_spin.setMaximum(timing.max_jitter(self.hold_spin.value()))
        self._update_cycle()

    def _update_cycle(self) -> None:
        lo, hi = timing.effective_range(
            self.interval_spin.value(),
            self.interval_jit_spin.value(),
            self.hold_spin.value(),
            self.hold_jit_spin.value(),
        )
        rate = 1000.0 / ((lo + hi) / 2)
        rate_text = f"~{rate:.1f}/s" if rate >= 1 else f"~{rate * 60:.1f}/min"
        if hi < 10_000:
            span = f"{lo:.0f}–{hi:.0f} ms"
        else:
            span = f"{format_duration(round(lo))}–{format_duration(round(hi))}"
        self.cycle_label.setText(f"{span}  ({rate_text})")
        self.hold_warn.setVisible(self.hold_spin.value() < timing.WARN_HOLD_MS)

    def _restore_timing_defaults(self) -> None:
        d = Profile()
        self.interval_spin.setValue(d.interval_ms)
        self.hold_spin.setValue(d.hold_ms)
        self._update_jitter_limits()
        self.interval_jit_spin.setValue(d.interval_jitter_ms)
        self.hold_jit_spin.setValue(d.hold_jitter_ms)
        self.dist_combo.setCurrentIndex(self.dist_combo.findData(d.distribution))

    # ------------------------------------------------------------ repeat
    def _set_key(self, key_id: str, name: str) -> None:
        self.key_id, self.key_name = key_id, name
        self.key_label.setText(name or "—")
        self.key_label.setToolTip(f"Tecla: {key_id}" if key_id else "")

    def _conflicts_with_hotkey(self) -> str | None:
        # compara pelo key_id portátil, não pelo nome mostrado (que muda com o idioma
        # do teclado/sistema); os nomes de hotkey usam espaço onde o key_id usa "_"
        key = keys.normalize_key_id(self.key_id)
        for label, field in (("iniciar/parar", self.toggle_field), ("emergência", self.stop_field)):
            if key and key == keys.normalize_key_id(field.combo()):
                return label
        return None

    def _toggle(self) -> None:
        log.info("Iniciar/parar acionado (hotkey ou botão); repetindo=%s", self.repeater.running)
        if self.repeater.running:
            self._stop()
        else:
            self._start()

    def _start(self) -> None:
        if not self.key_id:
            QMessageBox.warning(self, "Tecla não definida", "Grave a tecla a ser repetida primeiro.")
            return
        conflict = self._conflicts_with_hotkey()
        if conflict:
            QMessageBox.warning(
                self, "Conflito de tecla",
                f"A tecla repetida é igual à hotkey de {conflict}. Escolha outra.",
            )
            return
        p = self._profile_from_ui()
        settings = RepeatSettings(
            key_id=p.key_id,
            use_scancode=self.backend.capabilities.scancode_mode and p.send_mode == "scancode",
            interval_ms=p.interval_ms,
            hold_ms=p.hold_ms,
            interval_jitter_ms=p.interval_jitter_ms,
            hold_jitter_ms=p.hold_jitter_ms,
            distribution=p.distribution,
            limit=p.repeat_limit,
        )
        log.info("Iniciando repetição: perfil=%s %s", self.profile_name, settings)
        if self.repeater.start(settings):
            self.count_label.setText("Enviadas: 0")
            self._set_running(True)

    def _stop(self) -> None:
        log.info("Parada solicitada (repetindo=%s)", self.repeater.running)
        self.repeater.stop()

    def _on_repeater_stopped(self, count: int, error: object) -> None:
        log.info("Repetição parada: %s envio(s), erro=%s", count, error)
        self._set_running(False)
        if self._update_ready is not None:
            self._offer_restart()
        if error:
            self.statusBar().showMessage(f"Repetição interrompida: {error}")
            QMessageBox.warning(self, "Erro ao enviar tecla", str(error))
        else:
            self.statusBar().showMessage(f"Parado após {count} envio(s).", 4000)

    def _set_running(self, running: bool) -> None:
        if running:
            self.start_btn.setText("■  PARAR")
            self.status_label.setText('<span style="color:#2e9d4e">●</span> Executando')
        else:
            self.start_btn.setText("▶  INICIAR")
            self.status_label.setText('<span style="color:#c0392b">●</span> Parado')
        for w in (self.key_btn, self.profile_combo, self.save_as_btn, self.delete_btn):
            w.setEnabled(not running)

    # -------------------------------------------------------------- misc
    def _set_on_top(self, on: bool) -> None:
        self.setWindowFlag(Qt.WindowStaysOnTopHint, on)
        self.show()

    def _relaunch_admin(self) -> None:
        self._save()
        if self.backend.relaunch_elevated():
            self.close()
        else:
            self.statusBar().showMessage("Elevação cancelada.", 3000)

    # ------------------------------------------------------------- atualização
    def _set_auto_update(self, on: bool) -> None:
        try:
            self.settings.update(auto_update=on)
        except OSError:
            log.exception("Não foi possível gravar a opção de atualização automática")
        log.info("Atualização automática %s", "ligada" if on else "desligada")
        self.statusBar().showMessage(
            "Atualização automática ligada." if on else "Atualização automática desligada: nenhuma consulta será feita.",
            4000,
        )

    def start_update_check(self, manual: bool = False) -> None:
        """Consulta o GitHub em outra thread. Automática: respeita a opção e o intervalo de 24 h."""
        if self._update_busy:
            if manual:
                self.statusBar().showMessage("Já estou verificando atualizações…", 3000)
            return
        if not manual and not self.settings.get_bool("auto_update"):
            log.info("Atualização automática desligada: nenhuma consulta feita.")
            return
        self._update_busy = True
        if manual:
            self.statusBar().showMessage("Verificando atualizações…")

        def work() -> None:
            try:
                res = updater.check(self.settings, force=manual)
            except Exception as exc:  # noqa: BLE001 - nunca perder o erro numa thread
                log.exception("Falha inesperada ao checar atualização")
                res = updater.CheckResult(updater.ERROR, message=str(exc))
            self.bridge.update_checked.emit(res, manual)

        threading.Thread(target=work, name="update-check", daemon=True).start()

    def _on_update_checked(self, res: "updater.CheckResult", manual: bool) -> None:
        self._update_busy = False
        if res.status == updater.AVAILABLE and res.info is not None:
            self._on_update_available(res.info, manual)
            return
        if not manual:
            return  # automática: só o log registra "sem novidade", "sem rede" etc.
        messages = {
            updater.UP_TO_DATE: f"Você já está na versão mais recente (v{__version__}).",
            updater.DISABLED: "Atualização automática desligada.",
            updater.TOO_SOON: "Verificado há pouco.",
        }
        text = messages.get(res.status) or res.message or "Não foi possível verificar atualizações."
        self.statusBar().showMessage(text, 6000)
        if res.status not in messages:
            QMessageBox.information(self, "Atualizações", text)
        elif res.status == updater.UP_TO_DATE:
            QMessageBox.information(self, "Atualizações", text)

    def _on_update_available(self, info: "updater.UpdateInfo", manual: bool) -> None:
        target = updater.detect_target()
        if self._update_ready is not None and self._update_ready[0].version == info.version:
            self._offer_restart()
            return
        if target.mode != "replace" or target.path is None:
            self.statusBar().showMessage(f"Nova versão disponível: v{info.version}.", 10000)
            if manual:
                self._offer_open_page(info, target.reason)
            return
        self.statusBar().showMessage(f"Baixando a atualização v{info.version}…")
        self._update_busy = True

        def work() -> None:
            try:
                dest = updater.staged_path(target.path)
                path = updater.download(info, dest, should_cancel=lambda: self._closing)
                updater.remember_pending(self.settings, info, path, updater.sha256_of(path))
            except updater.UpdateError as exc:
                log.error("Falha ao baixar a atualização: %s", exc)
                self.bridge.update_failed.emit(str(exc), manual)
                return
            except Exception as exc:  # noqa: BLE001
                log.exception("Falha inesperada ao baixar a atualização")
                self.bridge.update_failed.emit(str(exc), manual)
                return
            self.bridge.update_downloaded.emit(info, path)

        threading.Thread(target=work, name="update-download", daemon=True).start()

    def _on_update_failed(self, message: str, manual: bool) -> None:
        self._update_busy = False
        self.statusBar().showMessage(f"Atualização não concluída: {message}", 10000)
        if manual:
            QMessageBox.warning(self, "Atualização", message)

    def _on_update_downloaded(self, info: "updater.UpdateInfo", path: object) -> None:
        self._update_busy = False
        self._update_ready = (info, path)
        self.statusBar().showMessage(f"Atualização v{info.version} pronta.", 10000)
        self._offer_restart()

    def _ask_restart(self, version: str) -> bool:
        """Pergunta se reinicia agora; ``False`` = instalar no próximo início."""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle("Atualização pronta")
        box.setText(f"A versão {version} foi baixada e verificada (SHA256).")
        box.setInformativeText("Reiniciar agora para instalar? Senão, ela será instalada na próxima vez que abrir.")
        now = box.addButton("Reiniciar agora", QMessageBox.AcceptRole)
        box.addButton("Mais tarde", QMessageBox.RejectRole)
        box.exec()
        return box.clickedButton() is now

    def _offer_restart(self) -> None:
        if self._update_ready is None:
            return
        if self.repeater.running:  # nunca reinicia com a repetição ativa
            self.statusBar().showMessage("Atualização pronta; pergunto quando a repetição parar.", 6000)
            return
        info, _path = self._update_ready
        if self._ask_restart(info.version):
            self._install_update_now()
        else:
            log.info("Atualização v%s fica para o próximo início.", info.version)
            self._update_ready = None

    def _install_update_now(self) -> None:
        if self._update_ready is None:
            return
        info, path = self._update_ready
        target = updater.detect_target()
        if target.path is None or target.mode != "replace":
            self._offer_open_page(info, target.reason)
            return
        if not self._confirm_discard("atualizar"):
            return  # o arquivo baixado fica guardado para o próximo início
        try:
            updater.install(path, target.path)
        except updater.UpdateError as exc:
            log.error("Falha ao instalar: %s", exc)
            QMessageBox.warning(self, "Atualização", f"{exc}\nA versão atual continua instalada.")
            return
        self.settings.update(pending_update=None)
        self._update_ready = None
        updater.relaunch(target.path)
        self._skip_close_prompt = True
        self.close()

    def _offer_open_page(self, info: "updater.UpdateInfo", reason: str) -> None:
        text = f"Há uma nova versão: v{info.version}."
        if reason:
            text += f"\n{reason}"
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Information)
        box.setWindowTitle("Nova versão")
        box.setText(text)
        open_btn = box.addButton("Abrir a página", QMessageBox.AcceptRole)
        box.addButton("Fechar", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is open_btn:
            QDesktopServices.openUrl(QUrl(info.page_url))

    def closeEvent(self, e) -> None:  # noqa: N802
        self.repeater.stop(wait=True)
        # nada é gravado sem o usuário saber: com edições pendentes, pergunta
        if not self._skip_close_prompt and not self._confirm_discard("fechar"):
            e.ignore()
            return
        self._closing = True
        try:
            self.hotkeys.clear()
        except Exception:  # noqa: BLE001
            log.exception("Falha ao desvincular hotkeys ao fechar")
        try:
            self.backend.shutdown()
        except Exception:  # noqa: BLE001
            log.exception("Falha ao encerrar o backend")
        super().closeEvent(e)
