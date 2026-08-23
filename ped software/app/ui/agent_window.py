"""Minimales Fenster für den Panel-Agent (Hardware-PC)."""

from __future__ import annotations

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QLabel,
    QMainWindow,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.i18n.translator import Translator, tr
from app.services.distributed.agent_service import PanelAgentService
from app.services.pcb_manager import PcbManager
from app.services.settings_manager import SettingsManager
from app.ui.dialogs.network_dialog import NetworkDialog


class AgentWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self._settings = SettingsManager()
        self._pcb_manager = PcbManager()
        self._agent = PanelAgentService(self._settings)
        self._agent.set_status_callback(self._on_status)

        self._title = QLabel()
        self._title.setObjectName("cardTitle")
        self._status = QLabel()
        self._status.setWordWrap(True)
        self._settings_btn = QPushButton()
        self._settings_btn.clicked.connect(self._open_network)
        self._refresh_btn = QPushButton()
        self._refresh_btn.clicked.connect(self._refresh_boards)
        self._start_btn = QPushButton()
        self._start_btn.clicked.connect(self._start_agent)
        self._stop_btn = QPushButton()
        self._stop_btn.clicked.connect(self._stop_agent)

        body = QWidget()
        layout = QVBoxLayout(body)
        layout.addWidget(self._title)
        layout.addWidget(self._status)
        layout.addWidget(self._settings_btn)
        layout.addWidget(self._refresh_btn)
        layout.addWidget(self._start_btn)
        layout.addWidget(self._stop_btn)
        layout.addStretch()
        self.setCentralWidget(body)
        self.resize(520, 320)

        Translator.instance().language_changed.connect(self.retranslate_ui)
        self.retranslate_ui()
        QTimer.singleShot(800, self._refresh_boards)

    def retranslate_ui(self) -> None:
        self.setWindowTitle(tr("agent.title"))
        self._title.setText(tr("agent.title"))
        self._settings_btn.setText(tr("nav.network"))
        self._refresh_btn.setText(tr("pcbs.refresh"))
        self._start_btn.setText(tr("pcbs.start"))
        self._stop_btn.setText(tr("pcbs.stop"))

    def _on_status(self, message: str) -> None:
        self._status.setText(message)

    def _open_network(self) -> None:
        dialog = NetworkDialog(self._settings, parent=self)
        dialog.exec()

    def _refresh_boards(self) -> None:
        self._status.setText(tr("agent.scanning"))
        self._pcb_manager.request_refresh(auto_identify=False)

    def _start_agent(self) -> None:
        modules = self._settings.distributed_agent_modules
        if not modules:
            self._status.setText(tr("agent.no_modules"))
            return
        host = self._settings.distributed_master_host
        self._status.setText(tr("agent.connecting", host=host))
        self._agent.stop()
        self._agent = PanelAgentService(self._settings)
        self._agent.set_status_callback(self._on_status)
        self._agent.start(self._pcb_manager.boards)

    def _stop_agent(self) -> None:
        self._agent.stop()
        self._status.setText(tr("agent.stopped"))

    def closeEvent(self, event) -> None:
        self._agent.stop()
        self._pcb_manager.flush_pending_save()
        super().closeEvent(event)


def run_agent_app() -> int:
    import sys

    from PySide6.QtWidgets import QApplication

    from app.services.wasm_interface_service import shutdown_wasm_interface

    app = QApplication(sys.argv)
    app.setApplicationName("Fenix Panel Agent")
    app.setOrganizationName("FenixOverhead")
    app.aboutToQuit.connect(shutdown_wasm_interface)

    settings = SettingsManager()
    Translator.instance().set_language(settings.language)

    window = AgentWindow()
    window.show()
    return app.exec()
