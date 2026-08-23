"""WinWing FCU / EFIS HID input parser (cduhub KeyboardMap compatible)."""

from __future__ import annotations

from dataclasses import dataclass

REPORT_CODE = 0x01
PACKET_LENGTH = 25
KEY_BYTE_RANGE = range(1, 13)


@dataclass(frozen=True)
class FcuKeyBinding:
    name: str
    flag: int
    offset: int


# Ported from McduDotNet.WinWing.FcuAndEfis.KeyboardMap
FCU_KEY_BINDINGS: tuple[FcuKeyBinding, ...] = (
    FcuKeyBinding("FcuSpdMach", 0x01, 1),
    FcuKeyBinding("FcuLoc", 0x02, 1),
    FcuKeyBinding("FcuHdgTrkVsFpa", 0x04, 1),
    FcuKeyBinding("FcuAp1", 0x08, 1),
    FcuKeyBinding("FcuAp2", 0x10, 1),
    FcuKeyBinding("FcuAThr", 0x20, 1),
    FcuKeyBinding("FcuExped", 0x40, 1),
    FcuKeyBinding("FcuMetricAlt", 0x80, 1),
    FcuKeyBinding("FcuAppr", 0x01, 2),
    FcuKeyBinding("FcuSpdDec", 0x02, 2),
    FcuKeyBinding("FcuSpdInc", 0x04, 2),
    FcuKeyBinding("FcuSpdPush", 0x08, 2),
    FcuKeyBinding("FcuSpdPull", 0x10, 2),
    FcuKeyBinding("FcuHdgDec", 0x20, 2),
    FcuKeyBinding("FcuHdgInc", 0x40, 2),
    FcuKeyBinding("FcuHdgPush", 0x80, 2),
    FcuKeyBinding("FcuHdgPull", 0x01, 3),
    FcuKeyBinding("FcuAltDec", 0x02, 3),
    FcuKeyBinding("FcuAltInc", 0x04, 3),
    FcuKeyBinding("FcuAltPush", 0x08, 3),
    FcuKeyBinding("FcuAltPull", 0x10, 3),
    FcuKeyBinding("FcuVsDec", 0x20, 3),
    FcuKeyBinding("FcuVsInc", 0x40, 3),
    FcuKeyBinding("FcuVsPush", 0x80, 3),
    FcuKeyBinding("FcuVsPull", 0x01, 4),
    FcuKeyBinding("FcuAlt100", 0x02, 4),
    FcuKeyBinding("FcuAlt1000", 0x04, 4),
    FcuKeyBinding("LeftFd", 0x01, 5),
    FcuKeyBinding("LeftLs", 0x02, 5),
    FcuKeyBinding("LeftCstr", 0x04, 5),
    FcuKeyBinding("LeftWpt", 0x08, 5),
    FcuKeyBinding("LeftVorD", 0x10, 5),
    FcuKeyBinding("LeftNdb", 0x20, 5),
    FcuKeyBinding("LeftArpt", 0x40, 5),
    FcuKeyBinding("LeftBaroPush", 0x80, 5),
    FcuKeyBinding("LeftBaroPull", 0x01, 6),
    FcuKeyBinding("LeftBaroDec", 0x02, 6),
    FcuKeyBinding("LeftBaroInc", 0x04, 6),
    FcuKeyBinding("LeftInHg", 0x08, 6),
    FcuKeyBinding("LeftHPa", 0x10, 6),
    FcuKeyBinding("LeftModeLs", 0x20, 6),
    FcuKeyBinding("LeftModeVor", 0x40, 6),
    FcuKeyBinding("LeftModeNav", 0x80, 6),
    FcuKeyBinding("LeftModeArc", 0x01, 7),
    FcuKeyBinding("LeftModePlan", 0x02, 7),
    FcuKeyBinding("LeftRange10", 0x04, 7),
    FcuKeyBinding("LeftRange20", 0x08, 7),
    FcuKeyBinding("LeftRange40", 0x10, 7),
    FcuKeyBinding("LeftRange80", 0x20, 7),
    FcuKeyBinding("LeftRange160", 0x40, 7),
    FcuKeyBinding("LeftRange320", 0x80, 7),
    FcuKeyBinding("LeftNeedle1Adf", 0x01, 8),
    FcuKeyBinding("LeftNeedle1Off", 0x02, 8),
    FcuKeyBinding("LeftNeedle1Vor", 0x04, 8),
    FcuKeyBinding("LeftNeedle2Adf", 0x08, 8),
    FcuKeyBinding("LeftNeedle2Off", 0x10, 8),
    FcuKeyBinding("LeftNeedle2Vor", 0x20, 8),
    FcuKeyBinding("RightFd", 0x01, 9),
    FcuKeyBinding("RightLs", 0x02, 9),
    FcuKeyBinding("RightCstr", 0x04, 9),
    FcuKeyBinding("RightWpt", 0x08, 9),
    FcuKeyBinding("RightVorD", 0x10, 9),
    FcuKeyBinding("RightNdb", 0x20, 9),
    FcuKeyBinding("RightArpt", 0x40, 9),
    FcuKeyBinding("RightBaroPush", 0x80, 9),
    FcuKeyBinding("RightBaroPull", 0x01, 10),
    FcuKeyBinding("RightBaroDec", 0x02, 10),
    FcuKeyBinding("RightBaroInc", 0x04, 10),
    FcuKeyBinding("RightInHg", 0x08, 10),
    FcuKeyBinding("RightHPa", 0x10, 10),
    FcuKeyBinding("RightModeLs", 0x20, 10),
    FcuKeyBinding("RightModeVor", 0x40, 10),
    FcuKeyBinding("RightModeNav", 0x80, 10),
    FcuKeyBinding("RightModeArc", 0x01, 11),
    FcuKeyBinding("RightModePlan", 0x02, 11),
    FcuKeyBinding("RightRange10", 0x04, 11),
    FcuKeyBinding("RightRange20", 0x08, 11),
    FcuKeyBinding("RightRange40", 0x10, 11),
    FcuKeyBinding("RightRange80", 0x20, 11),
    FcuKeyBinding("RightRange160", 0x40, 11),
    FcuKeyBinding("RightRange320", 0x80, 11),
    FcuKeyBinding("RightNeedle1Vor", 0x01, 12),
    FcuKeyBinding("RightNeedle1Off", 0x02, 12),
    FcuKeyBinding("RightNeedle1Adf", 0x04, 12),
    FcuKeyBinding("RightNeedle2Vor", 0x08, 12),
    FcuKeyBinding("RightNeedle2Off", 0x10, 12),
    FcuKeyBinding("RightNeedle2Adf", 0x20, 12),
)


class FcuKeyParser:
    def __init__(self) -> None:
        self._previous = bytearray(PACKET_LENGTH)

    def diff(self, report: bytes) -> list[tuple[str, bool]]:
        if len(report) < 2:
            return []

        # WinWing FCU sendet mehrere Report-Typen auf demselben HID-Interface:
        #   0x01 = Button-Status (die einzigen echten Tastenzustandsberichte)
        #   0x02 = Encoder/Achsen-Daten (andere Byte-Belegung, KEIN Button-Format)
        #   0xF0 = Sequenz-Zähler (Byte 1 = 0x01 zufällig, aber KEIN Button-Format)
        # WICHTIG: Nur report[0] == 0x01 sind echte Button-Reports!
        # (0xF0-Reports haben report[1] == 0x01, dürfen aber NICHT verarbeitet werden)
        if report[0] != REPORT_CODE:
            return []

        current = bytearray(PACKET_LENGTH)
        current[: min(len(report), PACKET_LENGTH)] = report[:PACKET_LENGTH]
        events: list[tuple[str, bool]] = []
        for binding in FCU_KEY_BINDINGS:
            if binding.offset >= len(current):
                continue
            pressed = bool(current[binding.offset] & binding.flag)
            was_pressed = bool(self._previous[binding.offset] & binding.flag)
            if pressed != was_pressed:
                events.append((binding.name, pressed))

        self._previous[:] = current
        return events
