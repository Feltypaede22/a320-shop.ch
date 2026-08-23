"""MCDU splash — konfigurierbarer Starttext."""

from __future__ import annotations

from collections.abc import Sequence

from app.models.mcdu import (
    ATTR_STANDARD,
    COLOR_CYAN,
    MCDU_COLS,
    MCDU_ROWS,
    MCDUFrame,
)

SPLASH_COLOR = COLOR_CYAN

DEFAULT_SPLASH_LINES = (
    " WELCOME",
    "SWISS 2520",
)

SWISS_SPLASH_TEXT = DEFAULT_SPLASH_LINES


def _center_text(text: str, width: int = MCDU_COLS) -> str:
    if len(text) >= width:
        return text[:width]
    padding = (width - len(text)) // 2
    return f"{' ' * padding}{text}"


def build_splash_frame(
    lines: Sequence[str] | None = None,
    *,
    color: int = SPLASH_COLOR,
) -> MCDUFrame:
    line_list = list(lines) if lines is not None else list(DEFAULT_SPLASH_LINES)
    line_list = [line[:MCDU_COLS] for line in line_list][:MCDU_ROWS]
    if not line_list:
        line_list = list(DEFAULT_SPLASH_LINES)

    frame = MCDUFrame.blank()
    start_row = 0 if len(line_list) >= MCDU_ROWS else (MCDU_ROWS - len(line_list)) // 2

    for offset, text in enumerate(line_list):
        row = start_row + offset
        if row >= MCDU_ROWS:
            break
        centered = _center_text(text)
        for col, char in enumerate(centered[:MCDU_COLS]):
            frame.set_char(
                row,
                col,
                char,
                color=color,
                attribute=ATTR_STANDARD,
            )
    return frame
