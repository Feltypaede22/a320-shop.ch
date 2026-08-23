from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QPlainTextEdit, QVBoxLayout, QWidget, QLabel


class LogPanel(QWidget):
    message_appended = Signal(str, str)

    def __init__(self, title: str = "Protokoll", parent=None) -> None:
        super().__init__(parent)
        self._title = QLabel(title)
        self._title.setObjectName("cardTitle")
        self._title.setStyleSheet("background: transparent;")
        self._log = QPlainTextEdit()
        self._log.setReadOnly(True)
        self._log.setMinimumHeight(160)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._title)
        layout.addWidget(self._log)

    def set_title(self, title: str) -> None:
        self._title.setText(title)

    def append(self, message: str, level: str = "info") -> None:
        timestamp = datetime.now().strftime("%H:%M:%S")
        prefix = {
            "info": "INFO",
            "ok": " OK ",
            "warn": "WARN",
            "error": "ERR ",
        }.get(level, "INFO")
        self._log.appendPlainText(f"[{timestamp}] {prefix}  {message}")
        self._log.verticalScrollBar().setValue(self._log.verticalScrollBar().maximum())
        self.message_appended.emit(message, level)

    def clear(self) -> None:
        self._log.clear()
