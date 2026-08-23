"""Tab 3: CAMERA / RTSP – Live-Stream mit Reconnect."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

import config
from gui.widgets.camera_widget import CameraPreviewWidget


class CameraTab(QWidget):
    reconnect_clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.camera: Optional[CameraPreviewWidget] = None
        self._build()

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(8)

        head = QHBoxLayout()
        title = QLabel("CAMERA / RTSP")
        title.setObjectName("Brand")
        title.setStyleSheet("font-size: 18px;")
        self.btn_reconnect = QPushButton("REFRESH / RECONNECT")
        self.btn_reconnect.setObjectName("BtnToggle")
        self.btn_reconnect.setMinimumHeight(42)
        self.btn_reconnect.clicked.connect(self._on_reconnect)
        if config.HIDE_CURSOR:
            self.btn_reconnect.setCursor(Qt.BlankCursor)
        head.addWidget(title, 1)
        head.addWidget(self.btn_reconnect, 0)
        root.addLayout(head)

        self.banner = QLabel("CAM OFFLINE")
        self.banner.setObjectName("CamOfflineBanner")
        self.banner.setAlignment(Qt.AlignCenter)
        self.banner.setMinimumHeight(36)
        root.addWidget(self.banner)

        url_hint = QLabel(
            config.CAMERA_RTSP_URL if config.CAMERA_ENABLED else "Kamera deaktiviert"
        )
        url_hint.setObjectName("Subtitle")
        url_hint.setWordWrap(True)
        root.addWidget(url_hint)

        panel = QFrame()
        panel.setObjectName("ControlPanel")
        pl = QVBoxLayout(panel)
        pl.setContentsMargins(8, 8, 8, 8)

        self.footer = QLabel("Bereit")
        self.footer.setObjectName("Footer")

        if config.camera_url_ready():
            self.camera = CameraPreviewWidget(
                config.CAMERA_RTSP_URL,
                preview_height=240,
            )
            self.camera.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
            pl.addWidget(self.camera, 1)
            root.addWidget(panel, 1)
            root.addWidget(self.footer)
            self.set_banner_offline(False, "CAM READY")
        else:
            offline = QLabel("CAM OFFLINE\nRTSP-URL in config.py setzen")
            offline.setObjectName("CamOfflineBanner")
            offline.setAlignment(Qt.AlignCenter)
            offline.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
            offline.setMinimumHeight(160)
            pl.addWidget(offline, 1)
            root.addWidget(panel, 1)
            root.addWidget(self.footer)
            self.set_banner_offline(True, "CAM OFFLINE — URL nicht konfiguriert")

    def _on_reconnect(self) -> None:
        self.reconnect_clicked.emit()
        self.reconnect()

    def reconnect(self) -> None:
        if self.camera is None:
            self.set_banner_offline(True, "CAM OFFLINE — URL nicht konfiguriert")
            return
        self.footer.setText("Reconnect…")
        self.camera.stop()
        self.camera.start()
        self.set_banner_offline(False, "CAM RECONNECTING…")

    def start_camera(self) -> None:
        if self.camera is not None:
            self.camera.start()
            self.set_banner_offline(False, "CAM STARTING…")

    def stop_camera(self) -> None:
        if self.camera is not None:
            self.camera.stop()
            self.set_banner_offline(True, "CAM OFFLINE")

    def set_banner_offline(self, offline: bool, message: str = "CAM OFFLINE") -> None:
        self.banner.setText(message)
        self.banner.setObjectName("CamOfflineBanner" if offline else "CamLiveBanner")
        self.banner.style().unpolish(self.banner)
        self.banner.style().polish(self.banner)
        if hasattr(self, "footer") and self.footer is not None:
            self.footer.setText(message)
