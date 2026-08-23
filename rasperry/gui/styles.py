"""Avionik / Cockpit Stylesheet – 1024×600 Standard, 800×480 Compact (Pi-DSI)."""

APP_STYLE = """
QWidget#Root {
    background-color: #0F172A;
    color: #E2E8F0;
    font-family: "DejaVu Sans", "Noto Sans", "Roboto", "Segoe UI", sans-serif;
}

QLabel#Brand {
    color: #F59E0B;
    font-size: 20px;
    font-weight: 700;
    letter-spacing: 3px;
}

QLabel#Subtitle {
    color: #64748B;
    font-size: 11px;
    font-weight: 500;
    letter-spacing: 1px;
}

QLabel#ClockLocal {
    color: #F1F5F9;
    font-size: 15px;
    font-weight: 700;
    font-family: "Consolas", "Cascadia Mono", "DejaVu Sans Mono", monospace;
}

QLabel#ClockUtc {
    color: #0EA5E9;
    font-size: 13px;
    font-weight: 600;
    font-family: "Consolas", "Cascadia Mono", "DejaVu Sans Mono", monospace;
}

QFrame#HeaderLine {
    background-color: #334155;
    border: none;
    max-height: 1px;
    min-height: 1px;
}

QLabel#SectionTitle {
    color: #94A3B8;
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 2px;
}

QFrame#StatusCard, QFrame#InfoCard {
    background-color: #1E293B;
    border: 1px solid #334155;
    border-radius: 8px;
}

QLabel#StatusName, QLabel#InfoTitle {
    color: #94A3B8;
    font-size: 10px;
    font-weight: 600;
    letter-spacing: 1.2px;
}

QLabel#StatusValue {
    color: #F1F5F9;
    font-size: 16px;
    font-weight: 600;
}

QFrame#Com1Panel {
    background-color: #1E293B;
    border: 1px solid #334155;
    border-radius: 8px;
}
QFrame#Com1PanelOk {
    background-color: #052E16;
    border: 2px solid #22C55E;
    border-radius: 8px;
}
QFrame#Com1PanelAlert {
    background-color: #450A0A;
    border: 2px solid #EF4444;
    border-radius: 8px;
}
QLabel#Com1Freq {
    color: #F8FAFC;
    font-size: 22px;
    font-weight: 800;
    font-family: "Consolas", "Cascadia Mono", monospace;
    letter-spacing: 1px;
}
QLabel#Com1FreqOk {
    color: #BBF7D0;
    background-color: #15803D;
    border-radius: 6px;
    font-size: 22px;
    font-weight: 900;
    font-family: "Consolas", "Cascadia Mono", monospace;
    padding: 4px 8px;
}
QLabel#Com1FreqBlinkOn {
    color: #FEE2E2;
    background-color: #DC2626;
    border-radius: 6px;
    font-size: 22px;
    font-weight: 900;
    font-family: "Consolas", "Cascadia Mono", monospace;
    padding: 4px 8px;
}
QLabel#Com1FreqBlinkOff {
    color: #FECACA;
    background-color: #7F1D1D;
    border-radius: 6px;
    font-size: 22px;
    font-weight: 900;
    font-family: "Consolas", "Cascadia Mono", monospace;
    padding: 4px 8px;
}
QFrame#AtcRowOk {
    background-color: #052E16;
    border: 1px solid #22C55E;
    border-radius: 6px;
}
QFrame#AtcRowNear {
    background-color: #450A0A;
    border: 1px solid #EF4444;
    border-radius: 6px;
}
QPushButton#BtnAtcOk {
    background-color: #166534;
    color: #ECFDF5;
    border: 1px solid #4ADE80;
    border-radius: 6px;
    font-weight: 700;
    text-align: left;
    padding: 4px 8px;
}
QPushButton#BtnAtcNear {
    background-color: #991B1B;
    color: #FEF2F2;
    border: 1px solid #F87171;
    border-radius: 6px;
    font-weight: 700;
    text-align: left;
    padding: 4px 8px;
}

QLabel#StatusHint, QLabel#InfoHint {
    color: #64748B;
    font-size: 10px;
    font-weight: 500;
}

QLabel#MetricOk {
    color: #10B981;
    font-size: 13px;
    font-weight: 700;
    font-family: "Consolas", "Cascadia Mono", monospace;
}

QLabel#MetricWarn {
    color: #F59E0B;
    font-size: 13px;
    font-weight: 700;
    font-family: "Consolas", "Cascadia Mono", monospace;
}

QLabel#MetricCrit {
    color: #EF4444;
    font-size: 13px;
    font-weight: 700;
    font-family: "Consolas", "Cascadia Mono", monospace;
}

QLabel#MetricMuted {
    color: #94A3B8;
    font-size: 13px;
    font-weight: 600;
    font-family: "Consolas", "Cascadia Mono", monospace;
}

QFrame#ControlPanel {
    background-color: #1E293B;
    border: 1px solid #334155;
    border-radius: 8px;
}

QLabel#PanelTitle {
    color: #F59E0B;
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 1.5px;
}

QPushButton {
    font-family: "DejaVu Sans", "Noto Sans", "Roboto", "Segoe UI", sans-serif;
    font-weight: 700;
    border-radius: 8px;
    outline: none;
    min-height: 50px;
    padding: 0 12px;
}

QPushButton#BtnOn {
    background-color: #064E3B;
    color: #ECFDF5;
    border: 2px solid #10B981;
    font-size: 15px;
}

QPushButton#BtnOn:hover { background-color: #065F46; border-color: #34D399; }
QPushButton#BtnOn:pressed {
    background-color: #10B981; color: #022C22; border-color: #6EE7B7; padding-top: 3px;
}
QPushButton#BtnOn:disabled {
    background-color: #1E293B; color: #475569; border-color: #334155;
}

QPushButton#BtnOff {
    background-color: #450A0A;
    color: #FEF2F2;
    border: 2px solid #EF4444;
    font-size: 15px;
}

QPushButton#BtnOff:hover { background-color: #7F1D1D; border-color: #F87171; }
QPushButton#BtnOff:pressed {
    background-color: #EF4444; color: #450A0A; border-color: #FCA5A5; padding-top: 3px;
}
QPushButton#BtnOff:disabled {
    background-color: #1E293B; color: #475569; border-color: #334155;
}

QPushButton#BtnToggle {
    background-color: #0C4A6E;
    color: #F0F9FF;
    border: 2px solid #0EA5E9;
    font-size: 15px;
}

QPushButton#BtnToggle:hover { background-color: #075985; border-color: #38BDF8; }
QPushButton#BtnToggle:pressed {
    background-color: #0EA5E9; color: #082F49; border-color: #7DD3FC; padding-top: 3px;
}
QPushButton#BtnToggle:disabled {
    background-color: #1E293B; color: #475569; border-color: #334155;
}

QPushButton#BtnWol {
    background-color: #1E293B;
    color: #F8FAFC;
    border: 2px solid #F59E0B;
    font-size: 14px;
    min-height: 50px;
}

QPushButton#BtnWol:hover {
    background-color: #78350F; border-color: #FBBF24; color: #FFFBEB;
}
QPushButton#BtnWol:pressed {
    background-color: #F59E0B; color: #451A03; border-color: #FCD34D; padding-top: 3px;
}
QPushButton#BtnWol:disabled {
    background-color: #1E293B; color: #475569; border-color: #334155;
}

QPushButton#ActionBlue {
    background-color: #1D4ED8;
    color: #F8FAFC;
    border: 2px solid #3B82F6;
    font-size: 14px;
    min-height: 40px;
    padding: 0 14px;
}
QPushButton#ActionBlue:hover { background-color: #2563EB; border-color: #60A5FA; }
QPushButton#ActionBlue:pressed {
    background-color: #1E40AF; color: #DBEAFE; border-color: #93C5FD; padding-top: 3px;
}
QPushButton#ActionBlue:disabled {
    background-color: #1E293B; color: #475569; border-color: #334155;
}

QTextEdit#AddonLog {
    background-color: #020617;
    color: #E2E8F0;
    border: 1px solid #334155;
    border-radius: 8px;
    font-family: "Consolas", "Cascadia Mono", "DejaVu Sans Mono", monospace;
    font-size: 12px;
    padding: 8px;
}

QFrame#MetarBar, QFrame#StatusBar {
    background-color: #020617;
    border: 1px solid #1E293B;
    border-radius: 6px;
}

QLabel#MetarText {
    color: #CBD5E1;
    font-size: 11px;
    font-weight: 500;
    font-family: "Consolas", "Cascadia Mono", "DejaVu Sans Mono", monospace;
}

QLabel#Footer {
    color: #64748B;
    font-size: 10px;
    font-weight: 500;
}

QLabel#FooterAccent {
    color: #0EA5E9;
    font-size: 10px;
    font-weight: 600;
}

/* --- Tabs --- */
QTabWidget#MainTabs::pane {
    border: 1px solid #334155;
    border-radius: 8px;
    background: #0F172A;
    top: -1px;
}

QTabWidget#MainTabs QTabBar::tab {
    background: #1E293B;
    color: #94A3B8;
    border: 1px solid #334155;
    border-bottom: none;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    min-width: 160px;
    min-height: 42px;
    padding: 8px 10px;
    margin-right: 2px;
    font-size: 11px;
    font-weight: 800;
    letter-spacing: 0.5px;
}

QTabWidget#MainTabs QTabBar::tab:selected {
    background: #0F172A;
    color: #F59E0B;
    border-color: #F59E0B;
}

QTabWidget#MainTabs QTabBar::tab:hover:!selected {
    color: #E2E8F0;
    border-color: #0EA5E9;
}

/* --- Process Table --- */
QTableWidget#ProcessTable {
    background: #0B1220;
    alternate-background-color: #111827;
    color: #E2E8F0;
    border: none;
    gridline-color: transparent;
    font-size: 13px;
    selection-background-color: #0C4A6E;
    selection-color: #F0F9FF;
}

QHeaderView::section {
    background: #1E293B;
    color: #F59E0B;
    border: none;
    border-bottom: 1px solid #334155;
    padding: 8px;
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 1px;
}

QTableWidget#ProcessTable::item {
    padding: 4px;
}

/* --- Flight Telemetry --- */
QFrame#PfdCard {
    background-color: #1E293B;
    border: 1px solid #334155;
    border-radius: 8px;
}

QLabel#PfdValue {
    color: #F8FAFC;
    font-size: 26px;
    font-weight: 700;
    font-family: "Consolas", "Cascadia Mono", "DejaVu Sans Mono", monospace;
}

QFrame#ApChip {
    background-color: #0B1220;
    border: 1px solid #334155;
    border-radius: 6px;
}

QLabel#ApLabel {
    color: #64748B;
    font-size: 12px;
    font-weight: 700;
    letter-spacing: 1px;
}

QLabel#ApLabelOn {
    color: #10B981;
    font-size: 12px;
    font-weight: 700;
    letter-spacing: 1px;
}

QLabel#PhaseIdle {
    color: #64748B;
    background: #0B1220;
    border: 1px solid #334155;
    border-radius: 4px;
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 0.5px;
    padding: 4px;
}

QLabel#PhaseActive {
    color: #0F172A;
    background: #F59E0B;
    border: 1px solid #FBBF24;
    border-radius: 4px;
    font-size: 10px;
    font-weight: 800;
    letter-spacing: 0.5px;
    padding: 4px;
}

QLabel#PhaseArrow {
    color: #475569;
    font-size: 12px;
    font-weight: 700;
}

/* --- Door Banner --- */
QFrame#DoorBannerStandby {
    background-color: #064E3B;
    border: 2px solid #10B981;
    border-radius: 8px;
}

QFrame#DoorBannerBoard {
    background-color: #422006;
    border: 2px solid #EAB308;
    border-radius: 8px;
}

QFrame#DoorBannerFlight {
    background-color: #450A0A;
    border: 2px solid #EF4444;
    border-radius: 8px;
}

QLabel#DoorBannerTitle {
    color: #F8FAFC;
    font-size: 17px;
    font-weight: 800;
    letter-spacing: 1px;
}

QLabel#DoorBannerSub {
    color: #CBD5E1;
    font-size: 10px;
    font-weight: 600;
    letter-spacing: 1px;
}

QPushButton#BtnMasterOn {
    background-color: #065F46;
    color: #ECFDF5;
    border: 2px solid #10B981;
    font-size: 14px;
    font-weight: 800;
    min-height: 52px;
    letter-spacing: 1px;
}

QPushButton#BtnMasterOn:pressed {
    background-color: #10B981;
    color: #022C22;
}

QPushButton#BtnMasterOff {
    background-color: #7F1D1D;
    color: #FEF2F2;
    border: 2px solid #EF4444;
    font-size: 13px;
    font-weight: 800;
    min-height: 52px;
    letter-spacing: 0.5px;
}

QPushButton#BtnMasterOff:pressed {
    background-color: #EF4444;
    color: #450A0A;
}

/* --- Door Screensaver --- */
QWidget#DoorSaver {
    background-color: #020617;
}

QLabel#SaverClock {
    color: #F1F5F9;
    font-size: 72px;
    font-weight: 700;
    font-family: "Consolas", "Cascadia Mono", "DejaVu Sans Mono", monospace;
}

QLabel#SaverZulu {
    color: #0EA5E9;
    font-size: 28px;
    font-weight: 600;
    font-family: "Consolas", "Cascadia Mono", "DejaVu Sans Mono", monospace;
}

QLabel#SaverStatusStandby {
    color: #10B981;
    font-size: 22px;
    font-weight: 800;
    letter-spacing: 2px;
}

QLabel#SaverStatusFlight {
    color: #EF4444;
    font-size: 20px;
    font-weight: 800;
    letter-spacing: 1px;
}

QLabel#SaverCaption {
    color: #94A3B8;
    font-size: 12px;
    font-weight: 700;
    letter-spacing: 2px;
}

QLabel#SaverMetar {
    color: #94A3B8;
    font-size: 13px;
    font-family: "Consolas", "Cascadia Mono", monospace;
    padding: 0 20px;
}

QLabel#SaverHint {
    color: #475569;
    font-size: 11px;
    font-weight: 600;
    letter-spacing: 2px;
}

/* --- Camera --- */
QWidget#CameraPreview {
    background-color: #020617;
    border: 1px solid #334155;
    border-radius: 8px;
}

QLabel#CameraView, QLabel#CameraViewLive {
    background-color: #0B1220;
    color: #64748B;
    border: 1px solid #334155;
    border-radius: 8px;
    font-size: 14px;
    font-weight: 700;
    letter-spacing: 2px;
}

QLabel#CameraViewLive {
    color: transparent;
}

/* --- SimBrief / Funk --- */
QProgressBar#FuelBar {
    background-color: #0B1220;
    border: 1px solid #334155;
    border-radius: 6px;
    text-align: center;
    color: #F8FAFC;
    font-weight: 700;
}

QProgressBar#FuelBar::chunk {
    background-color: #F59E0B;
    border-radius: 5px;
}

QTextEdit#NotesField {
    background-color: #0B1220;
    color: #F1F5F9;
    border: 1px solid #334155;
    border-radius: 6px;
    font-size: 16px;
    font-weight: 600;
    font-family: "Consolas", "Cascadia Mono", "DejaVu Sans Mono", monospace;
    padding: 8px;
}

QLabel#CamOfflineBanner {
    background-color: #450A0A;
    color: #FECACA;
    border: 2px solid #EF4444;
    border-radius: 8px;
    font-size: 18px;
    font-weight: 800;
    letter-spacing: 2px;
    padding: 10px;
}

QLabel#CamLiveBanner {
    background-color: #064E3B;
    color: #D1FAE5;
    border: 2px solid #10B981;
    border-radius: 8px;
    font-size: 16px;
    font-weight: 800;
    letter-spacing: 2px;
    padding: 8px;
}

QLineEdit#SimBriefInput {
    background-color: #0B1220;
    color: #F1F5F9;
    border: 2px solid #0EA5E9;
    border-radius: 6px;
    font-size: 15px;
    font-weight: 600;
    padding: 6px 10px;
    selection-background-color: #0C4A6E;
}

QLabel#MetarBadgeVfr {
    background-color: #064E3B;
    color: #D1FAE5;
    border: 1px solid #10B981;
    border-radius: 4px;
    font-size: 11px;
    font-weight: 800;
    letter-spacing: 1px;
}
QLabel#MetarBadgeMvfr {
    background-color: #0C4A6E;
    color: #E0F2FE;
    border: 1px solid #0EA5E9;
    border-radius: 4px;
    font-size: 11px;
    font-weight: 800;
}
QLabel#MetarBadgeIfr, QLabel#MetarBadgeLifr {
    background-color: #450A0A;
    color: #FECACA;
    border: 1px solid #EF4444;
    border-radius: 4px;
    font-size: 11px;
    font-weight: 800;
}
QLabel#MetarBadgeUnk {
    background-color: #1E293B;
    color: #94A3B8;
    border: 1px solid #334155;
    border-radius: 4px;
    font-size: 11px;
    font-weight: 700;
}

QLabel#AtcOfflineBanner {
    background-color: #1E293B;
    color: #64748B;
    border: 1px dashed #475569;
    border-radius: 6px;
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 0.5px;
    padding: 10px 6px;
}
"""

# 800×400 / 800×480 Touch — große Trefferflächen, FUNK lesbar
COMPACT_STYLE = """
QWidget#Root {
    font-family: "DejaVu Sans", "Noto Sans", sans-serif;
}

QLabel#Brand {
    font-size: 18px;
    letter-spacing: 2px;
}

QLabel#Subtitle {
    font-size: 11px;
}

QLabel#ClockLocal, QLabel#ClockUtc {
    font-size: 13px;
}

QLabel#PanelTitle {
    font-size: 12px;
    font-weight: 700;
}

QLabel#StatusHint, QLabel#Footer, QLabel#FooterAccent {
    font-size: 11px;
}

QLabel#DoorBannerTitle {
    font-size: 15px;
}

QLabel#DoorBannerSub {
    font-size: 11px;
}

QPushButton {
    min-height: 42px;
    padding: 0 10px;
    border-radius: 6px;
    font-size: 14px;
    font-weight: 700;
}

QPushButton#BtnOn, QPushButton#BtnOff, QPushButton#BtnToggle {
    font-size: 14px;
    min-height: 42px;
}

QPushButton#BtnWol, QPushButton#ActionBlue {
    min-height: 42px;
    font-size: 14px;
}

QPushButton#BtnMasterOn, QPushButton#BtnMasterOff {
    min-height: 52px;
    font-size: 16px;
}

QTabWidget#MainTabs QTabBar::tab {
    min-width: 78px;
    max-width: 120px;
    min-height: 38px;
    padding: 4px 6px;
    margin-right: 2px;
    font-size: 12px;
    font-weight: 700;
    letter-spacing: 0px;
}

QLabel#PfdValue {
    font-size: 20px;
}

/* FUNK — große Frequenzen fuer 800x400 */
QWidget#RadioTab QLabel#Com1Freq,
QWidget#RadioTab QLabel#Com1FreqOk,
QWidget#RadioTab QLabel#Com1FreqBlinkOn,
QWidget#RadioTab QLabel#Com1FreqBlinkOff {
    font-size: 30px;
    font-weight: 900;
    padding: 4px 6px;
    letter-spacing: 1px;
    min-height: 44px;
}
QWidget#RadioTab QFrame#Com1Panel,
QWidget#RadioTab QFrame#Com1PanelOk,
QWidget#RadioTab QFrame#Com1PanelAlert {
    border-radius: 8px;
    min-height: 72px;
}
QWidget#RadioTab QPushButton#BtnAtcOk,
QWidget#RadioTab QPushButton#BtnAtcNear,
QWidget#RadioTab QPushButton#BtnOn,
QWidget#RadioTab QPushButton#BtnToggle {
    min-height: 48px;
    font-size: 15px;
    font-weight: 800;
    padding: 4px 8px;
}
QWidget#RadioTab QLabel#PanelTitle {
    font-size: 13px;
}
QWidget#RadioTab QLabel#AtcOfflineBanner {
    font-size: 13px;
    font-weight: 700;
    color: #FCD34D;
    padding: 4px;
}

QFrame#ControlPanel {
    border-radius: 6px;
}

QPushButton#PiBarBtn {
    min-height: 36px;
    max-height: 40px;
    font-size: 12px;
    font-weight: 700;
    background-color: #1E293B;
    color: #E2E8F0;
    border: 1px solid #475569;
    border-radius: 6px;
}

QPushButton#PiBarBtn:pressed {
    background-color: #0EA5E9;
    color: #0F172A;
}

QPushButton#PiBarQuit {
    min-height: 36px;
    max-height: 40px;
    font-size: 12px;
    font-weight: 800;
    background-color: #450A0A;
    color: #FECACA;
    border: 1px solid #EF4444;
    border-radius: 6px;
}

QPushButton#PiBarQuit:pressed {
    background-color: #EF4444;
    color: #450A0A;
}
"""


def resolve_app_style(*, compact: bool = False) -> str:
    """Volles Stylesheet; compact=True für 800×480 (Pi-Touch)."""
    if compact:
        return APP_STYLE + "\n" + COMPACT_STYLE
    return APP_STYLE

