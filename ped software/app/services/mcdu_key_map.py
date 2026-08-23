"""Winwing MCDU button names → Fenix LVar keys."""

from __future__ import annotations

WINWING_TO_FENIX_SUFFIX: dict[str, str] = {
    "L1": "LSK1L",
    "L2": "LSK2L",
    "L3": "LSK3L",
    "L4": "LSK4L",
    "L5": "LSK5L",
    "L6": "LSK6L",
    "R1": "LSK1R",
    "R2": "LSK2R",
    "R3": "LSK3R",
    "R4": "LSK4R",
    "R5": "LSK5R",
    "R6": "LSK6R",
    "DIR": "DIR",
    "PROG": "PROG",
    "PERF": "PERF",
    "INIT": "INIT",
    "DATA": "DATA",
    "F-PLN": "FPLN",
    "RAD_NAV": "RAD_NAV",
    "FUEL_PRED": "FUEL_PRED",
    "SEC_F-PLN": "SEC_FPLN",
    "ATC_COMM": "ATC_COM",
    "MCDU_MENU": "MENU",
    "BRT": "BRT",
    "DIM": "DIM",
    "AIRPORT": "AIRPORT",
    "PLUSMINUS": "PM",
    "SLASH": "SLASH",
    "UP": "ARROW_UP",
    "DOWN": "ARROW_DOWN",
    "LEFT": "ARROW_LEFT",
    "RIGHT": "ARROW_RIGHT",
    "CLR": "CLEAR",
    "SP": "SPACE",
    "OVFY": "OVFLY",
    "DOT": "DOT",
    "SLASH": "SLASH",
    "0": "0",
    "1": "1",
    "2": "2",
    "3": "3",
    "4": "4",
    "5": "5",
    "6": "6",
    "7": "7",
    "8": "8",
    "9": "9",
    "A": "A",
    "B": "B",
    "C": "C",
    "D": "D",
    "E": "E",
    "F": "F",
    "G": "G",
    "H": "H",
    "I": "I",
    "J": "J",
    "K": "K",
    "L": "L",
    "M": "M",
    "N": "N",
    "O": "O",
    "P": "P",
    "Q": "Q",
    "R": "R",
    "S": "S",
    "T": "T",
    "U": "U",
    "V": "V",
    "W": "W",
    "X": "X",
    "Y": "Y",
    "Z": "Z",
}


def cdu_index_for_mode(mode: str) -> int:
    normalized = mode.strip().upper()
    if normalized in {"CO-PILOT", "COPILOT", "FO"}:
        return 2
    return 1


def lvar_for_button(button_name: str, *, cdu_index: int = 1) -> str | None:
    suffix = WINWING_TO_FENIX_SUFFIX.get(button_name.strip().upper())
    if suffix is None:
        return None
    return f"S_CDU{cdu_index}_KEY_{suffix}"
