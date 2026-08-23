"""A320 RMP — 7-Segment-Anzeige (wie MAX7219 / MAQ RMP.ino)."""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen

# Segment bits: gfedcba (a=oben, d=unten, g=mitte)
_RMP_SEGMENT_MAP: dict[str, int] = {
    "0": 0b1111110,
    "1": 0b0110000,
    "2": 0b1101101,
    "3": 0b1111001,
    "4": 0b0110011,
    "5": 0b1011011,
    "6": 0b1011111,
    "7": 0b1110000,
    "8": 0b1111111,
    "9": 0b1111011,
    "A": 0b1110111,
    "B": 0b0011111,
    "C": 0b1001110,
    "D": 0b0111101,
    "D": 0b0111101,
    "E": 0b1001111,
    "F": 0b1000111,
    "G": 0b1011110,
    "H": 0b0110111,
    "I": 0b0110000,
    "J": 0b0111100,
    "L": 0b0001110,
    "M": 0b1010101,
    "N": 0b1010101,
    "O": 0b1111110,
    "P": 0b1100111,
    "R": 0b0000101,
    "S": 0b1011011,
    "T": 0b0001111,
    "U": 0b0111110,
    "W": 0b0111110,
    "X": 0b0110111,
    "Y": 0b0111011,
    "-": 0b0000001,
    " ": 0b0000000,
    "$": 0b00000100,
}


def _char_pattern(char: str) -> int:
    if char == ".":
        return 0
    if char in _RMP_SEGMENT_MAP:
        return _RMP_SEGMENT_MAP[char]
    upper = char.upper()
    if upper in _RMP_SEGMENT_MAP:
        return _RMP_SEGMENT_MAP[upper]
    lowered = char.lower()
    if lowered == "d":
        return _RMP_SEGMENT_MAP["D"] if "D" in _RMP_SEGMENT_MAP else 0b0111101
    if lowered == "t":
        return _RMP_SEGMENT_MAP["T"]
    if lowered == "a":
        return _RMP_SEGMENT_MAP["A"]
    return 0


def _draw_digit(
    painter: QPainter,
    rect: QRectF,
    pattern: int,
    color: QColor,
    *,
    decimal: bool,
) -> None:
    margin_x = rect.width() * 0.12
    margin_y = rect.height() * 0.08
    x = rect.x() + margin_x
    y = rect.y() + margin_y
    w = rect.width() - 2 * margin_x
    h = rect.height() - 2 * margin_y
    thick = max(2.0, min(w, h) * 0.11)
    pen = QPen(color, thick, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap)
    painter.setPen(pen)

    def seg(bit: int, x1: float, y1: float, x2: float, y2: float) -> None:
        if pattern & (1 << bit):
            painter.drawLine(int(x1), int(y1), int(x2), int(y2))

    # a, b, c, d, e, f, g
    seg(0, x, y, x + w, y)
    seg(1, x + w, y, x + w, y + h / 2)
    seg(2, x + w, y + h / 2, x + w, y + h)
    seg(3, x, y + h, x + w, y + h)
    seg(4, x, y + h / 2, x, y + h)
    seg(5, x, y, x, y + h / 2)
    seg(6, x, y + h / 2, x + w, y + h / 2)

    if decimal:
        dot_r = max(2.0, thick * 0.55)
        painter.setBrush(color)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(
            QRectF(x + w - dot_r * 2.2, y + h - dot_r * 1.4, dot_r * 2, dot_r * 2)
        )


def draw_rmp_seven_segment_display(
    painter: QPainter,
    rect: QRectF,
    text: str,
    color: QColor,
    *,
    digit_count: int = 7,
) -> None:
    """Zeichnet RMP-Frequenz/Course-Text als 7-Segment (nicht Proportional-Font)."""
    display = (text or "")[:digit_count].ljust(digit_count)
    cell_w = rect.width() / digit_count
    pos = 0
    digit_index = 0
    while digit_index < digit_count and pos < len(display):
        char = display[pos]
        if char == ".":
            pos += 1
            continue
        decimal = pos + 1 < len(display) and display[pos + 1] == "."
        pattern = _char_pattern(char)
        cell = QRectF(rect.x() + digit_index * cell_w, rect.y(), cell_w, rect.height())
        _draw_digit(painter, cell, pattern, color, decimal=decimal)
        digit_index += 1
        pos += 2 if decimal else 1
