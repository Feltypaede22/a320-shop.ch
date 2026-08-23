"""Launcher-Reiter — Sim Start (MSFS, FSUIPC, Active Sky, GSX)."""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.services.sim_launcher import SIM_PROGRAMS, SimLauncher


class LauncherTab(QWidget):
    def __init__(
        self,
        launcher: SimLauncher,
        parent: QWidget | None = None,
        *,
        embedded: bool = False,
    ) -> None:
        super().__init__(parent)
        self._launcher = launcher
        self._embedded = embedded

        root = QVBoxLayout(self)
        root.setContentsMargins(0 if embedded else 28, 0 if embedded else 24, 0, 0)
        root.setSpacing(12)

        if not embedded:
            title = QLabel("Launcher")
            title.setStyleSheet("font-size: 22px; font-weight: 700;")
            root.addWidget(title)

        hint = QLabel(
            "Startet bzw. beendet MSFS 2024, FSUIPC7, Active Sky und GSX."
        )
        hint.setStyleSheet("color: #8b949e;")
        root.addWidget(hint)

        card = QFrame()
        card.setObjectName("launcherCard")
        card.setStyleSheet(
            "#launcherCard { background: #161b22; border: 1px solid #30363d;"
            " border-radius: 10px; }"
        )
        card_box = QVBoxLayout(card)
        card_box.setContentsMargins(22, 20, 22, 20)
        card_box.setSpacing(12)

        self._status_labels: dict[str, QLabel] = {}
        for prog in SIM_PROGRAMS:
            row = QLabel(f"\u25cf  {prog.label}  —  offline")
            row.setStyleSheet("color: #6e7681; font-size: 15px;")
            self._status_labels[prog.key] = row
            card_box.addWidget(row)

        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        self._start_btn = QPushButton("Start")
        self._start_btn.setMinimumHeight(38)
        self._start_btn.clicked.connect(self._on_start)
        self._stop_btn = QPushButton("Beenden")
        self._stop_btn.setMinimumHeight(38)
        self._stop_btn.clicked.connect(self._on_stop)
        buttons.addWidget(self._start_btn)
        buttons.addWidget(self._stop_btn)
        card_box.addLayout(buttons)

        root.addWidget(card)
        root.addStretch()

        self._launcher.status_changed.connect(self._on_status)
        self._on_status(self._launcher.status)

        self._timer = QTimer(self)
        self._timer.setInterval(2500)
        self._timer.timeout.connect(self._launcher.refresh_status)

    def on_tab_shown(self) -> None:
        self._launcher.refresh_status()
        self._timer.start()

    def on_tab_hidden(self) -> None:
        self._timer.stop()

    def _on_start(self) -> None:
        self._launcher.start_all()
        QTimer.singleShot(4000, self._launcher.refresh_status)
        QTimer.singleShot(10000, self._launcher.refresh_status)

    def _on_stop(self) -> None:
        self._launcher.stop_all()
        QTimer.singleShot(2000, self._launcher.refresh_status)

    def _on_status(self, status: dict) -> None:
        for key, label in self._status_labels.items():
            online = bool(status.get(key, False))
            color = "#3fb950" if online else "#6e7681"
            state = "online" if online else "offline"
            prog = next((p for p in SIM_PROGRAMS if p.key == key), None)
            name = prog.label if prog else key
            label.setText(f"\u25cf  {name}  —  {state}")
            label.setStyleSheet(f"color: {color}; font-size: 15px;")
