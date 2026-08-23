"""Einfaches PySide6-Fenster: Start/Stop + Status-Reiter (Dark Mode)."""
from __future__ import annotations

from PySide6.QtCore import QTimer
from PySide6.QtGui import QBrush, QColor, QFont
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QPushButton,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from suite_launcher.manager import SuiteManager
from suite_launcher.programs import START_GAP_S


class SuiteLauncherWindow(QMainWindow):
    def __init__(self, manager: SuiteManager) -> None:
        super().__init__()
        self._manager = manager
        self.setWindowTitle("Suite Launcher")
        self.resize(580, 520)

        tabs = QTabWidget()
        self.setCentralWidget(tabs)
        tabs.addTab(self._build_control_tab(), "Steuerung")
        tabs.addTab(self._build_status_tab(), "Status")

        self._manager.status_changed.connect(self._refresh_ui)
        self._manager.log_message.connect(self._on_log)

        self._poll = QTimer(self)
        self._poll.setInterval(2000)
        self._poll.timeout.connect(self._manager.refresh)
        self._poll.start()

        self._refresh_ui()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.raise_()
        self.activateWindow()

    def _build_control_tab(self) -> QWidget:
        page = QWidget()
        root = QVBoxLayout(page)
        root.setContentsMargins(20, 20, 20, 20)
        root.setSpacing(14)

        title = QLabel("Suite Launcher")
        title.setFont(QFont("", 18, QFont.Weight.Bold))
        root.addWidget(title)

        hint = QLabel(
            f"Erkennt MSFS, startet dann Active Sky, FS Live Chatter, "
            f"Crew Announcement, Panel Hub, IVAO und vATIS "
            f"im {START_GAP_S:.0f}s-Takt."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #8b949e;")
        root.addWidget(hint)

        self._msfs_label = QLabel("MSFS: …")
        self._msfs_label.setFont(QFont("", 12, QFont.Weight.DemiBold))
        root.addWidget(self._msfs_label)

        self._busy_label = QLabel("")
        self._busy_label.setStyleSheet("color: #8b949e;")
        root.addWidget(self._busy_label)

        row = QHBoxLayout()
        self._start_btn = QPushButton("Start")
        self._start_btn.setObjectName("startBtn")
        self._start_btn.setMinimumHeight(40)
        self._start_btn.clicked.connect(self._on_start)
        self._stop_btn = QPushButton("Beenden")
        self._stop_btn.setObjectName("stopBtn")
        self._stop_btn.setMinimumHeight(40)
        self._stop_btn.clicked.connect(self._on_stop)
        row.addWidget(self._start_btn)
        row.addWidget(self._stop_btn)
        root.addLayout(row)

        root.addWidget(QLabel("Log"))
        self._log = QTextEdit()
        self._log.setReadOnly(True)
        self._log.setMaximumHeight(200)
        root.addWidget(self._log)

        root.addStretch()
        return page

    def _build_status_tab(self) -> QWidget:
        page = QWidget()
        root = QVBoxLayout(page)
        root.setContentsMargins(20, 20, 20, 20)
        root.setSpacing(10)

        root.addWidget(QLabel("Gestartete / erkannte Programme"))

        self._status_list = QListWidget()
        root.addWidget(self._status_list)

        refresh_btn = QPushButton("Aktualisieren")
        refresh_btn.clicked.connect(self._manager.refresh)
        root.addWidget(refresh_btn)
        return page

    def _on_start(self) -> None:
        self._append_log("Start angefordert …", "info")
        self._manager.start_all()
        self._refresh_buttons()

    def _on_stop(self) -> None:
        self._append_log("Beenden angefordert …", "info")
        self._manager.stop_all()
        self._refresh_buttons()

    def _on_log(self, text: str, level: str) -> None:
        self._append_log(text, level)
        self._refresh_buttons()

    def _append_log(self, text: str, level: str) -> None:
        colors = {
            "ok": "#3fb950",
            "error": "#f85149",
            "warn": "#d29922",
            "info": "#8b949e",
        }
        color = colors.get(level, "#e6edf3")
        self._log.append(f'<span style="color:{color}">{text}</span>')

    def _refresh_ui(self) -> None:
        if self._manager.msfs_running:
            self._msfs_label.setText("MSFS: erkannt")
            self._msfs_label.setStyleSheet("color: #3fb950;")
        else:
            self._msfs_label.setText("MSFS: nicht erkannt")
            self._msfs_label.setStyleSheet("color: #f85149;")

        self._status_list.clear()
        for st in self._manager.states:
            if st.running:
                state = "läuft"
                color = "#3fb950"
            elif st.last_action == "gestartet":
                state = "gestartet"
                color = "#3fb950"
            elif not st.launchable:
                state = "nicht gefunden"
                color = "#d29922"
            else:
                state = "gestoppt"
                color = "#8b949e"

            detail = st.last_action
            if st.pid:
                detail = f"{detail} · PID {st.pid}"
            if st.exe_path:
                detail = f"{detail}\n{st.exe_path}"

            item = QListWidgetItem(f"●  {st.label}  —  {state}\n    {detail}")
            item.setForeground(QBrush(QColor(color)))
            self._status_list.addItem(item)

        self._refresh_buttons()

    def _refresh_buttons(self) -> None:
        busy = self._manager.is_busy
        self._start_btn.setEnabled(not busy)
        self._stop_btn.setEnabled(True)
        self._busy_label.setText("Bitte warten …" if busy else "")
