from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QThread, QTimer, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.services.pcb_manager import PcbManager
from app.services.pro_micro_flasher import ProMicroFlasher
from app.ui.widgets.log_panel import LogPanel


class _Job(QThread):
    finished_job = Signal(bool, str)

    def __init__(self, fn, parent=None) -> None:
        super().__init__(parent)
        self._fn = fn

    def run(self) -> None:
        try:
            ok, message = self._fn()
        except Exception as exc:
            ok, message = False, str(exc)
        self.finished_job.emit(bool(ok), str(message))


class FirmwareToolsTab(QWidget):
    log_message = Signal(str, str)

    def __init__(self, pcb_manager: PcbManager, parent=None) -> None:
        super().__init__(parent)
        self._pcb_manager = pcb_manager
        self._flasher = ProMicroFlasher(Path.cwd())
        self._jobs: list[_Job] = []

        self._profile_combo = QComboBox()
        for profile in self._flasher.profiles():
            if not profile.project_dir:
                continue
            if profile.key not in {"rmp", "acp", "tcas", "wxr", "ecam", "blank_promicro"}:
                continue
            self._profile_combo.addItem(profile.label, profile.key)

        self._port_combo = QComboBox()
        self._port_combo.setMinimumWidth(260)

        btn_refresh_ports = QPushButton("Ports aktualisieren")
        btn_refresh_ports.setObjectName("secondaryButton")
        btn_refresh_ports.clicked.connect(self.refresh_ports)

        row_select = QHBoxLayout()
        row_select.addWidget(QLabel("Arduino:"))
        row_select.addWidget(self._profile_combo)
        row_select.addSpacing(12)
        row_select.addWidget(QLabel("USB/COM:"))
        row_select.addWidget(self._port_combo, stretch=1)
        row_select.addWidget(btn_refresh_ports)

        self._btn_reset = QPushButton("Reset (Bootloader raus)")
        self._btn_reset.setObjectName("secondaryButton")
        self._btn_reset.clicked.connect(self._reset_selected)

        self._btn_preflight = QPushButton("Preflight prüfen")
        self._btn_preflight.setObjectName("secondaryButton")
        self._btn_preflight.clicked.connect(self._preflight_selected)

        self._btn_double_reset = QPushButton("Double-Reset Helfer")
        self._btn_double_reset.setObjectName("secondaryButton")
        self._btn_double_reset.clicked.connect(self._double_reset_selected)

        self._btn_blank = QPushButton("Board leer flashen")
        self._btn_blank.setObjectName("secondaryButton")
        self._btn_blank.clicked.connect(self._flash_blank)

        self._btn_clear = QPushButton("Zuordnung zurücksetzen")
        self._btn_clear.setObjectName("secondaryButton")
        self._btn_clear.clicked.connect(self._clear_assignment)

        self._btn_pcb_refresh = QPushButton("PCB Refresh")
        self._btn_pcb_refresh.setObjectName("secondaryButton")
        self._btn_pcb_refresh.clicked.connect(self._pcb_refresh)

        row_actions = QHBoxLayout()
        row_actions.addWidget(self._btn_reset)
        row_actions.addWidget(self._btn_preflight)
        row_actions.addWidget(self._btn_double_reset)
        row_actions.addWidget(self._btn_blank)
        row_actions.addWidget(self._btn_clear)
        row_actions.addWidget(self._btn_pcb_refresh)
        row_actions.addStretch()

        self._log = LogPanel("Protokoll")
        self._log.setMinimumHeight(120)
        self._log.setMaximumHeight(160)
        self.log_message.connect(self._log.append)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)
        layout.addLayout(row_select)
        layout.addLayout(row_actions)
        layout.addWidget(self._log)
        layout.addStretch(1)

        self.refresh_ports()

    def refresh_ports(self) -> None:
        current = str(self._port_combo.currentData() or "").strip().upper()
        self._port_combo.blockSignals(True)
        self._port_combo.clear()
        devices = self._flasher.detect_reset_ports()
        for dev in devices:
            port = str(dev.serial_port or "").strip()
            if not port:
                continue
            parts = [port]
            if dev.mode == "bootloader":
                parts.append("Bootloader")
            elif dev.mode == "application":
                parts.append("Firmware aktiv")
            elif dev.mode:
                parts.append(dev.mode)
            if dev.description:
                parts.append(dev.description)
            if dev.usb_identity:
                parts.append(dev.usb_identity)
            label = " — ".join(parts)
            self._port_combo.addItem(label, port)
        if self._port_combo.count() == 0:
            self._port_combo.addItem("Kein USB/COM-Port gefunden", "")
        if current:
            idx = self._port_combo.findData(current)
            if idx >= 0:
                self._port_combo.setCurrentIndex(idx)
        elif self._port_combo.count() > 0:
            self._port_combo.setCurrentIndex(0)
        self._port_combo.blockSignals(False)
        self.log_message.emit(f"Ports: {len(devices)} gefunden.", "info")

    def _selected_port(self) -> str:
        return str(self._port_combo.currentData() or "").strip()

    def _reset_selected(self) -> None:
        port = self._selected_port()
        if not port:
            self.log_message.emit("Reset: Bitte einen COM-Port wählen.", "warn")
            return
        self.log_message.emit(f"Reset: versuche Pro Micro Neustart auf {port}…", "info")
        ok, msg = self._flasher.restart_pro_micro(port)
        self.log_message.emit(msg, "ok" if ok else "warn")

    def _preflight_selected(self) -> None:
        port = self._selected_port()
        if not port:
            self.log_message.emit("Preflight: Bitte einen COM-Port wählen.", "warn")
            return
        profile_key = str(self._profile_combo.currentData() or "rmp")
        self.log_message.emit(f"Preflight: prüfe {profile_key} auf {port}…", "info")
        result = self._flasher.preflight_flash(profile_key, port)
        level = "ok" if result.ok else "warn"
        self.log_message.emit(result.message, level)

    def _double_reset_selected(self) -> None:
        port = self._selected_port()
        if not port:
            self.log_message.emit("Double-Reset: Bitte einen COM-Port wählen.", "warn")
            return
        self.log_message.emit(
            f"Double-Reset: versuche Bootloader-Erkennung auf {port}…",
            "info",
        )
        job = _Job(lambda: self._flasher.double_reset_to_bootloader(port), parent=self)
        job.finished_job.connect(self._on_double_reset_finished)
        job.finished.connect(lambda: self._jobs.remove(job) if job in self._jobs else None)
        self._jobs.append(job)
        job.start()

    def _flash_blank(self) -> None:
        port = self._selected_port()
        if not port:
            self.log_message.emit("Leer flashen: Bitte einen COM-Port wählen.", "warn")
            return
        self.log_message.emit(f"Leer flashen: starte BLANK Pro Micro auf {port}…", "info")
        job = _Job(lambda: self._flasher.flash_from_source(port, "blank_promicro"), parent=self)
        job.finished_job.connect(lambda ok, msg: self.log_message.emit(msg, "ok" if ok else "error"))
        job.finished.connect(lambda: self._jobs.remove(job) if job in self._jobs else None)
        self._jobs.append(job)
        job.start()

    def _clear_assignment(self) -> None:
        port = self._selected_port()
        if not port:
            self.log_message.emit("Zurücksetzen: Bitte einen COM-Port wählen.", "warn")
            return
        ok, msg = self._flasher.clear_port_assignment(port)
        self.log_message.emit(msg, "ok" if ok else "warn")
        if ok:
            QTimer.singleShot(120, self._pcb_refresh)

    def _pcb_refresh(self) -> None:
        self.log_message.emit("PCB Refresh: starte USB-Erkennung…", "info")
        self._pcb_manager.request_refresh(auto_identify=True, phased=True, bridge_running=False)

    def _on_double_reset_finished(self, ok: bool, message: str) -> None:
        self.log_message.emit(message, "ok" if ok else "warn")
        self.refresh_ports()

    def on_tab_shown(self) -> None:
        self.refresh_ports()

    def shutdown(self) -> None:
        for job in list(self._jobs):
            if job.isRunning():
                job.requestInterruption()
                job.wait(2500)
