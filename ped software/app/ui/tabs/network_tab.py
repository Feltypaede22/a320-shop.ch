"""Sidebar-Reiter Network — Multi-PC (Master / Agent / Einzel-PC)."""

from __future__ import annotations

from PySide6.QtWidgets import QFrame, QLabel, QScrollArea, QVBoxLayout, QWidget

from app.i18n.translator import tr
from app.services.fenix_bridge import FenixBridge
from app.services.pcb_manager import PcbManager
from app.services.settings_manager import SettingsManager
from app.ui.widgets.distributed_status_widget import DistributedStatusWidget
from app.ui.widgets.network_settings_widget import NetworkSettingsWidget
from app.ui.widgets.usb_hardware_widget import UsbHardwareWidget


class NetworkTab(QWidget):
    def __init__(
        self,
        settings: SettingsManager,
        pcb_manager: PcbManager,
        fenix_bridge: FenixBridge | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._settings = settings
        self._pcb_manager = pcb_manager
        self._fenix_bridge = fenix_bridge

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)

        content = QWidget()
        root = QVBoxLayout(content)
        root.setContentsMargins(28, 24, 28, 24)
        root.setSpacing(16)

        self._title = QLabel()
        self._title.setStyleSheet("font-size: 22px; font-weight: 700;")
        root.addWidget(self._title)

        self._subtitle = QLabel()
        self._subtitle.setWordWrap(True)
        self._subtitle.setStyleSheet("color: #8b949e;")
        root.addWidget(self._subtitle)

        self._panel = NetworkSettingsWidget(settings, parent=content)
        root.addWidget(self._panel)

        self._distributed = DistributedStatusWidget(
            settings,
            fenix_bridge=fenix_bridge,
            parent=content,
        )
        root.addWidget(self._distributed)

        self._usb_hw = UsbHardwareWidget(settings, pcb_manager, parent=content)
        root.addWidget(self._usb_hw, stretch=1)

        scroll.setWidget(content)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)

        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        self._title.setText(tr("nav.network"))
        self._subtitle.setText(tr("network.subtitle"))
        self._panel.retranslate_ui()
        self._distributed.retranslate_ui()
        self._usb_hw.retranslate_ui()

    def set_fenix_bridge(self, bridge: FenixBridge) -> None:
        self._fenix_bridge = bridge
        self._distributed.set_fenix_bridge(bridge)

    def on_tab_shown(self) -> None:
        self._panel.load_values()
        self._usb_hw.refresh()
        self._distributed.start_polling()
        self._distributed.refresh()

    def on_tab_hidden(self) -> None:
        self._distributed.stop_polling()
