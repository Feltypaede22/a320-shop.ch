from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app.models.mcdu import (
    ATTR_SMALL,
    COLOR_AMBER,
    COLOR_CYAN,
    COLOR_GREEN,
    COLOR_WHITE,
    MCDU_COLS,
    MCDU_ROWS,
    MCDUFrame,
)
from app.services.mcdu_splash import DEFAULT_SPLASH_LINES, build_splash_frame
from app.services.settings_manager import SettingsManager
from app.services.winwing_hid_device import WinwingHidDevice
from app.services.winwing_mcdu import LED_ADDRESSES
from app.i18n.translator import tr
from app.ui.widgets.log_panel import LogPanel


class McduTab(QWidget):
    def __init__(
        self,
        settings: SettingsManager | None = None,
        *,
        device: WinwingHidDevice | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._settings = settings or SettingsManager()
        self._device = device or WinwingHidDevice(parent=self)
        self._device.set_splash_provider(self._splash_from_settings)
        self._status = QLabel()
        self._fenix_status = QLabel()
        self._fenix_status.setObjectName("statusWarn")
        self._status.setObjectName("statusWarn")
        self._device_combo = QComboBox()
        self._backlight_slider = self._make_slider()
        self._display_slider = self._make_slider()
        self._led_checks: dict[str, QCheckBox] = {}
        self._log = LogPanel()

        self._connect_btn = QPushButton()
        self._connect_btn.clicked.connect(self._toggle_connection)

        self._refresh_btn = QPushButton()
        self._refresh_btn.setObjectName("secondaryButton")
        self._refresh_btn.clicked.connect(self.refresh_devices)

        self._test_screen_btn = QPushButton()
        self._test_screen_btn.setObjectName("secondaryButton")
        self._test_screen_btn.clicked.connect(self._send_test_screen)

        self._clear_screen_btn = QPushButton()
        self._clear_screen_btn.setObjectName("secondaryButton")
        self._clear_screen_btn.clicked.connect(self._clear_screen)

        self._splash_label = QLabel()
        self._splash_edit = QTextEdit()
        self._splash_edit.setMaximumHeight(110)
        self._splash_edit.setPlaceholderText(tr("mcdu.splash_placeholder"))

        self._splash_color_label = QLabel()
        self._splash_color_combo = QComboBox()
        for color_key, color_value in (
            ("mcdu.color_cyan", COLOR_CYAN),
            ("mcdu.color_white", COLOR_WHITE),
            ("mcdu.color_green", COLOR_GREEN),
            ("mcdu.color_amber", COLOR_AMBER),
        ):
            self._splash_color_combo.addItem(tr(color_key), color_value)

        self._send_splash_btn = QPushButton()
        self._send_splash_btn.clicked.connect(self._send_splash_text)

        self._save_splash_btn = QPushButton()
        self._save_splash_btn.setObjectName("secondaryButton")
        self._save_splash_btn.clicked.connect(self._save_splash_text)

        self._reset_splash_btn = QPushButton()
        self._reset_splash_btn.setObjectName("secondaryButton")
        self._reset_splash_btn.clicked.connect(self._reset_splash_text)

        card = QFrame()
        card.setObjectName("card")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(18, 18, 18, 18)

        self._title = QLabel()
        self._title.setObjectName("cardTitle")
        card_layout.addWidget(self._title)
        card_layout.addWidget(self._status)
        card_layout.addWidget(self._fenix_status)

        device_row = QHBoxLayout()
        self._device_label = QLabel()
        device_row.addWidget(self._device_label)
        device_row.addWidget(self._device_combo, stretch=1)
        device_row.addWidget(self._refresh_btn)
        device_row.addWidget(self._connect_btn)
        card_layout.addLayout(device_row)

        brightness_row = QHBoxLayout()
        self._backlight_label = QLabel()
        brightness_row.addWidget(self._backlight_label)
        brightness_row.addWidget(self._backlight_slider, stretch=1)
        self._display_label = QLabel()
        brightness_row.addWidget(self._display_label)
        brightness_row.addWidget(self._display_slider, stretch=1)
        card_layout.addLayout(brightness_row)

        led_grid = QGridLayout()
        self._leds_label = QLabel()
        led_grid.addWidget(self._leds_label, 0, 0)
        column = 1
        for led_name in LED_ADDRESSES:
            checkbox = QCheckBox(led_name)
            checkbox.stateChanged.connect(
                lambda state, name=led_name: self._on_led_toggled(name, state)
            )
            self._led_checks[led_name] = checkbox
            led_grid.addWidget(checkbox, 0, column)
            column += 1
        card_layout.addLayout(led_grid)

        card_layout.addWidget(self._splash_label)
        card_layout.addWidget(self._splash_edit)

        splash_color_row = QHBoxLayout()
        splash_color_row.addWidget(self._splash_color_label)
        splash_color_row.addWidget(self._splash_color_combo)
        splash_color_row.addStretch()
        card_layout.addLayout(splash_color_row)

        splash_action_row = QHBoxLayout()
        splash_action_row.addWidget(self._send_splash_btn)
        splash_action_row.addWidget(self._save_splash_btn)
        splash_action_row.addWidget(self._reset_splash_btn)
        splash_action_row.addStretch()
        card_layout.addLayout(splash_action_row)

        action_row = QHBoxLayout()
        action_row.addWidget(self._test_screen_btn)
        action_row.addWidget(self._clear_screen_btn)
        action_row.addStretch()
        card_layout.addLayout(action_row)

        self._hint = QLabel()
        self._hint.setWordWrap(True)
        self._hint.setStyleSheet("color: #8aa0b5;")

        layout = QVBoxLayout(self)
        layout.addWidget(card)
        layout.addWidget(self._hint)
        layout.addWidget(self._log)

        self._device.debug_message.connect(self._on_debug_message)
        self._device.key_pressed.connect(self._on_keycode)
        self._device.connected_changed.connect(self._on_connected_changed)
        self._device.error_occurred.connect(self._on_error)
        self._backlight_slider.valueChanged.connect(self._on_backlight_changed)
        self._display_slider.valueChanged.connect(self._on_display_brightness_changed)

        self._load_splash_editor()
        self.retranslate_ui()
        self.refresh_devices()

    def retranslate_ui(self) -> None:
        self._title.setText(tr("mcdu.title"))
        self._device_label.setText(tr("mcdu.device"))
        self._backlight_label.setText(tr("mcdu.backlight"))
        self._display_label.setText(tr("mcdu.display"))
        self._leds_label.setText(tr("mcdu.leds"))
        self._refresh_btn.setText(tr("mcdu.refresh"))
        self._test_screen_btn.setText(tr("mcdu.test_display"))
        self._clear_screen_btn.setText(tr("mcdu.clear_display"))
        self._splash_label.setText(tr("mcdu.splash_label"))
        self._splash_color_label.setText(tr("mcdu.splash_color"))
        self._send_splash_btn.setText(tr("mcdu.send_splash"))
        self._save_splash_btn.setText(tr("mcdu.save_splash"))
        self._reset_splash_btn.setText(tr("mcdu.reset_splash"))
        self._hint.setText(tr("mcdu.hint"))
        self._log.set_title(tr("mcdu.log"))
        for index, color_key in enumerate(
            ("mcdu.color_cyan", "mcdu.color_white", "mcdu.color_green", "mcdu.color_amber")
        ):
            self._splash_color_combo.setItemText(index, tr(color_key))
        if self._device.is_connected:
            self._connect_btn.setText(tr("mcdu.disconnect"))
        else:
            self._status.setText(tr("mcdu.disconnected"))
            self._connect_btn.setText(tr("mcdu.connect"))
            self._fenix_status.setText(tr("mcdu.fenix_waiting"))

    @property
    def device(self) -> WinwingHidDevice:
        return self._device

    def set_fenix_bridge_status(self, message: str, *, ok: bool = False) -> None:
        self._fenix_status.setText(f"Fenix Display: {message}")
        self._fenix_status.setObjectName("statusOk" if ok else "statusWarn")
        self._apply_status_style(self._fenix_status)

    def shutdown(self) -> None:
        self._device.power_off()

    def refresh_devices(self) -> None:
        self._device_combo.clear()
        if not WinwingHidDevice.hid_available():
            self._device_combo.addItem("hidapi nicht installiert", None)
            self._log.append("hidapi fehlt — pip install hidapi", "warn")
            return

        devices = WinwingHidDevice.list_devices()
        if not devices:
            self._device_combo.addItem("Kein Winwing MCDU gefunden", None)
            self._log.append(
                "Kein MCDU gefunden — USB-Data-Port prüfen, dann erneut suchen.",
                "warn",
            )
            return

        for device in devices:
            self._device_combo.addItem(device.label, device.path)
        self._log.append(f"{len(devices)} Winwing MCDU gefunden.", "ok")

    def _toggle_connection(self) -> None:
        if self._device.is_connected:
            self._device.close_device()
            return

        path = self._device_combo.currentData()
        if not path:
            self._log.append("Kein HID-Gerät ausgewählt.", "warn")
            return

        try:
            self._device.open_device(device_path=path)
        except Exception as exc:
            self._log.append(f"Verbindung fehlgeschlagen: {exc}", "error")

    def _on_connected_changed(self, connected: bool, label: str) -> None:
        if connected:
            self._status.setText(f"Verbunden — {label}")
            self._status.setObjectName("statusOk")
            self._connect_btn.setText(tr("mcdu.disconnect"))
            self._log.append(f"MCDU verbunden: {label}", "ok")
            self._apply_brightness()
        else:
            self._status.setText(tr("mcdu.disconnected"))
            self._status.setObjectName("statusWarn")
            self._connect_btn.setText(tr("mcdu.connect"))
            for checkbox in self._led_checks.values():
                checkbox.blockSignals(True)
                checkbox.setChecked(False)
                checkbox.blockSignals(False)

        self._apply_status_style(self._status)

    def _on_debug_message(self, message: str) -> None:
        level = "info"
        if "KEYCODE" in message:
            level = "ok"
        self._log.append(message, level)

    def _on_keycode(self, label: str, is_pressed: bool) -> None:
        if self._device.keys_settling:
            return
        state = "DOWN" if is_pressed else "UP"
        self._log.append(f"Taste {label} {state}", "ok" if is_pressed else "info")

    def _on_error(self, message: str) -> None:
        self._log.append(message, "error")

    def _on_backlight_changed(self, value: int) -> None:
        controller = self._device.controller
        if not controller:
            return
        try:
            controller.set_backlight(value)
        except OSError as exc:
            self._log.append(f"Backlight: {exc}", "error")

    def _on_display_brightness_changed(self, value: int) -> None:
        controller = self._device.controller
        if not controller:
            return
        try:
            controller.set_display_brightness(value)
        except OSError as exc:
            self._log.append(f"Display-Helligkeit: {exc}", "error")

    def _on_led_toggled(self, led_name: str, state: int) -> None:
        controller = self._device.controller
        if not controller:
            return
        try:
            controller.set_led(led_name, state == Qt.CheckState.Checked.value)
        except (OSError, ValueError) as exc:
            self._log.append(f"LED {led_name}: {exc}", "error")

    def _apply_brightness(self) -> None:
        self._on_backlight_changed(self._backlight_slider.value())
        self._on_display_brightness_changed(self._display_slider.value())

    def _send_test_screen(self) -> None:
        controller = self._device.controller
        if not controller:
            self._log.append("MCDU nicht verbunden.", "warn")
            return

        frame = MCDUFrame.blank()
        line = "FENIX MCDU TEST OK"
        for index, char in enumerate(line):
            if index >= 24:
                break
            frame.set_char(0, index, char, color=COLOR_GREEN)
        frame.set_char(2, 0, "L", color=COLOR_CYAN, attribute=ATTR_SMALL)
        frame.set_char(12, 23, ">", color=COLOR_AMBER)

        try:
            reports = controller.update_screen(frame, force=True)
            self._log.append(
                f"Test-Display gesendet ({reports} F2-Pakete).",
                "ok",
            )
        except OSError as exc:
            self._log.append(f"Display-Update fehlgeschlagen: {exc}", "error")

    def _clear_screen(self) -> None:
        controller = self._device.controller
        if not controller:
            self._log.append("MCDU nicht verbunden.", "warn")
            return
        try:
            reports = controller.clear_screen()
            self._log.append(f"Display geleert ({reports} HID-Reports).", "ok")
        except OSError as exc:
            self._log.append(f"Display leeren fehlgeschlagen: {exc}", "error")

    def _splash_from_settings(self) -> tuple[list[str], int]:
        return self._settings.mcdu_splash_lines, self._settings.mcdu_splash_color

    def _splash_lines_from_editor(self) -> list[str]:
        lines = [
            line[:MCDU_COLS]
            for line in self._splash_edit.toPlainText().splitlines()
        ][:MCDU_ROWS]
        return [line for line in lines if line.strip()]

    def _selected_splash_color(self) -> int:
        value = self._splash_color_combo.currentData()
        return int(value) if value is not None else COLOR_CYAN

    def _load_splash_editor(self) -> None:
        self._splash_edit.setPlainText("\n".join(self._settings.mcdu_splash_lines))
        color = self._settings.mcdu_splash_color
        for index in range(self._splash_color_combo.count()):
            if self._splash_color_combo.itemData(index) == color:
                self._splash_color_combo.setCurrentIndex(index)
                break

    def _send_splash_text(self) -> None:
        controller = self._device.controller
        if not controller:
            self._log.append(tr("mcdu.not_connected"), "warn")
            return

        lines = self._splash_lines_from_editor()
        if not lines:
            self._log.append(tr("mcdu.splash_empty"), "warn")
            return

        color = self._selected_splash_color()
        try:
            frame = build_splash_frame(lines, color=color)
            reports = controller.update_screen(frame, force=True)
            self._log.append(
                tr("mcdu.splash_sent", count=reports, lines=len(lines)),
                "ok",
            )
        except OSError as exc:
            self._log.append(tr("mcdu.splash_send_failed", error=str(exc)), "error")

    def _save_splash_text(self) -> None:
        lines = self._splash_lines_from_editor()
        if not lines:
            self._log.append(tr("mcdu.splash_empty"), "warn")
            return

        color = self._selected_splash_color()
        self._settings.set_mcdu_splash_lines(lines)
        self._settings.set_mcdu_splash_color(color)
        self._log.append(tr("mcdu.splash_saved"), "ok")

    def _reset_splash_text(self) -> None:
        self._splash_edit.setPlainText("\n".join(DEFAULT_SPLASH_LINES))
        for index in range(self._splash_color_combo.count()):
            if self._splash_color_combo.itemData(index) == COLOR_CYAN:
                self._splash_color_combo.setCurrentIndex(index)
                break

    @staticmethod
    def _make_slider() -> QSlider:
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(0, 255)
        slider.setValue(180)
        return slider

    @staticmethod
    def _apply_status_style(label: QLabel) -> None:
        label.style().unpolish(label)
        label.style().polish(label)
