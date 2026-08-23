from __future__ import annotations

from dataclasses import dataclass, field

MCDU_ROWS = 14
MCDU_COLS = 24

COLOR_WHITE = 0x65
COLOR_CYAN = 0x66
COLOR_GREEN = 0x67
COLOR_MAGENTA = 0x68
COLOR_AMBER = 0x69
COLOR_RED = 0x72

ATTR_STANDARD = 0x00
ATTR_SMALL = 0x01
ATTR_INVERTED = 0x02


@dataclass(frozen=True)
class MCDUCell:
    char: str = " "
    color: int = COLOR_WHITE
    attribute: int = ATTR_STANDARD

    def packed(self) -> tuple[int, int, int]:
        code = ord(self.char[0]) if self.char else ord(" ")
        return self.color & 0xFF, self.attribute & 0xFF, code & 0xFF


@dataclass
class MCDUFrame:
    cells: list[list[MCDUCell]] = field(default_factory=list)

    @classmethod
    def blank(cls) -> MCDUFrame:
        return cls(
            cells=[
                [MCDUCell() for _ in range(MCDU_COLS)] for _ in range(MCDU_ROWS)
            ]
        )

    def __post_init__(self) -> None:
        if not self.cells:
            self.cells = [
                [MCDUCell() for _ in range(MCDU_COLS)] for _ in range(MCDU_ROWS)
            ]
        if len(self.cells) != MCDU_ROWS:
            raise ValueError(f"MCDU frame requires {MCDU_ROWS} rows")
        for row in self.cells:
            if len(row) != MCDU_COLS:
                raise ValueError(f"MCDU frame requires {MCDU_COLS} columns per row")

    def cell(self, row: int, col: int) -> MCDUCell:
        return self.cells[row][col]

    def set_char(
        self,
        row: int,
        col: int,
        char: str,
        *,
        color: int = COLOR_WHITE,
        attribute: int = ATTR_STANDARD,
    ) -> None:
        self.cells[row][col] = MCDUCell(
            char=char[:1] or " ",
            color=color,
            attribute=attribute,
        )
