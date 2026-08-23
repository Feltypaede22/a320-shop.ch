"""Gedimmtes Tür-Infoboard (Idle / Screen-Saver) inkl. Kamera-Vorschau."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

import config
from gui.widgets.camera_widget import CameraPreviewWidget
from gui.widgets.status import LedIndicator


class DoorScreensaver(QWidget):
    """Vollflächiges Idle-Board – Touch weckt das Control-Panel."""

    wake_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("DoorSaver")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.camera: Optional[CameraPreviewWidget] = None
        self._build()

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 14)
        layout.setSpacing(8)

        phase_caption = QLabel("FLUG-STATUS")
        phase_caption.setObjectName("SaverCaption")
        phase_caption.setAlignment(Qt.AlignCenter)

        self.status = QLabel("COCKPIT STANDBY / READY")
        self.status.setObjectName("SaverStatusStandby")
        self.status.setAlignment(Qt.AlignCenter)

        # Uhr + Kamera nebeneinander (kompakt für 600px Höhe)
        mid = QHBoxLayout()
        mid.setSpacing(16)

        clock_col = QVBoxLayout()
        clock_col.setSpacing(4)
        self.clock_local = QLabel("00:00:00")
        self.clock_local.setObjectName("SaverClock")
        self.clock_local.setAlignment(Qt.AlignCenter)
        self.clock_local.setStyleSheet("font-size: 56px;")
        self.clock_zulu = QLabel("00:00:00 Z")
        self.clock_zulu.setObjectName("SaverZulu")
        self.clock_zulu.setAlignment(Qt.AlignCenter)
        self.clock_zulu.setStyleSheet("font-size: 22px;")

        led_row = QFrame()
        led_l = QVBoxLayout(led_row)
        led_l.setAlignment(Qt.AlignCenter)
        self.led = LedIndicator(size=24)
        led_l.addWidget(self.led, 0, Qt.AlignCenter)
        self.led_caption = QLabel("READY")
        self.led_caption.setObjectName("SaverCaption")
        self.led_caption.setAlignment(Qt.AlignCenter)
        led_l.addWidget(self.led_caption)

        clock_col.addWidget(self.clock_local)
        clock_col.addWidget(self.clock_zulu)
        clock_col.addWidget(led_row)

        cam_col = QVBoxLayout()
        cam_cap = QLabel("DOOR CAM")
        cam_cap.setObjectName("SaverCaption")
        cam_cap.setAlignment(Qt.AlignCenter)
        cam_col.addWidget(cam_cap)

        if config.camera_url_ready():
            self.camera = CameraPreviewWidget(
                config.CAMERA_RTSP_URL,
                preview_height=150,
            )
            cam_col.addWidget(self.camera)
        else:
            offline = QLabel("CAM OFFLINE")
            offline.setObjectName("CameraView")
            offline.setAlignment(Qt.AlignCenter)
            offline.setFixedHeight(150)
            cam_col.addWidget(offline)

        mid.addLayout(clock_col, 3)
        mid.addLayout(cam_col, 2)

        metar_caption = QLabel("METAR / WETTER")
        metar_caption.setObjectName("SaverCaption")
        metar_caption.setAlignment(Qt.AlignCenter)
        self.metar = QLabel("METAR —")
        self.metar.setObjectName("SaverMetar")
        self.metar.setAlignment(Qt.AlignCenter)
        self.metar.setWordWrap(True)

        hint = QLabel("TOUCH TO UNLOCK CONTROLS")
        hint.setObjectName("SaverHint")
        hint.setAlignment(Qt.AlignCenter)

        layout.addWidget(phase_caption)
        layout.addWidget(self.status)
        layout.addSpacing(6)
        layout.addLayout(mid, 1)
        layout.addWidget(metar_caption)
        layout.addWidget(self.metar)
        layout.addWidget(hint)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self.wake_requested.emit()
        event.accept()

    def start_camera(self) -> None:
        if self.camera is not None:
            self.camera.start()

    def stop_camera(self) -> None:
        if self.camera is not None:
            self.camera.stop()

    def update_clock(self) -> None:
        local = datetime.now().astimezone()
        utc = datetime.now(timezone.utc)
        self.clock_local.setText(local.strftime("%H:%M:%S"))
        self.clock_zulu.setText(utc.strftime("%H:%M:%S  Z / UTC"))

    def set_door_mode(self, flight_active: bool) -> None:
        if flight_active:
            self.status.setText("FLIGHT IN PROGRESS — DO NOT DISTURB")
            self.status.setObjectName("SaverStatusFlight")
            self.led.set_kind("off")
            self.led_caption.setText("DO NOT DISTURB")
        else:
            self.status.setText("COCKPIT STANDBY / READY")
            self.status.setObjectName("SaverStatusStandby")
            self.led.set_kind("on")
            self.led_caption.setText("READY")
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)

    def set_metar(self, text: str) -> None:
        self.metar.setText(text or "METAR —")
