from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from app.i18n.translator import tr
from app.services.winwing_fcu_constants import DEFAULT_FCU_SPLASH, FCU_LED_NAMES
from app.services.winwing_fcu_device import FcuSplashText, WinwingFcuDevice
from app.ui.widgets.log_panel import LogPanel


class AutopilotTab(QWidget):
    def __init__(self, device: WinwingFcuDevice | None = None, parent=None) -> None:
        super().__init__(parent)
        self._device = device or WinwingFcuDevice(parent=self)
        self._status = QLabel()
        self._status.setObjectName("statusWarn")
        self._device_combo = QComboBox()
        self._backlight_slider = self._make_slider()
        self._display_slider = self._make_slider()
        self._led_checks: dict[int, QCheckBox] = {}
        self._log = LogPanel()

        self._speed_edit = QLineEdit(DEFAULT_FCU_SPLASH[0])
        self._heading_edit = QLineEdit(DEFAULT_FCU_SPLASH[1])
        self._alt_edit = QLineEdit(DEFAULT_FCU_SPLASH[2])
        self._vs_edit = QLineEdit(DEFAULT_FCU_SPLASH[3])

        self._connect_btn = QPushButton()
        self._connect_btn.clicked.connect(self._toggle_connection)
        self._refresh_btn = QPushButton()
        self._refresh_btn.setObjectName("secondaryButton")
        self._refresh_btn.clicked.connect(self.refresh_devices)
        self._send_splash_btn = QPushButton()
        self._send_splash_btn.clicked.connect(self._send_splash)
        self._clear_btn = QPushButton()
        self._clear_btn.setObjectName("secondaryButton")
        self._clear_btn.clicked.connect(self._clear_display)

        card = QFrame()
        card.setObjectName("card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 18, 18, 18)

        self._title = QLabel()
        self._title.setObjectName("cardTitle")
        layout.addWidget(self._title)
        layout.addWidget(self._status)
        self._efis_status = QLabel()
        self._efis_status.setWordWrap(True)
        layout.addWidget(self._efis_status)

        device_row = QHBoxLayout()
        self._device_label = QLabel()
        device_row.addWidget(self._device_label)
        device_row.addWidget(self._device_combo, stretch=1)
        device_row.addWidget(self._refresh_btn)
        device_row.addWidget(self._connect_btn)
        layout.addLayout(device_row)

        brightness_row = QHBoxLayout()
        self._backlight_label = QLabel()
        brightness_row.addWidget(self._backlight_label)
        brightness_row.addWidget(self._backlight_slider, stretch=1)
        self._display_label = QLabel()
        brightness_row.addWidget(self._display_label)
        brightness_row.addWidget(self._display_slider, stretch=1)
        layout.addLayout(brightness_row)

        splash_row = QGridLayout()
        self._splash_label = QLabel()
        splash_row.addWidget(self._splash_label, 0, 0, 1, 4)
        self._speed_label = QLabel()
        self._heading_label = QLabel()
        self._alt_label = QLabel()
        self._vs_label = QLabel()
        splash_row.addWidget(self._speed_label, 1, 0)
        splash_row.addWidget(self._speed_edit, 1, 1)
        splash_row.addWidget(self._heading_label, 1, 2)
        splash_row.addWidget(self._heading_edit, 1, 3)
        splash_row.addWidget(self._alt_label, 2, 0)
        splash_row.addWidget(self._alt_edit, 2, 1)
        splash_row.addWidget(self._vs_label, 2, 2)
        splash_row.addWidget(self._vs_edit, 2, 3)
        layout.addLayout(splash_row)

        action_row = QHBoxLayout()
        action_row.addWidget(self._send_splash_btn)
        action_row.addWidget(self._clear_btn)
        action_row.addStretch()
        layout.addLayout(action_row)

        led_grid = QGridLayout()
        self._leds_label = QLabel()
        led_grid.addWidget(self._leds_label, 0, 0)
        column = 1
        for led_id, led_name in FCU_LED_NAMES.items():
            checkbox = QCheckBox(led_name)
            checkbox.stateChanged.connect(
                lambda state, value=led_id: self._on_led_toggled(value, state)
            )
            self._led_checks[led_id] = checkbox
            led_grid.addWidget(checkbox, 0, column)
            column += 1
        layout.addLayout(led_grid)

        self._hint = QLabel()
        self._hint.setWordWrap(True)
        self._hint.setStyleSheet("color: #8aa0b5;")

        root = QVBoxLayout(self)
        root.addWidget(card)
        root.addWidget(self._hint)
        root.addWidget(self._log)

        self._device.set_splash_text(self._splash_from_fields())
        self._device.debug_message.connect(self._on_debug_message)
        self._device.button_pressed.connect(self._on_button)
        self._device.connected_changed.connect(self._on_connected_changed)
        self._device.error_occurred.connect(self._on_error)
        self._backlight_slider.valueChanged.connect(
            lambda value: self._on_brightness(0, value)
        )
        self._display_slider.valueChanged.connect(
            lambda value: self._on_brightness(1, value)
        )

        self.retranslate_ui()
        self.refresh_devices()

    @property
    def device(self) -> WinwingFcuDevice:
        return self._device

    def retranslate_ui(self) -> None:
        self._title.setText(tr("autopilot.title"))
        self._device_label.setText(tr("autopilot.device"))
        self._backlight_label.setText(tr("autopilot.backlight"))
        self._display_label.setText(tr("autopilot.display"))
        self._leds_label.setText(tr("autopilot.leds"))
        self._refresh_btn.setText(tr("autopilot.refresh"))
        self._send_splash_btn.setText(tr("autopilot.send_splash"))
        self._clear_btn.setText(tr("autopilot.clear_display"))
        self._splash_label.setText(tr("autopilot.splash_label"))
        self._speed_label.setText(tr("autopilot.field_speed"))
        self._heading_label.setText(tr("autopilot.field_heading"))
        self._alt_label.setText(tr("autopilot.field_alt"))
        self._vs_label.setText(tr("autopilot.field_vs"))
        self._hint.setText(tr("autopilot.hint"))
        self._log.set_title(tr("autopilot.log"))
        if self._device.is_connected:
            self._connect_btn.setText(tr("autopilot.disconnect"))
        else:
            self._status.setText(tr("autopilot.disconnected"))
            self._connect_btn.setText(tr("autopilot.connect"))
        self._refresh_efis_status()

    def shutdown(self) -> None:
        self._device.shutdown()

    def refresh_devices(self) -> None:
        self._device_combo.clear()
        if not WinwingFcuDevice.hid_available():
            self._device_combo.addItem(tr("autopilot.hid_missing"), None)
            return
        devices = WinwingFcuDevice.list_devices()
        if not devices:
            self._device_combo.addItem(tr("autopilot.not_found"), None)
            return
        for device in devices:
            self._device_combo.addItem(device.label, device.path)
        self._log.append(tr("autopilot.found", count=len(devices)), "ok")

    def _splash_from_fields(self) -> FcuSplashText:
        return FcuSplashText(
            speed=self._speed_edit.text()[:3].ljust(3),
            heading=self._heading_edit.text()[:3].ljust(3),
            altitude=self._alt_edit.text()[:5].ljust(5),
            vertical_speed=self._vs_edit.text()[:4].ljust(4),
        )

    def _toggle_connection(self) -> None:
        if self._device.is_connected:
            self._device.close_device()
            return
        path = self._device_combo.currentData()
        if not path:
            self._log.append(tr("autopilot.no_device"), "warn")
            return
        self._device.set_splash_text(self._splash_from_fields())
        try:
            self._device.open_device(device_path=path)
        except Exception as exc:
            self._log.append(str(exc), "error")

    def _send_splash(self) -> None:
        controller = self._device.controller
        if not controller:
            self._log.append(tr("autopilot.not_connected"), "warn")
            return
        splash = self._splash_from_fields()
        try:
            reports = controller.show_fcu_splash(
                splash.speed,
                splash.heading,
                splash.altitude,
                splash.vertical_speed,
            )
            self._log.append(tr("autopilot.splash_sent", count=reports), "ok")
        except OSError as exc:
            self._log.append(str(exc), "error")

    def _clear_display(self) -> None:
        controller = self._device.controller
        if not controller:
            self._log.append(tr("autopilot.not_connected"), "warn")
            return
        try:
            reports = controller.clear_displays()
            self._log.append(tr("autopilot.cleared", count=reports), "ok")
        except OSError as exc:
            self._log.append(str(exc), "error")

    def _on_brightness(self, led_id: int, value: int) -> None:
        controller = self._device.controller
        if not controller:
            return
        try:
            controller.set_fcu_led(led_id, value)
        except OSError as exc:
            self._log.append(str(exc), "error")

    def _on_led_toggled(self, led_id: int, state: int) -> None:
        value = self._backlight_slider.value() if state == Qt.CheckState.Checked.value else 0
        self._on_brightness(led_id, value)

    def _on_connected_changed(self, connected: bool, label: str) -> None:
        if connected:
            self._status.setText(f"{tr('autopilot.connected')} — {label}")
            self._status.setObjectName("statusOk")
            self._connect_btn.setText(tr("autopilot.disconnect"))
        else:
            self._status.setText(tr("autopilot.disconnected"))
            self._status.setObjectName("statusWarn")
            self._connect_btn.setText(tr("autopilot.connect"))
        self._status.style().unpolish(self._status)
        self._status.style().polish(self._status)
        self._refresh_efis_status()

    def _refresh_efis_status(self) -> None:
        controller = self._device.controller
        if not self._device.is_connected or controller is None:
            self._efis_status.setText(tr("autopilot.efis_via_usb"))
            self._efis_status.setStyleSheet("color: #8aa0b5;")
            return
        profile = controller.profile
        parts: list[str] = [tr("autopilot.efis_detected")]
        if profile.has_efis_l:
            parts.append(tr("efis.side_l"))
        if profile.has_efis_r:
            parts.append(tr("efis.side_r"))
        if not profile.has_efis_l and not profile.has_efis_r:
            parts.append(tr("autopilot.efis_none"))
        self._efis_status.setText(" — ".join(parts))
        self._efis_status.setStyleSheet("color: #7ec8a0;")

    def _on_debug_message(self, message: str) -> None:
        self._log.append(message, "info")

    def _on_button(self, label: str, is_pressed: bool) -> None:
        if is_pressed:
            self._log.append(f"{label} DOWN", "ok")

    def _on_error(self, message: str) -> None:
        self._log.append(message, "error")

    @staticmethod
    def _make_slider() -> QSlider:
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(0, 255)
        slider.setValue(180)
        return slider
