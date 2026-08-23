"""Status-Karten und LED-Indikatoren (Avionik)."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QRadialGradient
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

LED_COLORS = {
    "on": QColor("#10B981"),
    "off": QColor("#EF4444"),
    "unknown": QColor("#64748B"),
    "standby": QColor("#F59E0B"),
}


class LedIndicator(QWidget):
    """Kreisrunder LED-Statuspunkt."""

    def __init__(self, parent: Optional[QWidget] = None, size: int = 18) -> None:
        super().__init__(parent)
        self._kind = "unknown"
        self._size = size
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)

    def set_kind(self, kind: str) -> None:
        self._kind = kind if kind in LED_COLORS else "unknown"
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        color = LED_COLORS[self._kind]
        s = float(self._size)
        cx, cy = s / 2, s / 2

        glow = QRadialGradient(cx, cy, s / 2)
        glow.setColorAt(0.0, QColor(color.red(), color.green(), color.blue(), 140))
        glow.setColorAt(0.55, QColor(color.red(), color.green(), color.blue(), 40))
        glow.setColorAt(1.0, QColor(color.red(), color.green(), color.blue(), 0))
        painter.setPen(Qt.NoPen)
        painter.setBrush(glow)
        painter.drawEllipse(QRectF(0, 0, s, s))

        core = QRadialGradient(cx - 2, cy - 2, s * 0.35)
        core.setColorAt(0.0, color.lighter(150))
        core.setColorAt(0.45, color)
        core.setColorAt(1.0, color.darker(140))
        inset = s * 0.18
        painter.setBrush(core)
        painter.drawEllipse(QRectF(inset, inset, s - 2 * inset, s - 2 * inset))


class StatusCard(QFrame):
    """Kompakte Status-Kachel mit LED."""

    def __init__(self, title: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("StatusCard")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFixedHeight(78)

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(3)

        top = QHBoxLayout()
        top.setSpacing(6)
        self.title_label = QLabel(title.upper())
        self.title_label.setObjectName("StatusName")
        self.led = LedIndicator(size=16)
        top.addWidget(self.title_label, 1)
        top.addWidget(self.led, 0, Qt.AlignRight | Qt.AlignVCenter)

        self.value_label = QLabel("—")
        self.value_label.setObjectName("StatusValue")
        self.hint_label = QLabel("")
        self.hint_label.setObjectName("StatusHint")

        root.addLayout(top)
        root.addStretch(1)
        root.addWidget(self.value_label)
        root.addWidget(self.hint_label)

    def set_state(self, value: str, kind: str, hint: str = "") -> None:
        self.value_label.setText(value)
        self.hint_label.setText(hint)
        self.led.set_kind(kind)
