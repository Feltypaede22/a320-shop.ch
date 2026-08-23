from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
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
from app.services.winwing_fcu_constants import EFIS_LED_OFFSETS
from app.services.winwing_fcu_device import WinwingFcuDevice
from app.ui.widgets.log_panel import LogPanel


class EfisTab(QWidget):
    def __init__(self, device: WinwingFcuDevice, parent=None) -> None:
        super().__init__(parent)
        self._device = device
        self._status = QLabel()
        self._status.setObjectName("statusWarn")
        self._log = LogPanel()

        self._left_baro = QLineEdit("1013")
        self._right_baro = QLineEdit("1013")
        self._left_backlight = self._make_slider()
        self._right_backlight = self._make_slider()
        self._left_display = self._make_slider()
        self._right_display = self._make_slider()
        self._left_led_checks: dict[int, QCheckBox] = {}
        self._right_led_checks: dict[int, QCheckBox] = {}

        self._send_left_btn = QPushButton()
        self._send_left_btn.clicked.connect(lambda: self._send_baro("L"))
        self._send_right_btn = QPushButton()
        self._send_right_btn.clicked.connect(lambda: self._send_baro("R"))
        self._refresh_btn = QPushButton()
        self._refresh_btn.setObjectName("secondaryButton")
        self._refresh_btn.clicked.connect(self._refresh_status)

        card = QFrame()
        card.setObjectName("card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 18, 18, 18)

        self._title = QLabel()
        self._title.setObjectName("cardTitle")
        layout.addWidget(self._title)
        layout.addWidget(self._status)

        top_row = QHBoxLayout()
        top_row.addWidget(self._refresh_btn)
        top_row.addStretch()
        layout.addLayout(top_row)

        self._left_group = QFrame()
        left_layout = QVBoxLayout(self._left_group)
        self._left_title = QLabel()
        self._left_title.setObjectName("cardTitle")
        left_layout.addWidget(self._left_title)
        left_baro_row = QHBoxLayout()
        self._left_baro_label = QLabel()
        left_baro_row.addWidget(self._left_baro_label)
        left_baro_row.addWidget(self._left_baro, stretch=1)
        left_baro_row.addWidget(self._send_left_btn)
        left_layout.addLayout(left_baro_row)
        left_brightness = QHBoxLayout()
        self._left_backlight_label = QLabel()
        left_brightness.addWidget(self._left_backlight_label)
        left_brightness.addWidget(self._left_backlight, stretch=1)
        self._left_display_label = QLabel()
        left_brightness.addWidget(self._left_display_label)
        left_brightness.addWidget(self._left_display, stretch=1)
        left_layout.addLayout(left_brightness)
        left_led_grid = QGridLayout()
        column = 0
        for led_id, led_name in EFIS_LED_OFFSETS["L"].items():
            checkbox = QCheckBox(led_name)
            checkbox.stateChanged.connect(
                lambda state, value=led_id: self._on_led_toggled("L", value, state)
            )
            self._left_led_checks[led_id] = checkbox
            left_led_grid.addWidget(checkbox, 0, column)
            column += 1
        left_layout.addLayout(left_led_grid)

        self._right_group = QFrame()
        right_layout = QVBoxLayout(self._right_group)
        self._right_title = QLabel()
        self._right_title.setObjectName("cardTitle")
        right_layout.addWidget(self._right_title)
        right_baro_row = QHBoxLayout()
        self._right_baro_label = QLabel()
        right_baro_row.addWidget(self._right_baro_label)
        right_baro_row.addWidget(self._right_baro, stretch=1)
        right_baro_row.addWidget(self._send_right_btn)
        right_layout.addLayout(right_baro_row)
        right_brightness = QHBoxLayout()
        self._right_backlight_label = QLabel()
        right_brightness.addWidget(self._right_backlight_label)
        right_brightness.addWidget(self._right_backlight, stretch=1)
        self._right_display_label = QLabel()
        right_brightness.addWidget(self._right_display_label)
        right_brightness.addWidget(self._right_display, stretch=1)
        right_layout.addLayout(right_brightness)
        right_led_grid = QGridLayout()
        column = 0
        for led_id, led_name in EFIS_LED_OFFSETS["R"].items():
            checkbox = QCheckBox(led_name)
            checkbox.stateChanged.connect(
                lambda state, value=led_id: self._on_led_toggled("R", value, state)
            )
            self._right_led_checks[led_id] = checkbox
            right_led_grid.addWidget(checkbox, 0, column)
            column += 1
        right_layout.addLayout(right_led_grid)

        sides = QHBoxLayout()
        sides.addWidget(self._left_group, stretch=1)
        sides.addWidget(self._right_group, stretch=1)
        layout.addLayout(sides)

        self._hint = QLabel()
        self._hint.setWordWrap(True)
        self._hint.setStyleSheet("color: #8aa0b5;")

        root = QVBoxLayout(self)
        root.addWidget(card)
        root.addWidget(self._hint)
        root.addWidget(self._log)

        self._device.connected_changed.connect(self._refresh_status)
        self._device.debug_message.connect(lambda msg: self._log.append(msg, "info"))
        self._device.error_occurred.connect(lambda msg: self._log.append(msg, "error"))
        self._left_backlight.valueChanged.connect(
            lambda value: self._on_brightness("L", 0, value)
        )
        self._left_display.valueChanged.connect(
            lambda value: self._on_brightness("L", 1, value)
        )
        self._right_backlight.valueChanged.connect(
            lambda value: self._on_brightness("R", 0, value)
        )
        self._right_display.valueChanged.connect(
            lambda value: self._on_brightness("R", 1, value)
        )

        self.retranslate_ui()
        self._refresh_status()

    def retranslate_ui(self) -> None:
        self._title.setText(tr("efis.title"))
        self._left_title.setText(tr("efis.left"))
        self._right_title.setText(tr("efis.right"))
        self._left_baro_label.setText(tr("efis.baro"))
        self._right_baro_label.setText(tr("efis.baro"))
        self._left_backlight_label.setText(tr("efis.backlight"))
        self._right_backlight_label.setText(tr("efis.backlight"))
        self._left_display_label.setText(tr("efis.display"))
        self._right_display_label.setText(tr("efis.display"))
        self._send_left_btn.setText(tr("efis.send_display"))
        self._send_right_btn.setText(tr("efis.send_display"))
        self._refresh_btn.setText(tr("efis.refresh"))
        self._hint.setText(tr("efis.hint"))
        self._log.set_title(tr("efis.log"))
        self._refresh_status()

    def _refresh_status(self, *_args) -> None:
        controller = self._device.controller
        if not self._device.is_connected or controller is None:
            self._status.setText(tr("efis.via_autopilot"))
            self._status.setObjectName("statusWarn")
            self._left_group.setEnabled(False)
            self._right_group.setEnabled(False)
        else:
            profile = controller.profile
            parts = [tr("efis.via_autopilot_connected")]
            if profile.has_efis_l:
                parts.append(tr("efis.side_l"))
            if profile.has_efis_r:
                parts.append(tr("efis.side_r"))
            if not profile.has_efis_l and not profile.has_efis_r:
                parts.append(tr("efis.none_detected"))
            self._status.setText(" — ".join(parts))
            self._status.setObjectName("statusOk")
            self._left_group.setEnabled(profile.has_efis_l)
            self._right_group.setEnabled(profile.has_efis_r)
        self._status.style().unpolish(self._status)
        self._status.style().polish(self._status)

    def _send_baro(self, side: str) -> None:
        controller = self._device.controller
        if not controller:
            self._log.append(tr("efis.not_connected"), "warn")
            return
        text = self._left_baro.text() if side == "L" else self._right_baro.text()
        try:
            reports = controller.set_efis_lcd(side, text)
            self._log.append(tr("efis.sent", side=side, count=reports), "ok")
        except OSError as exc:
            self._log.append(str(exc), "error")

    def _on_brightness(self, side: str, led_id: int, value: int) -> None:
        controller = self._device.controller
        if not controller:
            return
        try:
            controller.set_efis_led(side, led_id, value)
        except OSError as exc:
            self._log.append(str(exc), "error")

    def _on_led_toggled(self, side: str, led_id: int, state: int) -> None:
        slider = self._left_backlight if side == "L" else self._right_backlight
        value = slider.value() if state == Qt.CheckState.Checked.value else 0
        self._on_brightness(side, led_id, value)

    @staticmethod
    def _make_slider() -> QSlider:
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(0, 255)
        slider.setValue(180)
        return slider
