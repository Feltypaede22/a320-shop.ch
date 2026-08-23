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
from app.services.flash_history import FlashHistory, FlashHistoryEntry
from app.services.flasher import PicoFlasher
from app.ui.widgets.log_panel import LogPanel


class _PicoFlashWorker(QThread):
    finished_flash = Signal(bool, str)

    def __init__(
        self,
        flasher: PicoFlasher,
        *,
        profile_key: str,
        target_drive: str | None,
        custom_firmware: str = "",
        custom_kind: str = "default",
    ) -> None:
        super().__init__()
        self._flasher = flasher
        self._profile_key = profile_key
        self._target_drive = target_drive
        self._custom_firmware = custom_firmware
        self._custom_kind = custom_kind

    def cancel(self) -> None:
        self._flasher.request_cancel()
        self.requestInterruption()

    def run(self) -> None:
        try:
            if self.isInterruptionRequested():
                self.finished_flash.emit(False, "Flash abgebrochen.")
                return
            if self._custom_kind == "uf2":
                success, message = self._flasher.flash_uf2(
                    self._custom_firmware,
                    self._target_drive,
                )
            else:
                custom_source = self._custom_firmware if self._custom_kind == "source" else ""
                success, message = self._flasher.build_and_flash_profile(
                    self._profile_key,
                    self._target_drive,
                    custom_source=custom_source,
                )
            if self.isInterruptionRequested():
                self.finished_flash.emit(False, "Flash abgebrochen.")
                return
            self.finished_flash.emit(success, message)
        except Exception as exc:
            self.finished_flash.emit(False, f"Flash-Fehler: {exc}")


class FlashTab(QWidget):
    def __init__(
        self,
        on_before_flash: Callable[[], None] | None = None,
        on_after_flash: Callable[[], None] | None = None,
        on_flash_end: Callable[[], None] | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._on_before_flash = on_before_flash
        self._on_after_flash = on_after_flash
        self._on_flash_end = on_flash_end
        self._flasher = PicoFlasher(project_root=Path.cwd())
        self._flash_worker: _PicoFlashWorker | None = None
        self._flash_history = FlashHistory()
        self._panel_combo = QComboBox()
        self._firmware_path = QLineEdit()
        self._firmware_path.clear()
        self._device_combo = QComboBox()
        self._device_combo.setMinimumWidth(280)
        self._progress = QProgressBar()
        self._progress.setRange(0, 0)
        self._progress.setVisible(False)
        self._log = LogPanel()

        for profile in self._flasher.overhead_profiles():
            self._panel_combo.addItem(profile.label, profile.key)
        self._panel_combo.currentIndexChanged.connect(self._on_panel_changed)

        self._browse_btn = QPushButton()
        self._browse_btn.setObjectName("secondaryButton")
        self._browse_btn.clicked.connect(self._browse_firmware)

        self._refresh_btn = QPushButton()
        self._refresh_btn.setObjectName("secondaryButton")
        self._refresh_btn.clicked.connect(self.refresh_devices)

        self._flash_bootsel_btn = QPushButton()
        self._flash_bootsel_btn.clicked.connect(self._flash_bootsel)

        self._flash_picotool_btn = QPushButton()
        self._flash_picotool_btn.clicked.connect(self._flash_picotool)
        self._flash_picotool_btn.setEnabled(self._flasher.picotool_available)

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

        firmware_row = QHBoxLayout()
        firmware_row.addWidget(self._firmware_path)
        firmware_row.addWidget(self._browse_btn)
        card_layout.addLayout(firmware_row)

        device_row = QHBoxLayout()
        self._device_label = QLabel()
        device_row.addWidget(self._device_label)
        device_row.addWidget(self._device_combo, stretch=1)
        device_row.addWidget(self._refresh_btn)
        card_layout.addLayout(device_row)

        button_row = QHBoxLayout()
        button_row.addWidget(self._flash_bootsel_btn)
        button_row.addWidget(self._flash_picotool_btn)
        button_row.addWidget(self._stop_btn)
        button_row.addStretch()
        card_layout.addLayout(button_row)
        card_layout.addWidget(self._progress)

        self._test_result = QLabel()
        self._test_result.setWordWrap(True)
        self._test_result.hide()
        card_layout.addWidget(self._test_result)

        layout = QVBoxLayout(self)
        layout.addWidget(card)
        layout.addWidget(self._log)

        self._timer = QTimer(self)
        self._timer.setInterval(8000)
        self._timer.timeout.connect(self.refresh_devices)
        self._timer.start()
        self.retranslate_ui()
        self._on_panel_changed()
        self.refresh_devices()

    def retranslate_ui(self) -> None:
        self._title.setText(tr("flash_pico.title"))
        self._panel_label.setText(tr("flash_pico.panel"))
        self._device_label.setText(tr("flash_pico.device"))
        self._browse_btn.setText(tr("flash_pico.browse"))
        self._refresh_btn.setText(tr("flash_pico.refresh"))
        self._flash_picotool_btn.setText(tr("flash_pico.flash_picotool"))
        self._stop_btn.setText(tr("flash_pico.stop"))
        self._log.set_title(tr("flash_pico.log"))
        self._firmware_path.setPlaceholderText(tr("flash_pico.firmware_placeholder"))
        if not self._device_combo.count():
            self._status_label.setText(tr("flash_pico.searching"))
        self._update_flash_button_text()

    def _update_flash_button_text(self) -> None:
        profile_key = self._current_profile_key()
        profile = next(
            (p for p in self._flasher.overhead_profiles() if p.key == profile_key),
            None,
        )
        label = profile.label if profile else "Overhead"
        self._flash_bootsel_btn.setText(tr("flash_pico.flash_bootsel", panel=label))

    def shutdown(self) -> None:
        self._timer.stop()
        if self._flash_worker and self._flash_worker.isRunning():
            self._flash_worker.cancel()
            self._flash_worker.wait(3000)
        self._flash_worker = None

    def _stop_flash(self) -> None:
        if self._flash_worker and self._flash_worker.isRunning():
            self._log.append("Build/Flash wird abgebrochen…", "warn")
            self._flash_worker.cancel()
            return
        self._set_busy(False)
        self._log.append("Kein laufender Flash-Vorgang.", "info")

    def _current_profile_key(self) -> str:
        return self._panel_combo.currentData() or "hyd_fuel"

    def _on_panel_changed(self) -> None:
        self._update_flash_button_text()
        profile_key = self._current_profile_key()
        display = self._flasher.default_firmware_display_path(profile_key)
        if display.exists():
            self._firmware_path.setText(str(display))
            self._status_label.setText(
                self._flasher.firmware_status_label(profile_key, display)
            )
            self._status_label.setObjectName("statusOk")
        elif not self._firmware_path.text().strip():
            self._firmware_path.clear()

    def refresh_devices(self) -> str:
        bootsel = self._flasher.detect_bootsel_devices()
        serial = [d for d in self._flasher.detect_devices() if getattr(d, "mode", None) == "Serial"]

        current = self._device_combo.currentData() if hasattr(self, "_device_combo") else None
        self._device_combo.clear()
        self._device_combo.addItem("— Automatisch (erstes BOOTSEL-Laufwerk) —", None)

        for device in bootsel:
            label = f"BOOTSEL: {device.path}"
            if device.label:
                label += f" ({device.label})"
            self._device_combo.addItem(label, device.path)

        if current is not None:
            index = self._device_combo.findData(current)
            if index >= 0:
                self._device_combo.setCurrentIndex(index)

        if bootsel:
            status = f"BOOTSEL bereit: {bootsel[0].path}"
            self._status_label.setText(status)
            self._status_label.setObjectName("statusOk")
            self._flash_bootsel_btn.setEnabled(True)
        elif serial:
            status = (
                f"Pico im Normalbetrieb ({serial[0].serial_port}) — "
                "für Flash BOOTSEL-Modus aktivieren"
            )
            self._status_label.setText(status)
            self._status_label.setObjectName("statusWarn")
            self._flash_bootsel_btn.setEnabled(False)
        else:
            status = "Kein Pico gefunden"
            self._status_label.setText(status)
            self._status_label.setObjectName("statusError")
            self._flash_bootsel_btn.setEnabled(False)

        self._status_label.style().unpolish(self._status_label)
        self._status_label.style().polish(self._status_label)
        return status

    def _browse_firmware(self) -> None:
        profile_key = self._current_profile_key()
        start = self._flasher.default_firmware_display_path(profile_key)
        start_dir = str(start.parent if start.parent.exists() else start)
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Overhead-Quellcode oder UF2 wählen",
            start_dir,
            (
                "Quellcode (*.cpp *.c *.h);;"
                "UF2 Firmware (*.uf2);;"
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
        if suffix in {".cpp", ".c", ".ino"}:
            return entered, "source"
        if suffix == ".uf2":
            return entered, "uf2"
        return entered, "uf2"

    def _confirm_pico_flash(self, profile_label: str, target: str | None) -> bool:
        target_label = target or tr("flash_pico.auto_drive")
        confirm = QMessageBox.question(
            self,
            tr("flash_pico.confirm_title"),
            tr(
                "flash_pico.confirm_body",
                profile=profile_label,
                target=target_label,
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return confirm == QMessageBox.StandardButton.Yes

    def _record_pico_flash(
        self, *, profile_key: str, profile_label: str, target: str, success: bool, message: str
    ) -> None:
        self._flash_history.append(
            FlashHistoryEntry(
                timestamp=FlashHistory.now_iso(),
                profile_key=profile_key,
                profile_label=profile_label,
                serial_port=target or "BOOTSEL",
                success=success,
                message=message,
            )
        )

    def _run_pico_post_test(self, profile_key: str) -> None:
        devices = self._flasher.detect_bootsel_devices()
        if devices:
            labels = ", ".join(d.serial_port or d.description for d in devices)
            self._test_result.setText(tr("flash_pico.test_bootsel", drives=labels))
            self._test_result.setStyleSheet("color: #f0ad4e;")
        else:
            self._test_result.setText(tr("flash_pico.test_ok", profile=profile_key))
            self._test_result.setStyleSheet("color: #3fb950; font-weight: 600;")
        self._test_result.show()

    def _flash_bootsel(self) -> None:
        if self._flash_worker and self._flash_worker.isRunning():
            self._log.append("Flash läuft bereits…", "warn")
            return

        profile_key = self._current_profile_key()
        profile_label = self._panel_combo.currentText()
        custom_firmware, custom_kind = self._resolve_custom_firmware(profile_key)
        target = self._device_combo.currentData()

        if not self._confirm_pico_flash(profile_label, target):
            return
        self._test_result.hide()

        if self._on_before_flash:
            self._on_before_flash()
        for _ in range(20):
            QApplication.processEvents()
            time.sleep(0.05)

        self._set_busy(True)
        target_label = target or "automatisch"
        if custom_kind == "uf2":
            self._log.append(
                f"Starte BOOTSEL-Flash → {target_label}: {Path(custom_firmware).name}",
                "info",
            )
        else:
            self._log.append(
                f"Starte Build aus Quellcode + BOOTSEL-Flash ({profile_key}) → {target_label}",
                "info",
            )

        self._flash_worker = _PicoFlashWorker(
            self._flasher,
            profile_key=profile_key,
            target_drive=target,
            custom_firmware=custom_firmware,
            custom_kind=custom_kind,
        )
        self._flash_worker.finished_flash.connect(self._on_flash_finished)
        self._flash_worker.start()

    def _flash_picotool(self) -> None:
        profile_key = self._current_profile_key()
        profile_label = self._panel_combo.currentText()
        custom_firmware, custom_kind = self._resolve_custom_firmware(profile_key)
        if not self._confirm_pico_flash(profile_label, tr("flash_pico.picotool")):
            return
        self._test_result.hide()
        if custom_kind in ("default", "source"):
            build_ok, build_out = self._flasher.build_profile(
                profile_key,
                custom_source=custom_firmware if custom_kind == "source" else "",
                force=custom_kind == "source",
            )
            if not build_ok:
                self._log.append(build_out, "error")
                return
            self._log.append(build_out, "info")
            firmware = self._flasher.resolve_firmware_path(profile_key)
        elif custom_kind == "uf2":
            firmware = custom_firmware
        else:
            firmware = custom_firmware

        if not firmware:
            self._log.append("Bitte zuerst Quellcode bauen oder UF2 wählen.", "warn")
            return

        if self._on_before_flash:
            self._on_before_flash()

        self._set_busy(True)
        self._log.append(f"Starte picotool-Flash: {Path(firmware).name}", "info")
        try:
            success, message = self._flasher.flash_with_picotool(firmware)
            self._set_busy(False)
            self._log.append(message, "ok" if success else "error")
            self._record_pico_flash(
                profile_key=profile_key,
                profile_label=profile_label,
                target="picotool",
                success=success,
                message=message,
            )
            if success:
                self._run_pico_post_test(profile_key)
            if self._on_after_flash:
                self._on_after_flash()
            if success:
                QTimer.singleShot(2500, self.refresh_devices)
        finally:
            if self._on_flash_end:
                self._on_flash_end()

    def _on_flash_finished(self, success: bool, message: str) -> None:
        profile_key = self._current_profile_key()
        profile_label = self._panel_combo.currentText()
        target = str(self._device_combo.currentData() or "BOOTSEL")
        try:
            self._set_busy(False)
            self._log.append(message, "ok" if success else "error")
            self._record_pico_flash(
                profile_key=profile_key,
                profile_label=profile_label,
                target=target,
                success=success,
                message=message,
            )
            if success:
                self._run_pico_post_test(profile_key)
            if self._on_after_flash:
                self._on_after_flash()
            if success:
                QTimer.singleShot(2500, self.refresh_devices)
            if self._flash_worker:
                self._flash_worker.deleteLater()
                self._flash_worker = None
        finally:
            if self._on_flash_end:
                self._on_flash_end()

    def _set_busy(self, busy: bool) -> None:
        self._progress.setVisible(busy)
        self._flash_bootsel_btn.setDisabled(busy)
        self._flash_picotool_btn.setDisabled(busy or not self._flasher.picotool_available)
        self._stop_btn.setEnabled(busy)
