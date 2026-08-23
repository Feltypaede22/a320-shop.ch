"""Arduino Mega Flash — Throttle-Quadrant."""
from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QThread, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.i18n.translator import tr
from app.services.mega_flasher import MegaFlasher
from app.services.serial_devices import is_port_blocked_for_probe, normalize_panel_name, probe_panel_name
from app.ui.widgets.log_panel import LogPanel


class _MegaRefreshWorker(QThread):
    finished_refresh = Signal(list)

    def __init__(self, flasher: MegaFlasher) -> None:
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
            panel = probe_panel_name(device.serial_port, timeout=2.0, soft_reset=False)
            if panel:
                panel = normalize_panel_name(panel)
            return device.serial_port, device.description, panel

        if not devices:
            self.finished_refresh.emit([])
            return

        with ThreadPoolExecutor(max_workers=min(3, len(devices))) as pool:
            futures = [pool.submit(_probe, device) for device in devices]
            for future in as_completed(futures):
                try:
                    entries.append(future.result())
                except Exception:
                    pass
        entries.sort(key=lambda item: item[0])
        self.finished_refresh.emit(entries)


class _MegaFlashWorker(QThread):
    finished_flash = Signal(bool, str, str)

    def __init__(
        self,
        flasher: MegaFlasher,
        *,
        serial_port: str,
        custom_firmware: str = "",
        custom_kind: str = "default",
        vid: int | None = None,
        pid: int | None = None,
        description: str = "",
    ) -> None:
        super().__init__()
        self._flasher = flasher
        self._serial_port = serial_port
        self._custom_firmware = custom_firmware
        self._custom_kind = custom_kind
        self._vid = vid
        self._pid = pid
        self._description = description

    def cancel(self) -> None:
        self._flasher.request_cancel()
        self.requestInterruption()

    def _extract_recovered_port(self, message: str) -> str:
        for line in message.splitlines():
            if line.startswith("Neuer COM-Port:"):
                return line.split(":", 1)[1].strip()
            if "bereit auf COM" in line:
                parts = line.upper().split("COM")
                if len(parts) > 1:
                    digits = ""
                    for char in parts[1]:
                        if char.isdigit():
                            digits += char
                        else:
                            break
                    if digits:
                        return f"COM{digits}"
        return ""

    def run(self) -> None:
        try:
            if self.isInterruptionRequested():
                self.finished_flash.emit(False, "Flash abgebrochen.", "")
                return
            if self._custom_kind == "hex":
                hex_path = self._flasher.resolve_firmware_path(self._custom_firmware)
                if not hex_path:
                    self.finished_flash.emit(
                        False,
                        "HEX nicht gefunden — andere Datei wählen oder aus Quellcode bauen.",
                        "",
                    )
                    return
                success, message = self._flasher.flash_hex(
                    hex_path,
                    self._serial_port,
                    vid=self._vid,
                    pid=self._pid,
                    description=self._description,
                )
            else:
                custom_path = self._custom_firmware if self._custom_kind == "source" else ""
                success, message = self._flasher.flash_device(
                    self._serial_port,
                    custom_path=custom_path or str(self._flasher.default_firmware_display_path()),
                    vid=self._vid,
                    pid=self._pid,
                    description=self._description,
                )
            recovered = self._extract_recovered_port(message) if success else ""
            self.finished_flash.emit(success, message, recovered)
        except Exception as exc:
            self.finished_flash.emit(False, f"Flash-Fehler: {exc}", "")


class MegaFlashPanel(QWidget):
    def __init__(
        self,
        *,
        on_before_flash: Callable[[], None] | None = None,
        on_after_flash: Callable[[], None] | None = None,
        on_flash_end: Callable[[], None] | None = None,
        on_flash_success: Callable[[str], None] | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._on_before_flash = on_before_flash
        self._on_after_flash = on_after_flash
        self._on_flash_end = on_flash_end
        self._on_flash_success = on_flash_success
        self._flasher = MegaFlasher(project_root=Path.cwd())
        self._flash_worker: _MegaFlashWorker | None = None
        self._refresh_worker: _MegaRefreshWorker | None = None

        self._firmware_path = QLineEdit()
        from PySide6.QtWidgets import QComboBox

        self._device_combo = QComboBox()
        self._device_combo.setMinimumWidth(280)
        self._progress = QProgressBar()
        self._progress.setRange(0, 0)
        self._progress.setVisible(False)
        self._log = LogPanel()

        self._browse_btn = QPushButton()
        self._browse_btn.setObjectName("secondaryButton")
        self._browse_btn.clicked.connect(self._browse_firmware)

        self._refresh_btn = QPushButton()
        self._refresh_btn.setObjectName("secondaryButton")
        self._refresh_btn.clicked.connect(lambda: self.refresh_devices(manual=True))

        self._flash_btn = QPushButton()
        self._flash_btn.clicked.connect(self._flash_hex)

        self._build_btn = QPushButton()
        self._build_btn.clicked.connect(self._flash_build)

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
        button_row.addWidget(self._flash_btn)
        button_row.addWidget(self._build_btn)
        button_row.addWidget(self._stop_btn)
        button_row.addStretch()
        card_layout.addLayout(button_row)
        card_layout.addWidget(self._progress)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(card)
        layout.addWidget(self._log)

        self._timer = QTimer(self)
        self._timer.setInterval(30000)
        self._timer.timeout.connect(lambda: self.refresh_devices(manual=False))

        resolved = self._flasher.default_firmware_display_path()
        if resolved.is_file():
            self._firmware_path.setText(str(resolved))
            self._status_label.setText(self._flasher.firmware_status_label(resolved))
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        self._title.setText(tr("throttle.flash_title"))
        self._device_label.setText(tr("throttle.device"))
        self._browse_btn.setText(tr("flash_promicro.browse"))
        self._refresh_btn.setText(tr("flash_promicro.refresh"))
        self._flash_btn.setText(tr("throttle.flash_hex"))
        self._build_btn.setText(tr("throttle.flash_build"))
        self._stop_btn.setText(tr("flash_promicro.stop"))
        self._log.set_title(tr("throttle.flash_log"))
        self._firmware_path.setPlaceholderText(tr("throttle.firmware_placeholder"))
        if not self._device_combo.count():
            self._status_label.setText(tr("throttle.searching"))

    def on_tab_shown(self) -> None:
        if not self._timer.isActive():
            self._timer.start()
        self.refresh_devices(manual=False)

    def on_tab_hidden(self) -> None:
        self._timer.stop()

    def shutdown(self) -> None:
        self._timer.stop()
        if self._refresh_worker and self._refresh_worker.isRunning():
            self._refresh_worker.requestInterruption()
            self._refresh_worker.wait(1500)
        if self._flash_worker and self._flash_worker.isRunning():
            self._flash_worker.cancel()
            self._flash_worker.wait(3000)

    def refresh_devices(self, *, manual: bool = False) -> None:
        if self._flash_worker and self._flash_worker.isRunning():
            return
        from app.services.serial_devices import is_flash_session_active

        if is_flash_session_active():
            return
        if self._refresh_worker and self._refresh_worker.isRunning():
            return

        current = self._device_combo.currentData()
        self._status_label.setText(tr("throttle.searching"))
        self._refresh_btn.setEnabled(False)

        worker = _MegaRefreshWorker(self._flasher)
        worker.finished_refresh.connect(
            lambda entries: self._apply_refresh(entries, current, manual=manual)
        )
        worker.finished.connect(worker.deleteLater)
        self._refresh_worker = worker
        worker.start()

    def _apply_refresh(
        self,
        entries: list[tuple[str, str, str | None]],
        current: str | None,
        *,
        manual: bool = False,
    ) -> None:
        self._refresh_worker = None
        self._refresh_btn.setEnabled(True)
        self._device_combo.clear()
        self._device_combo.addItem("— COM-Port wählen —", None)

        for serial_port, description, panel in entries:
            label = serial_port
            if panel:
                label += f" — {panel}"
            elif description:
                label += f" — {description}"
            self._device_combo.addItem(label, serial_port)

        if current:
            index = self._device_combo.findData(current)
            if index >= 0:
                self._device_combo.setCurrentIndex(index)

        can_flash = bool(entries) and self._flasher.platformio_available
        self._flash_btn.setEnabled(can_flash)
        self._build_btn.setEnabled(can_flash)

        if entries:
            status = tr("throttle.found", port=entries[0][0])
            self._status_label.setText(status)
            self._status_label.setObjectName("statusOk")
        else:
            self._status_label.setText(tr("throttle.not_found"))
            self._status_label.setObjectName("statusError")
            if manual:
                self._log.append(self._flasher.missing_device_hint(), "warn")

        self._status_label.style().unpolish(self._status_label)
        self._status_label.style().polish(self._status_label)

        resolved = self._flasher.resolve_firmware_path(self._firmware_path.text().strip())
        if resolved:
            self._status_label.setText(
                f"{self._status_label.text()} — {self._flasher.firmware_status_label(resolved)}"
            )
        else:
            display = self._flasher.default_firmware_display_path()
            if display.is_file():
                self._status_label.setText(
                    f"{self._status_label.text()} — {self._flasher.firmware_status_label(display)}"
                )

    def _browse_firmware(self) -> None:
        start = self._flasher.default_firmware_display_path()
        start_dir = str(start.parent if start.parent.exists() else start)
        path, _ = QFileDialog.getOpenFileName(
            self,
            tr("throttle.browse_title"),
            start_dir if Path(start_dir).exists() else "",
            (
                "Quellcode (*.cpp *.c *.ino);;"
                "Intel HEX (*.hex);;"
                "Alle Dateien (*.*)"
            ),
        )
        if path:
            self._firmware_path.setText(path)
            self._status_label.setText(self._flasher.firmware_status_label(Path(path)))

    def _resolve_custom_firmware(self) -> tuple[str, str]:
        entered = self._firmware_path.text().strip()
        if not entered:
            return "", "default"

        entered_path = Path(entered)
        default_display = self._flasher.default_firmware_display_path()
        try:
            if entered_path.resolve() == default_display.resolve():
                return "", "default"
        except OSError:
            pass

        suffix = entered_path.suffix.lower()
        if suffix in {".cpp", ".c", ".ino"}:
            return entered, "source"
        if suffix == ".hex":
            return entered, "hex"
        return entered, "hex"

    def _flash_hex(self) -> None:
        self._start_flash()

    def _flash_build(self) -> None:
        self._start_flash()

    def _start_flash(self) -> None:
        if self._flash_worker and self._flash_worker.isRunning():
            self._log.append("Flash läuft bereits…", "warn")
            return
        serial_port = self._device_combo.currentData()
        if not serial_port:
            self._log.append("Bitte COM-Port wählen.", "warn")
            return

        device = self._flasher.find_device(serial_port)
        env = self._flasher.pio_env_for_device(
            vid=device.vid if device else None,
            pid=device.pid if device else None,
            description=device.description if device else "",
        )
        custom_firmware, custom_kind = self._resolve_custom_firmware()
        self._log.append(f"Hardware-Profil: {env}", "info")
        if custom_kind in ("default", "source"):
            self._log.append("Baue Throttle-Quellcode und flashe danach…", "info")

        self._set_busy(True)
        self._timer.stop()
        if self._on_before_flash:
            self._log.append("Trenne Fenix Connect und Serial für Flash…", "info")
            self._on_before_flash()
            QApplication.processEvents()
            time.sleep(1.5)

        worker = _MegaFlashWorker(
            self._flasher,
            serial_port=serial_port,
            custom_firmware=custom_firmware,
            custom_kind=custom_kind,
            vid=device.vid if device else None,
            pid=device.pid if device else None,
            description=device.description if device else "",
        )
        worker.finished_flash.connect(self._on_flash_finished)
        self._flash_worker = worker
        worker.start()

    def _on_flash_finished(self, success: bool, message: str, recovered_port: str) -> None:
        try:
            if success and self._on_flash_success:
                bind_port = recovered_port or str(self._device_combo.currentData() or "")
                if bind_port:
                    try:
                        self._on_flash_success(bind_port)
                    except Exception as exc:
                        self._log.append(
                            f"Flash OK, aber Port-Speicherung fehlgeschlagen: {exc}",
                            "error",
                        )
            if success and self._on_after_flash:
                self._on_after_flash()
            self._set_busy(False)
            self._timer.start()
            self._log.append(message, "ok" if success else "error")
            if success:
                if recovered_port:
                    index = self._device_combo.findData(recovered_port)
                    if index >= 0:
                        self._device_combo.setCurrentIndex(index)
                QTimer.singleShot(4000, self.refresh_devices)
        finally:
            if self._on_flash_end:
                self._on_flash_end()
            self._flash_worker = None

    def _stop_flash(self) -> None:
        if self._flash_worker and self._flash_worker.isRunning():
            self._log.append("Flash wird abgebrochen…", "warn")
            self._flash_worker.cancel()

    def _set_busy(self, busy: bool) -> None:
        self._progress.setVisible(busy)
        self._flash_btn.setDisabled(busy)
        self._build_btn.setDisabled(busy)
        self._stop_btn.setEnabled(busy)
        self._device_combo.setDisabled(busy)
