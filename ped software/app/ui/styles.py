APP_STYLESHEET = """
QMainWindow, QWidget {
    background-color: #0f1419;
    color: #e8edf2;
    font-family: "Segoe UI", sans-serif;
    font-size: 13px;
}

QMenuBar {
    background-color: #111820;
    color: #e8edf2;
    border-bottom: 1px solid #243040;
    padding: 2px 0;
}

QMenuBar::item {
    background: transparent;
    padding: 6px 12px;
}

QMenuBar::item:selected {
    background-color: #1a2430;
}

QMenu {
    background-color: #151d27;
    color: #e8edf2;
    border: 1px solid #243040;
}

QMenu::item:selected {
    background-color: #1f3550;
}

QFrame#sidebar {
    background-color: #111820;
    border-right: 1px solid #243040;
}

QFrame#debugSidebar {
    background-color: #0d1218;
    border-left: 1px solid #243040;
}

QFrame#appHeader {
    background-color: #111820;
    border-bottom: 1px solid #243040;
}

QLabel#appLogo {
    margin-bottom: 0;
    min-width: 120px;
    min-height: 120px;
}

QLabel#appTitle {
    font-size: 18px;
    font-weight: 700;
    color: #58c4ff;
}

QLabel#appSubtitle {
    color: #8aa0b5;
    font-size: 11px;
}

QPushButton#navButton {
    text-align: left;
    padding: 12px 16px;
    border: none;
    border-radius: 8px;
    background: transparent;
    color: #b8c7d6;
}

QPushButton#navButton:hover {
    background-color: #1a2430;
    color: #ffffff;
}

QPushButton#navButton[active="true"] {
    background-color: #1f3550;
    color: #58c4ff;
    font-weight: 600;
}

QFrame#card {
    background-color: #151d27;
    border: 1px solid #243040;
    border-radius: 12px;
}

QLabel#cardTitle {
    font-size: 15px;
    font-weight: 600;
    color: #ffffff;
}

QLabel#statusOk {
    color: #3dd68c;
    font-weight: 600;
}

QLabel#statusWarn {
    color: #f5b942;
    font-weight: 600;
}

QLabel#statusError {
    color: #ff6b6b;
    font-weight: 600;
}

QLineEdit, QComboBox, QSpinBox, QTextEdit, QPlainTextEdit {
    background-color: #0d1218;
    border: 1px solid #2b3a4d;
    border-radius: 8px;
    padding: 8px 10px;
    color: #e8edf2;
    selection-background-color: #2f6fed;
}

QPushButton {
    background-color: #2f6fed;
    color: white;
    border: none;
    border-radius: 8px;
    padding: 10px 16px;
    font-weight: 600;
}

QPushButton:hover {
    background-color: #3d7cff;
}

QPushButton:disabled {
    background-color: #2a3340;
    color: #7b8794;
}

QPushButton#secondaryButton {
    background-color: #243040;
}

QPushButton#secondaryButton:hover {
    background-color: #2f3f54;
}

QPushButton#connectButton {
    background-color: #2f6fed;
    color: white;
    border: none;
    border-radius: 8px;
    padding: 10px 16px;
    font-weight: 600;
}

QPushButton#connectButton:hover {
    background-color: #3d7cff;
}

QPushButton#dangerButton {
    background-color: #8b2f39;
}

QPushButton#dangerButton:hover {
    background-color: #a53a45;
}

QTableWidget {
    background-color: #0d1218;
    alternate-background-color: #121922;
    border: 1px solid #243040;
    border-radius: 8px;
    gridline-color: #243040;
}

QHeaderView::section {
    background-color: #182230;
    color: #9eb2c7;
    padding: 8px;
    border: none;
    border-bottom: 1px solid #243040;
    font-weight: 600;
}

QTableWidget::item {
    padding: 6px;
}

QTableWidget::item:selected {
    background-color: #23406b;
}

QProgressBar {
    background-color: #0d1218;
    border: 1px solid #2b3a4d;
    border-radius: 8px;
    text-align: center;
    color: #e8edf2;
    height: 18px;
}

QProgressBar::chunk {
    background-color: #3dd68c;
    border-radius: 7px;
}

QScrollBar:vertical {
    background: #111820;
    width: 10px;
    margin: 0;
}

QScrollBar::handle:vertical {
    background: #2b3a4d;
    border-radius: 5px;
    min-height: 24px;
}

QStatusBar {
    background-color: #111820;
    color: #8aa0b5;
    border-top: 1px solid #243040;
}

QPushButton#zoneTabButton {
    background-color: #243040;
    color: #9eb2c7;
    border: 1px solid #2b3a4d;
    border-radius: 8px;
    padding: 8px 20px;
    font-weight: 700;
    font-size: 13px;
}

QPushButton#zoneTabButton:hover {
    background-color: #2f3f54;
    color: #e8edf2;
}

QPushButton#zoneTabButton:checked {
    background-color: #2f6fed;
    color: #ffffff;
    border-color: #3d7cff;
}

QTabWidget::pane {
    border: 1px solid #243040;
    border-radius: 8px;
    background: #0d1218;
}

QTabBar::tab {
    background: #243040;
    color: #9eb2c7;
    padding: 10px 22px;
    margin-right: 6px;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
    font-weight: 600;
}

QTabBar::tab:selected {
    background: #2f6fed;
    color: #ffffff;
}

QFrame#infoBar {
    background-color: #182230;
    border: 1px solid #2f6fed;
    border-radius: 10px;
}

QLabel#infoBarHint {
    color: #c5d4e3;
    font-size: 13px;
}

QLabel#repoBadge {
    background-color: #2f6fed;
    color: #ffffff;
    font-weight: 700;
    padding: 8px 14px;
    border-radius: 8px;
}

QLabel#infoBarSummary {
    color: #9eb2c7;
    font-size: 12px;
}

QLabel#infoBarMeta {
    color: #58c4ff;
    font-size: 12px;
    font-weight: 600;
}

QGroupBox {
    font-weight: 600;
    color: #e8edf2;
    border: 1px solid #243040;
    border-radius: 10px;
    margin-top: 12px;
    padding-top: 16px;
}

QGroupBox::title {
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 6px;
    color: #58c4ff;
}

QFrame#fwInfoFrame {
    background-color: #0d1218;
    border: 1px solid #243040;
    border-radius: 8px;
}

QLabel#fwInfoValue {
    color: #58c4ff;
    font-weight: 600;
}

QFrame#fwInfoFrame QLabel {
    color: #9eb2c7;
    min-width: 72px;
}

/* —— A320 RMP Panel (Fenix / JeeHell) —— */
QFrame#rmpPanel {
    background-color: #4a4f55;
    border: 2px solid #2a2d30;
    border-radius: 6px;
}

QFrame#rmpPanel[powered="true"] {
    background-color: #565b62;
}

QLabel#rmpPanelTitle {
    color: #e8e4dc;
    font-size: 13px;
    font-weight: 700;
    letter-spacing: 1px;
}

QLabel#rmpStatus {
    color: #c9b87a;
    font-size: 11px;
}

QLabel#rmpStatus[ok="true"] {
    color: #7ec8a0;
}

QFrame#rmpDisplay {
    background-color: #1a1208;
    border: 2px inset #0a0804;
    border-radius: 3px;
    min-height: 72px;
}

QFrame#rmpDisplay[powered="true"] {
    background-color: #241808;
}

QLabel#rmpDisplayTitle {
    color: #8a8070;
    font-size: 9px;
    font-weight: 700;
    letter-spacing: 1px;
}

QLabel#rmpDisplayValue {
    color: #3a3018;
    font-size: 22px;
    font-weight: 700;
}

QFrame#rmpDisplay[powered="true"] QLabel#rmpDisplayValue {
    color: #ffb833;
}

QPushButton#rmpChannelBtn {
    background-color: #3d4147;
    color: #d8d4cc;
    border: 1px solid #2a2d30;
    border-radius: 4px;
    padding: 4px 6px;
    font-size: 11px;
    font-weight: 700;
    min-width: 52px;
}

QPushButton#rmpChannelBtn:hover {
    background-color: #4a5058;
}

QPushButton#rmpChannelBtn:checked {
    background-color: #2a5c2a;
    border-color: #4ade80;
    color: #ffffff;
}

QPushButton#rmpChannelBtn:disabled {
    background-color: #33363b;
    color: #666;
}

QPushButton#rmpXferBtn {
    background-color: #3d4147;
    color: #f0ece4;
    border: 1px solid #2a2d30;
    border-radius: 4px;
    font-weight: 800;
    font-size: 12px;
}

QPushButton#rmpXferBtn:hover {
    background-color: #525860;
}

QPushButton#rmpPowerBtn {
    background-color: #3d4147;
    color: #d8d4cc;
    border: 2px solid #2a2d30;
    border-radius: 32px;
    font-size: 10px;
    font-weight: 700;
}

QPushButton#rmpPowerBtn:checked {
    background-color: #2a5c2a;
    border-color: #4ade80;
    color: #ffffff;
}

QFrame#rmpKnob {
    background-color: #2f3238;
    border: 3px solid #1a1c20;
    border-radius: 55px;
}

QPushButton#rmpKnobArrow {
    background-color: #4a4f55;
    color: #e8e4dc;
    border: 1px solid #2a2d30;
    border-radius: 4px;
    padding: 0;
    font-size: 10px;
}

QPushButton#rmpKnobArrow:hover {
    background-color: #5a6068;
}

QLabel#rmpKnobLabel {
    color: #9a9688;
    font-size: 9px;
    font-weight: 600;
}
"""
