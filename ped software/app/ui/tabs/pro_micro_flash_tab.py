from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QThread, QTimer, Signal
from PySide6.QtWidgets import QApplication
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.i18n.translator import tr
from app.models.panels import PANEL_BY_NAME, PANEL_FIRMWARE_SPECS
from app.services.flash_history import FlashHistory, FlashHistoryEntry
from app.services.pcb_manager import PcbManager
from app.services.pro_micro_flasher import ProMicroFlasher
from app.services.serial_devices import (
    is_port_blocked_for_probe,
    normalize_panel_name,
    probe_panel_identity,
    probe_panel_name,
)
from app.ui.widgets.log_panel import LogPanel

PANEL_PROFILE_KEYS = {
    "RMP": "rmp",
    "RMP-FO": "rmp_fo",
    "ACP": "acp",
    "ATC-TCAS": "tcas",
    "PED-WXR": "wxr",
    "PED-ECAM-SW": "ecam",
    "SPEED-BRAKE": "speed_brake",
    "MIP-HYD-PRS": "accu_press",
    "Chrono": "chrono",
    "Autobrake": "autobrake",
}


class _RefreshDevicesWorker(QThread):
    finished_refresh = Signal(list, object)

    def __init__(self, flasher: ProMicroFlasher) -> None:
        super().__init__()
        self._flasher = flasher

    def run(self) -> None:
        from concurrent.futures import ThreadPoolExecutor, as_completed

        devices = self._flasher.detect_devices()
        entries: list[tuple[str, str, str | None]] = []

        def _probe(device) -> tuple[str, str, str | None]:
            if self.isInterruptionRequested():
                return device.serial_port, device.description, None
            if is_port_blocked_for_probe(device.serial_port):
                return device.serial_port, device.description, None
            panel = probe_panel_name(device.serial_port, timeout=2.5, soft_reset=False)
            if panel:
                panel = normalize_panel_name(panel)
            return device.serial_port, device.description, panel

        if not devices:
            self.finished_refresh.emit([], None)
            return

        with ThreadPoolExecutor(max_workers=min(3, len(devices))) as pool:
            futures = [pool.submit(_probe, device) for device in devices]
            for future in as_completed(futures):
                try:
                    entries.append(future.result())
                except Exception:
                    pass

        entries.sort(key=lambda item: item[0])
        self.finished_refresh.emit(entries, devices[0].serial_port if devices else None)


class _FlashWorker(QThread):
    finished_flash = Signal(bool, str)

    def __init__(
        self,
        flasher: ProMicroFlasher,
        *,
        profile_key: str,
        serial_port: str,
        custom_firmware: str = "",
        custom_kind: str = "default",
    ) -> None:
        super().__init__()
        self._flasher = flasher
        self._profile_key = profile_key
        self._serial_port = serial_port
        self._custom_firmware = custom_firmware
        self._custom_kind = custom_kind

    def cancel(self) -> None:
        self._flasher.request_cancel()
        self.requestInterruption()

    def run(self) -> None:
        try:
            if self.isInterruptionRequested():
                self.finished_flash.emit(False, tr("flash_promicro.flash_cancelled"))
                return
            if self._custom_kind == "hex":
                success, message = self._flasher.flash_hex(
                    self._custom_firmware,
                    self._serial_port,
                )
            elif self._custom_kind == "source":
                success, message = self._flasher.flash_profile(
                    self._profile_key,
                    self._serial_port,
                    custom_source=self._custom_firmware,
                )
            else:
                success, message = self._flasher.flash_profile(
                    self._profile_key,
                    self._serial_port,
                )
            if self.isInterruptionRequested():
                self.finished_flash.emit(False, tr("flash_promicro.flash_cancelled"))
                return
            self.finished_flash.emit(success, message)
        except Exception as exc:
            self.finished_flash.emit(False, tr("flash_promicro.flash_error", error=exc))


class ProMicroFlashTab(QWidget):
    def __init__(
        self,
        pcb_manager: PcbManager | None = None,
        *,
        github_firmware_resolver: Callable[[str], Path | None] | None = None,
        on_before_flash: Callable[[], None] | None = None,
        on_after_flash: Callable[[], None] | None = None,
        on_flash_end: Callable[[], None] | None = None,
        on_flash_success: Callable[[str, str], None] | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._github_firmware_resolver = github_firmware_resolver
        self._github_mode = github_firmware_resolver is not None
        self._manual_hex_path: Path | None = None
        self._on_before_flash = on_before_flash
        self._on_after_flash = on_after_flash
        self._on_flash_end = on_flash_end
        self._on_flash_success = on_flash_success
        self._pcb_manager = pcb_manager
        self._flasher = ProMicroFlasher()
        self._flash_worker: _FlashWorker | None = None
        self._refresh_worker: _RefreshDevicesWorker | None = None
        self._flash_history = FlashHistory()
        self._last_entries: list[tuple[str, str, str | None]] = []
        self._last_status_text = ""
        self._last_missing_log_at = 0.0
        self._panel_combo = QComboBox()
        self._firmware_path = QLineEdit()
        self._fw_file_value = QLabel()
        self._fw_version_value = QLabel()
        self._fw_status_value = QLabel()
        self._fw_file_value.setObjectName("fwInfoValue")
        self._fw_version_value.setObjectName("fwInfoValue")
        self._fw_status_value.setObjectName("fwInfoValue")
        self._fw_info_frame = QFrame()
        self._fw_info_frame.setObjectName("fwInfoFrame")
        self._device_combo = QComboBox()
        self._device_combo.setMinimumWidth(280)
        self._progress = QProgressBar()
        self._progress.setRange(0, 0)
        self._progress.setVisible(False)
        self._log = LogPanel()

        self._firmware_path.clear()

        if self._github_mode:
            self._panel_combo.clear()
            for spec in PANEL_FIRMWARE_SPECS:
                if spec.controller != "pro_micro":
                    continue
                self._panel_combo.addItem(spec.panel_name, spec.profile_key)
        else:
            for profile in self._flasher.profiles():
                self._panel_combo.addItem(profile.label, profile.key)
        self._panel_combo.currentIndexChanged.connect(self._on_panel_changed)

        self._browse_btn = QPushButton()
        self._browse_btn.setObjectName("secondaryButton")
        self._browse_btn.clicked.connect(self._browse_firmware)

        self._desktop_btn = QPushButton()
        self._desktop_btn.setObjectName("secondaryButton")
        self._desktop_btn.clicked.connect(self._save_firmware_to_desktop)

        if self._github_mode:
            self._firmware_path.hide()
            self._browse_btn.show()
            self._desktop_btn.show()
        else:
            self._desktop_btn.hide()
            if self._github_firmware_resolver is not None:
                self._browse_btn.hide()
                self._firmware_path.setReadOnly(True)

        self._refresh_btn = QPushButton()
        self._refresh_btn.setObjectName("secondaryButton")
        self._refresh_btn.clicked.connect(lambda: self.refresh_devices(manual=True))

        self._restart_btn = QPushButton()
        self._restart_btn.setObjectName("secondaryButton")
        self._restart_btn.clicked.connect(self._restart_device)

        self._preflight_btn = QPushButton()
        self._preflight_btn.setObjectName("secondaryButton")
        self._preflight_btn.clicked.connect(self._preflight_selected)

        self._flash_btn = QPushButton()
        self._flash_btn.clicked.connect(self._flash_device)

        self._stop_btn = QPushButton()
        self._stop_btn.setObjectName("secondaryButton")
        self._stop_btn.setEnabled(False)
        self._stop_btn.clicked.connect(self._stop_flash)

        self._status_label = QLabel()
        self._status_label.setObjectName("statusWarn")

        card = QFrame()
        card.setObjectName("card")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(18, 18, 18, 18)

        self._title = QLabel()
        self._title.setObjectName("cardTitle")
        card_layout.addWidget(self._title)
        card_layout.addWidget(self._status_label)

        panel_row = QHBoxLayout()
        self._panel_label = QLabel()
        panel_row.addWidget(self._panel_label)
        panel_row.addWidget(self._panel_combo)
        card_layout.addLayout(panel_row)

        if self._github_mode:
            fw_info_layout = QVBoxLayout(self._fw_info_frame)
            fw_info_layout.setContentsMargins(12, 10, 12, 10)
            fw_info_layout.setSpacing(6)
            self._fw_file_label = QLabel()
            self._fw_version_label = QLabel()
            self._fw_status_label = QLabel()
            for title_lbl, value_lbl in (
                (self._fw_file_label, self._fw_file_value),
                (self._fw_version_label, self._fw_version_value),
                (self._fw_status_label, self._fw_status_value),
            ):
                row = QHBoxLayout()
                row.addWidget(title_lbl)
                row.addWidget(value_lbl, stretch=1)
                fw_info_layout.addLayout(row)
            btn_row = QHBoxLayout()
            btn_row.addWidget(self._desktop_btn)
            btn_row.addWidget(self._browse_btn)
            btn_row.addStretch()
            fw_info_layout.addLayout(btn_row)
            card_layout.addWidget(self._fw_info_frame)
        else:
            firmware_row = QHBoxLayout()
            firmware_row.addWidget(self._firmware_path)
            firmware_row.addWidget(self._browse_btn)
            card_layout.addLayout(firmware_row)

        device_row = QHBoxLayout()
        self._device_label = QLabel()
        device_row.addWidget(self._device_label)
        device_row.addWidget(self._device_combo, stretch=1)
        device_row.addWidget(self._preflight_btn)
        device_row.addWidget(self._restart_btn)
        device_row.addWidget(self._refresh_btn)
        card_layout.addLayout(device_row)

        button_row = QHBoxLayout()
        button_row.addWidget(self._flash_btn)
        button_row.addWidget(self._stop_btn)
        button_row.addStretch()
        card_layout.addLayout(button_row)
        card_layout.addWidget(self._progress)

        self._test_result = QLabel()
        self._test_result.setWordWrap(True)
        self._test_result.hide()
        card_layout.addWidget(self._test_result)

        self._history_label = QLabel()
        self._history_label.setWordWrap(True)
        self._history_label.setStyleSheet("color: #8b949e; font-size: 12px;")
        card_layout.addWidget(self._history_label)

        layout = QVBoxLayout(self)
        layout.addWidget(card)
        layout.addWidget(self._log)

        self._timer = QTimer(self)
        self._timer.setInterval(30000)
        self._timer.timeout.connect(lambda: self.refresh_devices(manual=False))
        self.retranslate_ui()
        self._on_panel_changed()
        self._refresh_history_display()

    def _refresh_history_display(self) -> None:
        entries = self._flash_history.entries()[:5]
        if not entries:
            self._history_label.setText(tr("flash_promicro.history_empty"))
            return
        lines = [tr("flash_promicro.history_title")]
        for item in entries:
            status = "OK" if item.success else "FAIL"
            lines.append(
                f"{item.timestamp} | {item.profile_label} | {item.serial_port} | {status}"
            )
        self._history_label.setText("\n".join(lines))

    def _run_post_flash_test(self, serial_port: str) -> tuple[str, str, str]:
        probe = probe_panel_identity(serial_port, timeout=2.5)
        if probe and (probe.panel_name or probe.hardware_sn):
            panel = probe.panel_name or "?"
            sn = probe.hardware_sn or ""
            self._test_result.setText(
                tr("flash_promicro.test_ok", port=serial_port, panel=panel, sn=sn or "—")
            )
            self._test_result.setStyleSheet("color: #3fb950; font-weight: 600;")
            self._test_result.show()
            return panel, sn, "ok"
        self._test_result.setText(tr("flash_promicro.test_fail", port=serial_port))
        self._test_result.setStyleSheet("color: #f85149; font-weight: 600;")
        self._test_result.show()
        return "", "", "fail"

    def on_tab_shown(self) -> None:
        if not self._timer.isActive():
            self._timer.start()
        self.refresh_devices(manual=False)

    def on_tab_hidden(self) -> None:
        self._timer.stop()
        if self._refresh_worker and self._refresh_worker.isRunning():
            self._refresh_worker.requestInterruption()

    def sync_github_panel_labels(self, labels: dict[str, str]) -> None:
        if not self._github_mode or not labels:
            return
        current = self._current_profile_key()
        for index in range(self._panel_combo.count()):
            key = self._panel_combo.itemData(index)
            if key in labels:
                self._panel_combo.setItemText(index, labels[key])
        idx = self._panel_combo.findData(current)
        if idx >= 0:
            self._panel_combo.setCurrentIndex(idx)

    def _panel_name_for_profile(self, profile_key: str) -> str:
        for spec in PANEL_FIRMWARE_SPECS:
            if spec.profile_key == profile_key:
                return spec.panel_name
        return profile_key.upper()

    def _save_firmware_to_desktop(self) -> None:
        from PySide6.QtWidgets import QFileDialog

        profile_key = self._current_profile_key()
        panel_name = self._panel_name_for_profile(profile_key)
        if self._github_firmware_resolver is None:
            return
        cached = self._github_firmware_resolver(profile_key)
        if cached is None or not Path(cached).is_file():
            QMessageBox.warning(
                self,
                tr("flash_promicro.save_desktop"),
                tr("fw_updater.flash.github_missing"),
            )
            return
        folder = QFileDialog.getExistingDirectory(
            self,
            tr("fw_updater.choose_save_folder"),
            str(Path.home() / "Desktop"),
        )
        if not folder:
            return
        try:
            from app.services.firmware_updater import FirmwareUpdater

            dest = FirmwareUpdater(github_only=True).export_to_folder(panel_name, folder)
        except Exception as exc:
            QMessageBox.warning(
                self,
                tr("flash_promicro.save_desktop"),
                tr("fw_updater.desktop.failed", error=str(exc)),
            )
            return
        self._manual_hex_path = dest
        self._on_panel_changed()
        self._log.append(tr("fw_updater.download_saved", path=str(dest)), "ok")

    def retranslate_ui(self) -> None:
        self._title.setText(tr("flash_promicro.title"))
        self._panel_label.setText(tr("flash_promicro.panel"))
        self._device_label.setText(tr("flash_promicro.device"))
        self._browse_btn.setText(
            tr("flash_promicro.browse_desktop") if self._github_mode else tr("flash_promicro.browse")
        )
        self._desktop_btn.setText(tr("flash_promicro.save_desktop"))
        self._refresh_btn.setText(tr("flash_promicro.refresh"))
        self._restart_btn.setText(tr("flash_promicro.restart_usb"))
        self._restart_btn.setToolTip(tr("flash_promicro.restart_tooltip"))
        self._preflight_btn.setText(tr("flash_promicro.preflight"))
        self._log.set_title(tr("flash_promicro.log"))
        if self._github_mode:
            self._fw_file_label.setText(tr("flash_promicro.file_label"))
            self._fw_version_label.setText(tr("flash_promicro.version_label"))
            self._fw_status_label.setText(tr("flash_promicro.status_label"))
        else:
            self._firmware_path.setPlaceholderText(tr("flash_promicro.firmware_placeholder"))
        if not self._device_combo.count():
            self._status_label.setText(tr("flash_promicro.searching"))
        self._update_flash_button_text()
        self._on_panel_changed()

    def _update_flash_button_text(self) -> None:
        if self._github_mode:
            panel = self._panel_combo.currentText() or tr("flash_promicro.flash")
            self._flash_btn.setText(tr("flash_promicro.flash_panel", panel=panel))
        else:
            profile_key = self._current_profile_key()
            key_map = {
                "rmp": "flash_promicro.flash_rmp",
                "acp": "flash_promicro.flash_acp",
                "tcas": "flash_promicro.flash_tcas",
                "wxr": "flash_promicro.flash_wxr",
                "ecam": "flash_promicro.flash_ecam",
                "chrono": "flash_promicro.flash_ecam",
                "autobrake": "flash_promicro.flash_ecam",
            }
            self._flash_btn.setText(tr(key_map.get(profile_key, "flash_promicro.flash")))
        self._stop_btn.setText(tr("flash_promicro.stop"))

    def shutdown(self) -> None:
        self._timer.stop()
        self._cancel_refresh_worker(wait_ms=6000)
        if self._flash_worker and self._flash_worker.isRunning():
            self._flash_worker.cancel()
            self._flash_worker.wait(3000)
        self._flash_worker = None

    def _cancel_refresh_worker(self, wait_ms: int = 6000) -> None:
        worker = self._refresh_worker
        if worker is None:
            return
        if worker.isRunning():
            worker.requestInterruption()
            worker.wait(wait_ms)
        self._refresh_worker = None

    def _stop_flash(self) -> None:
        if self._flash_worker and self._flash_worker.isRunning():
            self._log.append(tr("flash_promicro.flash_aborting"), "warn")
            self._flash_worker.cancel()
            return
        self._set_busy(False)
        self._log.append(tr("flash_promicro.no_flash_running"), "info")

    def _current_profile_key(self) -> str:
        return self._panel_combo.currentData() or "rmp"

    def _on_panel_changed(self) -> None:
        self._update_flash_button_text()
        profile_key = self._current_profile_key()
        if self._github_mode:
            panel_name = self._panel_name_for_profile(profile_key)
            spec = PANEL_BY_NAME.get(panel_name)
            filename = spec.filename if spec else "—"
            cached = self._github_firmware_resolver(profile_key) if self._github_firmware_resolver else None
            hex_path = self._manual_hex_path if self._manual_hex_path and self._manual_hex_path.is_file() else cached
            if hex_path and Path(hex_path).is_file():
                from app.services.firmware_updater import FirmwareUpdater

                version = FirmwareUpdater(github_only=True).cached_panel_version(panel_name)
                display_version = tr("fw_updater.local.version", version=version) if version else "—"
                self._fw_file_value.setText(Path(hex_path).name)
                self._fw_version_value.setText(display_version)
                if self._manual_hex_path and self._manual_hex_path.is_file():
                    self._fw_status_value.setText(
                        tr("flash_promicro.status_desktop", file=self._manual_hex_path.name)
                    )
                else:
                    self._fw_status_value.setText(tr("flash_promicro.status_ready"))
                self._status_label.setText(tr("fw_updater.flash.github_ready", file=Path(hex_path).name))
                self._status_label.setObjectName("statusOk")
            else:
                self._fw_file_value.setText(filename)
                self._fw_version_value.setText("—")
                self._fw_status_value.setText(tr("flash_promicro.status_missing"))
                self._status_label.setText(tr("fw_updater.flash.github_missing"))
                self._status_label.setObjectName("statusWarn")
            return
        display = self._flasher.default_firmware_display_path(profile_key)
        if display.exists():
            self._firmware_path.setText(str(display))
            self._status_label.setText(
                self._flasher.firmware_status_label(profile_key, display)
            )
            self._status_label.setObjectName("statusOk")
        elif not self._firmware_path.text().strip():
            self._firmware_path.clear()

    def refresh_devices(self, *, manual: bool = False) -> str:
        if self._flash_worker and self._flash_worker.isRunning():
            return self._status_label.text()
        from app.services.serial_devices import is_flash_session_active

        if is_flash_session_active():
            return self._status_label.text()
        if self._refresh_worker and self._refresh_worker.isRunning():
            return self._status_label.text()

        current = self._device_combo.currentData()
        self._status_label.setText(tr("flash_promicro.searching_ports"))
        self._status_label.setObjectName("statusWarn")
        self._refresh_btn.setEnabled(False)

        worker = _RefreshDevicesWorker(self._flasher)
        worker.finished_refresh.connect(
            lambda entries, _first: self._apply_refresh_results(
                entries, current, manual=manual
            )
        )
        worker.finished.connect(worker.deleteLater)
        self._refresh_worker = worker
        worker.start()
        return self._status_label.text()

    def _apply_refresh_results(
        self,
        entries: list[tuple[str, str, str | None]],
        current: str | None,
        *,
        manual: bool = False,
    ) -> None:
        self._refresh_worker = None
        self._refresh_btn.setEnabled(True)
        self._last_entries = entries
        self._device_combo.clear()
        self._device_combo.addItem(tr("flash_promicro.device_select"), None)

        detected_profile: str | None = None
        for serial_port, description, panel in entries:
            label = serial_port
            if panel:
                label += f" — {panel}"
                if detected_profile is None:
                    detected_profile = PANEL_PROFILE_KEYS.get(panel)
            else:
                _port, mode = self._flasher.find_pro_micro_port(serial_port)
                if mode == "bootloader":
                    label += tr("flash_promicro.port_bootloader_suffix")
                elif description:
                    label += f" — {description}"
                else:
                    label += tr("flash_promicro.port_no_response_suffix")
            self._device_combo.addItem(label, serial_port)

        if detected_profile:
            profile_index = self._panel_combo.findData(detected_profile)
            if profile_index >= 0:
                self._panel_combo.setCurrentIndex(profile_index)

        if current is not None:
            index = self._device_combo.findData(current)
            if index >= 0:
                self._device_combo.setCurrentIndex(index)

        can_flash = bool(entries) and self._flasher.platformio_available

        if entries:
            profile_key = self._current_profile_key()
            profile_label = self._panel_combo.currentText()
            detected_names = [entry[2] for entry in entries if entry[2]]
            if not detected_names and len(entries) == 1:
                port_name = entries[0][0]
                _port, mode = self._flasher.find_pro_micro_port(port_name)
                if mode == "bootloader":
                    status = tr("flash_promicro.status_bootloader", port=port_name)
                else:
                    status = tr("flash_promicro.status_no_firmware", port=port_name)
            else:
                status = tr(
                    "flash_promicro.status_detected",
                    port=entries[0][0],
                    panel=profile_label,
                )
                if detected_profile and detected_profile != profile_key:
                    status += tr("flash_promicro.status_mismatch_suffix")
            self._status_label.setText(status)
            self._status_label.setObjectName("statusOk")
            self._flash_btn.setEnabled(can_flash)
            self._last_status_text = status
            if not self._timer.isActive():
                self._timer.start(15000)
            else:
                self._timer.setInterval(15000)
        else:
            status = tr("flash_promicro.no_device")
            self._status_label.setText(status)
            self._status_label.setObjectName("statusError")
            self._flash_btn.setEnabled(False)
            self._timer.setInterval(30000)
            now = time.monotonic()
            should_log = manual or (
                status != self._last_status_text
                and now - self._last_missing_log_at >= 60.0
            )
            if should_log:
                self._last_missing_log_at = now
                self._log.append(tr("flash_promicro.hint_no_device"), "warn")
            self._last_status_text = status

        self._status_label.style().unpolish(self._status_label)
        self._status_label.style().polish(self._status_label)
        return self._status_label.text()

    def _restart_device(self) -> None:
        serial_port = self._device_combo.currentData()
        if not serial_port:
            self._log.append(tr("flash_promicro.select_port_restart"), "warn")
            return
        self._log.append(tr("flash_promicro.restart_try", port=serial_port), "info")
        ok, message = self._flasher.restart_pro_micro(serial_port)
        self._log.append(message, "ok" if ok else "warn")
        if ok:
            self.refresh_devices(manual=True)

    def _preflight_selected(self) -> None:
        serial_port = self._device_combo.currentData()
        if not serial_port:
            self._log.append(tr("flash_promicro.select_port_preflight"), "warn")
            return
        profile_key = self._current_profile_key()
        self._log.append(
            tr(
                "flash_promicro.preflight_start",
                panel=self._panel_combo.currentText(),
                port=serial_port,
            ),
            "info",
        )
        result = self._flasher.preflight_flash(profile_key, serial_port)
        level = "ok" if result.ok else "warn"
        self._log.append(result.message, level)

    def _browse_firmware(self) -> None:
        if self._github_mode:
            desktop = Path.home() / "Desktop"
            path, _ = QFileDialog.getOpenFileName(
                self,
                tr("flash_promicro.browse_desktop"),
                str(desktop),
                "Intel HEX (*.hex)",
            )
            if path:
                self._manual_hex_path = Path(path)
                self._on_panel_changed()
            return

        profile_key = self._current_profile_key()
        start = self._flasher.default_firmware_display_path(profile_key)
        start_dir = str(start.parent if start.parent.exists() else start)
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Firmware-Quellcode oder HEX wählen",
            start_dir,
            (
                "Quellcode (*.ino *.cpp *.c);;"
                "Intel HEX (*.hex);;"
                "Alle Dateien (*.*)"
            ),
        )
        if path:
            self._firmware_path.setText(path)
            self._status_label.setText(
                self._flasher.firmware_status_label(profile_key, Path(path))
            )
            self._status_label.setObjectName("statusOk")

    def _resolve_custom_firmware(self, profile_key: str) -> tuple[str, str]:
        if self._github_mode:
            if self._manual_hex_path and self._manual_hex_path.is_file():
                return str(self._manual_hex_path), "hex"
            if self._github_firmware_resolver:
                cached = self._github_firmware_resolver(profile_key)
                if cached and Path(cached).is_file():
                    return str(cached), "hex"
            return "", "default"

        if self._github_firmware_resolver is not None:
            cached = self._github_firmware_resolver(profile_key)
            if cached and cached.is_file():
                return str(cached), "hex"
            return "", "default"

        entered = self._firmware_path.text().strip()
        if not entered:
            return "", "default"

        entered_path = Path(entered)
        default_display = self._flasher.default_firmware_display_path(profile_key)
        try:
            if entered_path.resolve() == default_display.resolve():
                return "", "default"
        except OSError:
            pass

        suffix = entered_path.suffix.lower()
        if suffix in {".ino", ".cpp", ".c"}:
            return entered, "source"
        if suffix == ".hex":
            return entered, "hex"
        return entered, "hex"

    def selected_serial_port(self) -> str:
        return str(self._device_combo.currentData() or "").strip()

    def _auto_bind_after_flash(
        self,
        profile_key: str,
        serial_port: str,
        hardware_sn: str = "",
    ) -> tuple[bool, str]:
        if self._pcb_manager is None or not serial_port:
            return False, ""
        module_name = normalize_panel_name(
            self._flasher.module_name_for_profile(profile_key) or ""
        )
        if not module_name:
            return False, ""
        board = self._pcb_manager.ensure_board_for_module(
            module_name,
            display_name=module_name,
            controller="pro_micro",
        )
        usb_serial = self._flasher.usb_identity_for_port(serial_port)
        if not hardware_sn:
            try:
                identity = probe_panel_identity(serial_port, timeout=3.0)
                if identity and identity.hardware_sn:
                    hardware_sn = identity.hardware_sn
            except Exception:
                pass
        ok, message = self._pcb_manager.assign_serial_port(
            board.id,
            serial_port,
            usb_serial=usb_serial,
        )
        if not ok:
            ok, message = self._pcb_manager.force_bind_port(
                board.id,
                serial_port,
                usb_serial=usb_serial,
                hardware_sn=hardware_sn,
            )
        if ok and hardware_sn:
            self._pcb_manager.persist_module_serial(board.id, hardware_sn)
            message = tr(
                "fw_updater.flash.eeprom_ok",
                sn=hardware_sn,
                panel=module_name,
            )
        if ok:
            self._pcb_manager.request_refresh(
                auto_identify=True,
                phased=True,
                bridge_running=False,
            )
        return ok, message

    def _flash_device(self) -> None:
        if self._flash_worker and self._flash_worker.isRunning():
            self._log.append(tr("flash_promicro.flash_running"), "warn")
            return

        profile_key = self._current_profile_key()
        profile_label = self._panel_combo.currentText()
        custom_firmware, custom_kind = self._resolve_custom_firmware(profile_key)

        if self._github_mode and custom_kind == "default":
            QMessageBox.warning(
                self,
                tr("flash_promicro.title"),
                tr("fw_updater.flash.github_missing"),
            )
            return

        serial_port = self._device_combo.currentData()
        if not serial_port:
            self._log.append(tr("flash_promicro.select_port"), "warn")
            return

        preflight = self._flasher.preflight_flash(profile_key, serial_port)
        if not preflight.ok:
            self._log.append(preflight.message, "error")
            QMessageBox.critical(
                self,
                tr("flash_promicro.wrong_panel_title"),
                preflight.message,
            )
            return
        self._log.append(preflight.message, "info")

        detected_panel = ""
        for port, _desc, panel in self._last_entries:
            if port == serial_port:
                detected_panel = panel or tr("flash_promicro.unknown_panel")
                break
        confirm = QMessageBox.question(
            self,
            tr("flash_promicro.confirm_title"),
            tr(
                "flash_promicro.confirm_body",
                profile=profile_label,
                port=serial_port,
                detected=detected_panel or tr("flash_promicro.unknown_panel"),
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return

        self._test_result.hide()
        self._set_busy(True)
        self._timer.stop()
        if custom_kind == "default":
            firmware_name = self._fw_file_value.text() if self._github_mode else (
                self._firmware_path.text().strip() or f"firmware-{profile_key}/"
            )
        else:
            firmware_name = Path(custom_firmware).name
        self._log.append(
            tr(
                "flash_promicro.flash_start",
                panel=profile_label,
                port=serial_port,
                file=firmware_name,
            ),
            "info",
        )
        if not self._github_mode and profile_key == "ecam" and custom_kind in ("default", "source"):
            self._log.append(tr("flash_promicro.build_ecam"), "info")
        elif not self._github_mode and custom_kind in ("default", "source"):
            self._log.append(tr("flash_promicro.build_source"), "info")
        if profile_key == "ecam":
            _port, mode = self._flasher.find_pro_micro_port(serial_port)
            if mode == "bootloader":
                self._log.append(tr("flash_promicro.bootloader_detected"), "info")
            else:
                self._log.append(tr("flash_promicro.flash_duration_hint"), "info")

        if self._on_before_flash:
            self._log.append(tr("flash_promicro.disconnect_fenix"), "info")
            self._cancel_refresh_worker()
            self._on_before_flash()
            QApplication.processEvents()
            time.sleep(2.0)

        worker = _FlashWorker(
            self._flasher,
            profile_key=profile_key,
            serial_port=serial_port,
            custom_firmware=custom_firmware,
            custom_kind=custom_kind,
        )
        worker.finished_flash.connect(self._on_flash_finished)
        worker.finished.connect(self._clear_flash_worker)
        self._flash_worker = worker
        worker.start()

    def _clear_flash_worker(self) -> None:
        sender = self.sender()
        if sender is not self._flash_worker:
            return
        self._flash_worker = None

    def _on_flash_finished(self, success: bool, message: str) -> None:
        profile_key = self._current_profile_key()
        profile_label = self._panel_combo.currentText()
        serial_port = str(self._device_combo.currentData() or "")
        panel_detected = ""
        hardware_sn = ""
        try:
            if success and serial_port:
                discovered, _mode = self._flasher.find_pro_micro_port(serial_port)
                test_port = discovered or serial_port
                panel_detected, hardware_sn, _status = self._run_post_flash_test(test_port)

            if success and serial_port:
                discovered, _mode = self._flasher.find_pro_micro_port(serial_port)
                if discovered:
                    serial_port = discovered
                bind_ok, bind_msg = self._auto_bind_after_flash(
                    profile_key,
                    serial_port,
                    hardware_sn=hardware_sn,
                )
                if bind_msg:
                    self._log.append(
                        bind_msg,
                        "ok" if bind_ok else "warn",
                    )
                if self._on_flash_success:
                    try:
                        self._on_flash_success(profile_key, serial_port)
                    except Exception as exc:
                        self._log.append(
                            tr("flash_promicro.bind_failed", error=exc),
                            "error",
                        )

            self._flash_history.append(
                FlashHistoryEntry(
                    timestamp=FlashHistory.now_iso(),
                    profile_key=profile_key,
                    profile_label=profile_label,
                    serial_port=serial_port,
                    panel_detected=panel_detected,
                    hardware_sn=hardware_sn,
                    success=success,
                    message=message,
                )
            )
            self._refresh_history_display()

            if success and self._on_after_flash:
                self._on_after_flash()
                self._log.append(tr("flash_promicro.reconnect_fenix"), "info")
            elif not success:
                self._log.append(tr("flash_promicro.flash_failed_hint"), "warn")

            self._set_busy(False)
            self._timer.start()
            self._log.append(message, "ok" if success else "error")
            if success:
                QTimer.singleShot(6000, self.refresh_devices)
        finally:
            if self._on_flash_end:
                self._on_flash_end()

    def _set_busy(self, busy: bool) -> None:
        self._progress.setVisible(busy)
        self._flash_btn.setDisabled(busy)
        self._stop_btn.setEnabled(busy)
        self._panel_combo.setDisabled(busy)
        self._device_combo.setDisabled(busy)
