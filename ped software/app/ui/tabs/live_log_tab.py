"""Tab: Live Dialog — Echtzeit-Protokoll aller Bridge-Nachrichten."""
from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from PySide6.QtCore import QTimer, Slot
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from app.i18n.translator import tr
if TYPE_CHECKING:
    from app.services.settings_manager import SettingsManager

_LEVEL_LABELS = {
    "ok":    " OK ",
    "warn":  "WARN",
    "error": "ERR ",
    "info":  "INFO",
}
_MAX_LINES = 2000


class LiveLogTab(QWidget):
    """Vollbild-Echtzeit-Log für alle Bridge-Nachrichten."""

    def __init__(self, settings: "SettingsManager | None" = None, parent=None) -> None:
        super().__init__(parent)
        self._settings = settings
        self._auto_scroll = True
        self._pending_lines: list[str] = []
        self._flush_timer = QTimer(self)
        self._flush_timer.setSingleShot(True)
        self._flush_timer.setInterval(500)
        self._flush_timer.timeout.connect(self._flush_pending)
        self._scroll_pending = False

        self._title = QLabel()
        self._title.setObjectName("cardTitle")
        self._title.setStyleSheet(
            "font-size: 16px; font-weight: bold; color: #e0e8f0; padding: 4px 0;"
        )

        self._log = QPlainTextEdit()
        self._log.setReadOnly(True)
        self._log.setObjectName("liveLog")
        self._log.setMaximumBlockCount(_MAX_LINES)
        self._log.setStyleSheet(
            "QPlainTextEdit#liveLog {"
            "  background: #0d1721;"
            "  color: #ccd9e8;"
            "  font-family: 'Consolas', 'Courier New', monospace;"
            "  font-size: 12px;"
            "  border: 1px solid #1e3a52;"
            "  border-radius: 4px;"
            "  padding: 6px;"
            "}"
        )

        btn_clear = QPushButton()
        btn_clear.setFixedWidth(90)
        btn_clear.clicked.connect(self._clear)
        self._btn_clear = btn_clear

        btn_scroll = QPushButton()
        btn_scroll.setFixedWidth(110)
        btn_scroll.setCheckable(True)
        btn_scroll.setChecked(True)
        btn_scroll.toggled.connect(self._on_scroll_toggle)
        self._btn_scroll = btn_scroll

        self._scroll_label = QLabel()
        self._scroll_label.setStyleSheet("color: #8aa0b5; font-size: 11px;")

        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)
        toolbar.addWidget(self._title)
        toolbar.addStretch()
        toolbar.addWidget(self._scroll_label)
        toolbar.addWidget(btn_scroll)
        toolbar.addWidget(btn_clear)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(8)
        layout.addLayout(toolbar)
        layout.addWidget(self._log, stretch=1)

        self.retranslate_ui()
        if self._logging_enabled():
            self._write(tr("live_log.started"), "info")

    def retranslate_ui(self) -> None:
        self._title.setText(tr("nav.live_log"))
        self._btn_clear.setText(tr("live_log.clear"))
        self._btn_scroll.setText(
            tr("live_log.scroll_on") if self._auto_scroll else tr("live_log.scroll_off")
        )
        self._scroll_label.setText(
            tr("live_log.autoscroll_on") if self._auto_scroll else tr("live_log.autoscroll_off")
        )

    @Slot(str, str)
    def append(self, message: str, level: str = "info") -> None:  # noqa: A003
        if not self._logging_enabled():
            return
        timestamp = datetime.now().strftime("%H:%M:%S")
        label = _LEVEL_LABELS.get(level, "INFO")
        line = f"[{timestamp}] {label}  {message}"
        if level == "error":
            self._write_line(line)
            return
        self._pending_lines.append(line)
        if len(self._pending_lines) > 24:
            self._pending_lines = self._pending_lines[-24:]
        if not self._flush_timer.isActive():
            self._flush_timer.start()

    def _flush_pending(self) -> None:
        if not self._pending_lines:
            return
        block = "\n".join(self._pending_lines)
        self._pending_lines.clear()
        self._write_line(block)

    def _write(self, message: str, level: str) -> None:
        if not self._logging_enabled():
            return
        timestamp = datetime.now().strftime("%H:%M:%S")
        label = _LEVEL_LABELS.get(level, "INFO")
        line = f"[{timestamp}] {label}  {message}"
        self._write_line(line)

    def _logging_enabled(self) -> bool:
        if self._settings is None:
            return True
        return bool(self._settings.live_dialog_log_enabled)

    def _write_line(self, line: str) -> None:
        self._log.appendPlainText(line)
        if self._auto_scroll:
            self._scroll_pending = True
            if not getattr(self, "_scroll_timer", None):
                self._scroll_timer = QTimer(self)
                self._scroll_timer.setSingleShot(True)
                self._scroll_timer.setInterval(150)
                self._scroll_timer.timeout.connect(self._apply_scroll)
            if not self._scroll_timer.isActive():
                self._scroll_timer.start()

    def _apply_scroll(self) -> None:
        if not self._auto_scroll or not self._scroll_pending:
            return
        self._scroll_pending = False
        self._log.verticalScrollBar().setValue(self._log.verticalScrollBar().maximum())

    def _clear(self) -> None:
        self._log.clear()

    def _on_scroll_toggle(self, checked: bool) -> None:
        self._auto_scroll = checked
        self._btn_scroll.setText(
            tr("live_log.scroll_on") if checked else tr("live_log.scroll_off")
        )
        self._scroll_label.setText(
            tr("live_log.autoscroll_on") if checked else tr("live_log.autoscroll_off")
        )
