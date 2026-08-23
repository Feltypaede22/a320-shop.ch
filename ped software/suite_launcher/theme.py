"""Dark-Mode Stylesheet für den Suite Launcher."""
from __future__ import annotations

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

DARK_QSS = """
QWidget {
    background-color: #0d1117;
    color: #e6edf3;
    font-size: 13px;
}
QMainWindow, QTabWidget::pane {
    background-color: #0d1117;
    border: 1px solid #30363d;
}
QTabBar::tab {
    background: #161b22;
    color: #8b949e;
    padding: 8px 16px;
    border: 1px solid #30363d;
    border-bottom: none;
    margin-right: 2px;
}
QTabBar::tab:selected {
    background: #21262d;
    color: #e6edf3;
}
QLabel {
    background: transparent;
    color: #e6edf3;
}
QPushButton {
    background-color: #21262d;
    color: #e6edf3;
    border: 1px solid #30363d;
    border-radius: 6px;
    padding: 8px 16px;
}
QPushButton:hover {
    background-color: #30363d;
    border-color: #8b949e;
}
QPushButton:pressed {
    background-color: #161b22;
}
QPushButton:disabled {
    color: #484f58;
    background-color: #161b22;
}
QPushButton#startBtn {
    background-color: #238636;
    border-color: #2ea043;
    font-weight: 600;
}
QPushButton#startBtn:hover {
    background-color: #2ea043;
}
QPushButton#stopBtn {
    background-color: #6e2528;
    border-color: #da3633;
    font-weight: 600;
}
QPushButton#stopBtn:hover {
    background-color: #da3633;
}
QTextEdit, QListWidget {
    background-color: #161b22;
    color: #e6edf3;
    border: 1px solid #30363d;
    border-radius: 6px;
    padding: 6px;
}
QListWidget::item {
    padding: 6px 4px;
}
QScrollBar:vertical {
    background: #0d1117;
    width: 10px;
}
QScrollBar::handle:vertical {
    background: #30363d;
    border-radius: 4px;
}
"""


def apply_dark_theme(app: QApplication) -> None:
    app.setStyle("Fusion")
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor("#0d1117"))
    palette.setColor(QPalette.ColorRole.WindowText, QColor("#e6edf3"))
    palette.setColor(QPalette.ColorRole.Base, QColor("#161b22"))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor("#21262d"))
    palette.setColor(QPalette.ColorRole.Text, QColor("#e6edf3"))
    palette.setColor(QPalette.ColorRole.Button, QColor("#21262d"))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor("#e6edf3"))
    palette.setColor(QPalette.ColorRole.Highlight, QColor("#1f6feb"))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor("#21262d"))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor("#e6edf3"))
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor("#8b949e"))
    app.setPalette(palette)
    app.setStyleSheet(DARK_QSS)
