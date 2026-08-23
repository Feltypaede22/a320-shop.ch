"""ATC Commands tab."""
from __future__ import annotations

from datetime import datetime

from PySide6.QtWidgets import QGridLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget


class AtcCommandsTab(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)

        self._title = QLabel("ATC Commands")
        self._title.setObjectName("cardTitle")
        self._title.setStyleSheet("font-size: 16px; font-weight: bold; color: #e0e8f0;")

        self._hint = QLabel(
            "Schnell-Kommandos für Standard-ATC-Calls. Diese Version loggt den Ablauf direkt."
        )
        self._hint.setWordWrap(True)
        self._hint.setStyleSheet("font-size: 12px; color: #8fb3d9;")

        self._log = QPlainTextEdit()
        self._log.setReadOnly(True)
        self._log.setMaximumBlockCount(600)
        self._log.setStyleSheet(
            "QPlainTextEdit {"
            "  background: #0d1721;"
            "  color: #ccd9e8;"
            "  font-family: 'Consolas', 'Courier New', monospace;"
            "  font-size: 11px;"
            "  border: 1px solid #1e3a52;"
            "  border-radius: 4px;"
            "  padding: 4px;"
            "}"
        )

        self._btns = {
            "pushback": QPushButton("Pushback anfordern"),
            "taxi": QPushButton("Taxi anfordern"),
            "lineup": QPushButton("Line-up anfordern"),
            "takeoff": QPushButton("Takeoff anfordern"),
            "approach": QPushButton("Approach anfordern"),
            "landing": QPushButton("Landing Clearance"),
        }
        self._btns["pushback"].clicked.connect(lambda: self._emit("ATC: Pushback angefordert"))
        self._btns["taxi"].clicked.connect(lambda: self._emit("ATC: Taxi angefordert"))
        self._btns["lineup"].clicked.connect(lambda: self._emit("ATC: Line-up angefordert"))
        self._btns["takeoff"].clicked.connect(lambda: self._emit("ATC: Takeoff angefordert"))
        self._btns["approach"].clicked.connect(lambda: self._emit("ATC: Approach angefordert"))
        self._btns["landing"].clicked.connect(lambda: self._emit("ATC: Landing Clearance angefordert"))

        cmds = QGridLayout()
        cmds.setContentsMargins(0, 0, 0, 0)
        cmds.setHorizontalSpacing(8)
        cmds.setVerticalSpacing(8)
        cmds.addWidget(self._btns["pushback"], 0, 0)
        cmds.addWidget(self._btns["taxi"], 0, 1)
        cmds.addWidget(self._btns["lineup"], 1, 0)
        cmds.addWidget(self._btns["takeoff"], 1, 1)
        cmds.addWidget(self._btns["approach"], 2, 0)
        cmds.addWidget(self._btns["landing"], 2, 1)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)
        layout.addWidget(self._title)
        layout.addWidget(self._hint)
        layout.addLayout(cmds)
        layout.addWidget(self._log, 1)

        self._emit("ATC Commands bereit.")

    def _emit(self, text: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        self._log.appendPlainText(f"[{ts}] {text}")
        bar = self._log.verticalScrollBar()
        bar.setValue(bar.maximum())

