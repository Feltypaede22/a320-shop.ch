"""Multi-PC Master/Agent Verbindungsstatus."""

from __future__ import annotations

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QFrame, QLabel, QVBoxLayout, QWidget

from app.i18n.translator import tr
from app.services.fenix_bridge import FenixBridge
from app.services.settings_manager import SettingsManager


class DistributedStatusWidget(QFrame):
    def __init__(
        self,
        settings: SettingsManager,
        fenix_bridge: FenixBridge | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("card")
        self._settings = settings
        self._fenix_bridge = fenix_bridge

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(6)

        self._title = QLabel()
        self._title.setStyleSheet("font-weight: 700;")
        layout.addWidget(self._title)

        self._mode = QLabel()
        self._mode.setWordWrap(True)
        layout.addWidget(self._mode)

        self._status = QLabel()
        self._status.setWordWrap(True)
        self._status.setStyleSheet("color: #8b949e;")
        layout.addWidget(self._status)

        self._agents = QLabel()
        self._agents.setWordWrap(True)
        layout.addWidget(self._agents)

        self._timer = QTimer(self)
        self._timer.setInterval(2500)
        self._timer.timeout.connect(self.refresh)

        self.retranslate_ui()
        self.refresh()

    def set_fenix_bridge(self, bridge: FenixBridge) -> None:
        self._fenix_bridge = bridge

    def start_polling(self) -> None:
        self._timer.start()

    def stop_polling(self) -> None:
        self._timer.stop()

    def retranslate_ui(self) -> None:
        self._title.setText(tr("distributed_status.title"))
        self.refresh()

    def refresh(self) -> None:
        mode = self._settings.distributed_mode
        if mode == "standalone":
            self._mode.setText(tr("distributed_status.mode_standalone"))
            self._status.setText(tr("distributed_status.standalone_hint"))
            self._agents.hide()
            return

        if mode == "master":
            self._mode.setText(tr("distributed_status.mode_master"))
            port = self._settings.distributed_master_port
            remote = self._settings.distributed_remote_modules
            self._status.setText(
                tr(
                    "distributed_status.master_listening",
                    port=port,
                    modules=", ".join(remote) if remote else "—",
                )
            )
            snap = None
            if self._fenix_bridge is not None:
                snap = self._fenix_bridge.distributed_status_snapshot()
            if snap and snap.get("running"):
                agents = snap.get("agents") or []
                if agents:
                    lines = []
                    for agent in agents:
                        lines.append(
                            tr(
                                "distributed_status.agent_line",
                                name=agent.get("agent_id", "?"),
                                modules=", ".join(agent.get("modules") or []),
                            )
                        )
                    self._agents.setText("\n".join(lines))
                    self._agents.setStyleSheet("color: #3fb950;")
                else:
                    self._agents.setText(tr("distributed_status.no_agents"))
                    self._agents.setStyleSheet("color: #f0ad4e;")
                self._agents.show()
            else:
                self._agents.setText(tr("distributed_status.hub_stopped"))
                self._agents.setStyleSheet("color: #8b949e;")
                self._agents.show()
            return

        self._mode.setText(tr("distributed_status.mode_agent_hint"))
        self._status.setText(tr("distributed_status.agent_separate_app"))
        self._agents.hide()
