"""A320 ATC-TCAS — Fenix/OEM Faceplate (Bitmap + Overlays, wie RMP)."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from app.services.tcas_fenix_bridge import TcasBridgeState
from app.services.tcas_lvars import TCAS_DISPLAY_WIDTH
from app.ui.widgets.rmp_seven_segment import draw_rmp_seven_segment_display

# Squawk-Fenster (7-Segment) — auf OEM-Displayfenster ausgerichtet
_SQUAWK_DISP = QRectF(524, 124, 95, 35)

PANEL_W = 873
PANEL_H = 544
_BG_PATH = Path(__file__).resolve().parents[3] / "assets" / "tcas" / "Fond.png"

# LED positions (green annunciators) — auf Fond.png kalibriert
_LED_POS: dict[str, tuple[float, float]] = {
    "STBY": (75, 124),
    "AUTO": (118, 104),
    "ON": (145, 124),
    "XPDR1": (90, 198),
    "XPDR2": (132, 198),
    "ALT_OFF": (70, 308),
    "ALT_ON": (132, 308),
    "TRAFFIC_THRT": (512, 366),
    "TRAFFIC_ALL": (534, 342),
    "TRAFFIC_ABV": (570, 342),
    "TRAFFIC_BLW": (590, 366),
    "TCAS_STBY": (612, 366),
    "TCAS_TA": (634, 342),
    "TCAS_TARA": (664, 366),
}

_ATC_FAIL_POS = (368, 56)


@dataclass(frozen=True)
class _Region:
    key: str
    rect: QRectF


class TcasPanelCanvas(QWidget):
    button_clicked = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedSize(PANEL_W, PANEL_H)
        self.setMouseTracking(True)
        self._bg = QPixmap(str(_BG_PATH))
        if self._bg.isNull():
            raise FileNotFoundError(f"TCAS Hintergrund fehlt: {_BG_PATH}")

        self._regions: list[_Region] = []
        self._hover_key: str | None = None
        self._pressed_key: str | None = None
        self._enabled = False
        self._powered = False
        self._atc_fail = False
        self._squawk_text = "    "
        self._indicators: dict[str, bool] = {}
        self._build_regions()

    def _build_regions(self) -> None:
        buttons = (
            ("STBY", 50, 104, 50, 40),
            ("AUTO", 93, 84, 50, 40),
            ("ON", 120, 104, 50, 40),
            ("XPDR1", 65, 178, 50, 40),
            ("XPDR2", 107, 178, 50, 40),
            ("ALT_OFF", 45, 288, 50, 40),
            ("ALT_ON", 107, 288, 50, 40),
            ("DIGIT_1", 172, 216, 46, 46),
            ("DIGIT_2", 230, 216, 46, 46),
            ("DIGIT_3", 288, 216, 46, 46),
            ("DIGIT_4", 174, 272, 46, 46),
            ("DIGIT_5", 232, 272, 46, 46),
            ("DIGIT_6", 290, 272, 46, 46),
            ("DIGIT_7", 174, 328, 46, 46),
            ("DIGIT_0", 232, 328, 46, 46),
            ("CLR", 290, 326, 46, 46),
            ("IDENT", 512, 266, 46, 46),
            ("TRAFFIC_THRT", 487, 350, 58, 32),
            ("TRAFFIC_ALL", 509, 326, 58, 32),
            ("TRAFFIC_ABV", 545, 326, 58, 32),
            ("TRAFFIC_BLW", 565, 350, 58, 32),
            ("TCAS_STBY", 587, 350, 58, 32),
            ("TCAS_TA", 609, 326, 58, 32),
            ("TCAS_TARA", 639, 350, 66, 32),
        )
        self._regions = [
            _Region(key, QRectF(x, y, w, h)) for key, x, y, w, h in buttons
        ]

    def apply_state(self, state: TcasBridgeState) -> None:
        self._enabled = state.msfs_connected
        self._powered = state.msfs_connected and (
            state.squawk_text.strip() != "" or any(state.indicators.values())
        )
        self._atc_fail = state.atc_fail
        self._squawk_text = state.squawk_text or "    "
        self._indicators = dict(state.indicators)
        self.update()

    def retranslate_ui(self) -> None:
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.drawPixmap(0, 0, self._bg)
        self._paint_squawk(p)
        self._paint_leds(p)
        self._paint_atc_fail(p)

        if self._hover_key and self._enabled:
            for region in self._regions:
                if region.key == self._hover_key:
                    p.setPen(QPen(QColor(255, 255, 255, 60), 2))
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.drawRect(region.rect.adjusted(1, 1, -1, -1))
                    break

    def _paint_squawk(self, p: QPainter) -> None:
        color = QColor("#ffb020") if self._powered else QColor("#2a2008")
        draw_rmp_seven_segment_display(
            p,
            _SQUAWK_DISP,
            self._squawk_text,
            color,
            digit_count=TCAS_DISPLAY_WIDTH,
        )

    def _paint_leds(self, p: QPainter) -> None:
        if not self._powered:
            return
        for key, (x, y) in _LED_POS.items():
            if not self._indicators.get(key, False):
                continue
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(QColor(0, 255, 80)))
            p.drawEllipse(QPointF(x, y), 9, 9)
            p.setBrush(QBrush(QColor(120, 255, 160, 90)))
            p.drawEllipse(QPointF(x, y), 13, 13)

    def _paint_atc_fail(self, p: QPainter) -> None:
        if not self._powered or not self._atc_fail:
            return
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(QColor(255, 210, 40)))
        p.drawEllipse(QPointF(*_ATC_FAIL_POS), 8, 8)
        p.setBrush(QBrush(QColor(255, 240, 120, 90)))
        p.drawEllipse(QPointF(*_ATC_FAIL_POS), 12, 12)

    def _hit_test(self, pos) -> str | None:
        for region in reversed(self._regions):
            if region.rect.contains(pos):
                return region.key
        return None

    def mouseMoveEvent(self, event) -> None:
        key = self._hit_test(event.position())
        if key != self._hover_key:
            self._hover_key = key
            self.setCursor(
                Qt.CursorShape.PointingHandCursor
                if key and self._enabled
                else Qt.CursorShape.ArrowCursor
            )
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover_key = None
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton or not self._enabled:
            return
        self._pressed_key = self._hit_test(event.position())
        self.update()
        event.accept()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        key = self._hit_test(event.position())
        pressed = self._pressed_key
        self._pressed_key = None
        self.update()
        if not self._enabled or key != pressed or not key:
            return
        self.button_clicked.emit(key)
        event.accept()
