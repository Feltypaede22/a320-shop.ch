"""A320 RMP — Fenix/OEM Faceplate (Bitmap + Overlays)."""
from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QPainter, QPen, QPixmap, QWheelEvent
from PySide6.QtWidgets import QWidget

from app.services.rmp_fenix_bridge import RmpBridgeState
from app.services.rmp_lvars import RMP_DIGIT_COUNT, RMP_DISPLAY_WIDTH
from app.ui.widgets.rmp_seven_segment import draw_rmp_seven_segment_display

# Frequenz-Fenster (7-Segment) — auf OEM-Displayfenster ausgerichtet
_ACTIVE_DISP = QRectF(88, 58, 210, 72)
_STBY_DISP = QRectF(502, 58, 210, 72)

PANEL_W = 873
PANEL_H = 544
_BG_PATH = Path(__file__).resolve().parents[3] / "assets" / "rmp" / "Fond.png"

# LED positions (green annunciators) — from OEM RMP reference
_LED_POS: dict[str, tuple[float, float]] = {
    "VHF1": (47, 212),
    "VHF2": (164, 213),
    "VHF3": (279, 212),
    "HF1": (47, 310),
    "HF2": (277, 310),
    "AM": (401, 311),
    "NAV": (131, 416),
    "VOR": (193, 455),
    "ILS": (301, 455),
    "MLS": (411, 455),
    "ADF": (520, 455),
}


@dataclass(frozen=True)
class _Region:
    key: str
    rect: QRectF


class RmpPanelCanvas(QWidget):
    channel_clicked = Signal(str)
    xfer_clicked = Signal()
    power_toggled = Signal(bool)
    encoder_nudge = Signal(bool, int)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedSize(PANEL_W, PANEL_H)
        self.setMouseTracking(True)
        self._bg = QPixmap(str(_BG_PATH))
        if self._bg.isNull():
            raise FileNotFoundError(f"RMP Hintergrund fehlt: {_BG_PATH}")

        self._regions: list[_Region] = []
        self._hover_key: str | None = None
        self._pressed_key: str | None = None
        self._drag_start: QPointF | None = None
        self._power_on = False
        self._powered = False
        self._enabled = False
        self._active_text = "118.000"
        self._standby_text = "118.000"
        self._indicators: dict[str, bool] = {}
        self._knob_center = QPointF(610, 268)
        self._knob_outer_r = 78.0
        self._knob_inner_r = 42.0
        self._build_regions()

    def _build_regions(self) -> None:
        buttons = (
            ("VHF1", 62, 184, 83, 55),
            ("VHF2", 178, 186, 83, 55),
            ("VHF3", 294, 186, 83, 55),
            ("HF1", 62, 286, 83, 55),
            ("HF2", 294, 285, 83, 55),
            ("AM", 418, 285, 83, 55),
            ("NAV", 95, 428, 83, 55),
            ("VOR", 208, 429, 83, 55),
            ("ILS", 317, 429, 83, 55),
            ("MLS", 426, 429, 83, 55),
            ("ADF", 536, 429, 83, 55),
            ("XFR", 390, 76, 91, 69),
            ("ON", 730, 388, 48, 48),
        )
        self._regions = [
            _Region(key, QRectF(x, y, w, h)) for key, x, y, w, h in buttons
        ]

    def apply_state(self, state: RmpBridgeState) -> None:
        blank = "-" * RMP_DISPLAY_WIDTH
        active = state.active_text or blank
        standby = state.standby_text or blank
        self._power_on = state.power_on
        self._powered = state.msfs_connected and (
            state.power_on or active.strip("- ") != ""
        )
        self._enabled = state.msfs_connected
        self._active_text = active
        self._standby_text = standby
        self._indicators = dict(state.indicators)
        self.update()

    def retranslate_ui(self) -> None:
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.drawPixmap(0, 0, self._bg)
        self._paint_frequencies(p)
        self._paint_leds(p)
        if self._hover_key and self._hover_key != "KNOB":
            for region in self._regions:
                if region.key == self._hover_key:
                    p.setPen(QPen(QColor(255, 255, 255, 60), 2))
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.drawRect(region.rect.adjusted(1, 1, -1, -1))
                    break

    def _paint_frequencies(self, p: QPainter) -> None:
        active_color = QColor("#ffb020") if self._powered else QColor("#2a2008")
        stby_color = QColor("#ffb020") if self._powered else QColor("#2a2008")
        draw_rmp_seven_segment_display(
            p,
            _ACTIVE_DISP,
            self._active_text,
            active_color,
            digit_count=RMP_DIGIT_COUNT,
        )
        draw_rmp_seven_segment_display(
            p,
            _STBY_DISP,
            self._standby_text,
            stby_color,
            digit_count=RMP_DIGIT_COUNT,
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

    def _dist(self, a, b) -> float:
        return math.hypot(a.x() - b.x(), a.y() - b.y())

    def _hit_test(self, pos) -> str | None:
        for region in reversed(self._regions):
            if region.rect.contains(pos):
                return region.key
        if self._dist(pos, self._knob_center) <= self._knob_outer_r + 4:
            return "KNOB"
        return None

    def _knob_inner(self, pos) -> bool:
        return self._dist(pos, self._knob_center) <= self._knob_inner_r + 2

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
        if (
            self._enabled
            and self._drag_start is not None
            and event.buttons() & Qt.MouseButton.LeftButton
            and self._hit_test(self._drag_start) == "KNOB"
        ):
            dy = event.position().y() - self._drag_start.y()
            if abs(dy) >= 8:
                inner = self._knob_inner(self._drag_start)
                self.encoder_nudge.emit(inner, -1 if dy > 0 else 1)
                self._drag_start = event.position()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover_key = None
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton or not self._enabled:
            return
        key = self._hit_test(event.position())
        self._pressed_key = key
        self._drag_start = event.position()
        self.update()
        event.accept()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        key = self._hit_test(event.position())
        pressed = self._pressed_key
        self._pressed_key = None
        self._drag_start = None
        self.update()
        if not self._enabled or key != pressed or not key:
            return
        if key == "ON":
            self.power_toggled.emit(not self._power_on)
        elif key == "XFR":
            self.xfer_clicked.emit()
        elif key == "KNOB":
            pass
        else:
            self.channel_clicked.emit(key)
        event.accept()

    def wheelEvent(self, event: QWheelEvent) -> None:
        if not self._enabled:
            return
        if self._hit_test(event.position()) != "KNOB":
            return
        delta = event.angleDelta().y()
        if delta == 0:
            return
        inner = self._knob_inner(event.position())
        direction = 1 if delta > 0 else -1
        self.encoder_nudge.emit(inner, direction)
        event.accept()
