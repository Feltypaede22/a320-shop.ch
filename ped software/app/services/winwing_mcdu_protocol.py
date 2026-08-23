"""Winwing MCDU wire protocol (MCDU-32 / cduhub + community reverse engineering)."""

from __future__ import annotations

from app.models.mcdu import (
    ATTR_SMALL,
    COLOR_AMBER,
    COLOR_CYAN,
    COLOR_GREEN,
    COLOR_MAGENTA,
    COLOR_RED,
    COLOR_WHITE,
    MCDU_COLS,
    MCDU_ROWS,
    MCDUCell,
    MCDUFrame,
)

HID_OUTPUT_REPORT_CONTROL = 0x02
HID_OUTPUT_REPORT_DISPLAY = 0xF0
HID_OUTPUT_REPORT_TEXT = 0xF2
HID_PACKET_SIZE = 64
CONTROL_HEADER = bytes([0x32, 0xBB, 0x00, 0x00, 0x03, 0x49])
F2_CHUNK_SIZE = 63

# MCDU-32 init sequence from cduhub (uses 0x5F63, not alha847's 0x7672).
_DISPLAY_INIT_F0_HEX: tuple[str, ...] = (
    "f000013832bb00001e0100005f633100000000000032bb0000180100005f6331000008000000340018000e00180032bb0000190100005f633100000e00000000",
    "f0000238000000010005000000020000000000000032bb0000190100005f633100000e000000010006000000030000000000000032bb00001901000000000000",
    "f00003385f633100000e0000000200000000ff040000000000000032bb0000190100005f633100000e000000020000a5ffff050000000000000032bb00000000",
    "f00004380000190100005f633100000e0000000200ffffffff060000000000000032bb0000190100005f633100000e0000000200ffff00ff0700000000000000",
    "f00005380000000032bb0000190100005f633100000e00000002003dff00ff080000000000000032bb0000190100005f633100000e0000000200ff6300000000",
    "f0000638ffff090000000000000032bb0000190100005f633100000e00000002000000ffff0a0000000000000032bb0000190100005f633100000e0000000000",
    "f00007380000020000ffffff0b0000000000000032bb0000190100005f633100000e0000000200425c61ff0c0000000000000032bb0000190100005f00000000",
    "f0000838633100000e0000000200777777ff0d0000000000000032bb0000190100005f633100000e00000002005e7379ff0e0000000000000032bb0000000000",
    "f000093800190100005f633100000e0000000300000000ff0f0000000000000032bb0000190100005f633100000e000000030000a5ffff100000000000000000",
    "f0000a3800000032bb0000190100005f633100000e0000000300ffffffff110000000000000032bb0000190100005f633100000e0000000300ffff0000000000",
    "f0000b38ff120000000000000032bb0000190100005f633100000e00000003003dff00ff130000000000000032bb0000190100005f633100000e000000000000",
    "f0000c38000300ff63ffff140000000000000032bb0000190100005f633100000e00000003000000ffff150000000000000032bb0000190100005f6300000000",
    "f0000d383100000e000000030000ffffff160000000000000032bb0000190100005f633100000e0000000300425c61ff170000000000000032bb000000000000",
    "f0000e38190100005f633100000e0000000300777777ff180000000000000032bb0000190100005f633100000e00000003005e7379ff19000000000000000000",
    "f0000f38000032bb0000190100005f633100000e0000000400000000001a0000000000000032bb0000190100005f633100000e00000004000100000000000000",
    "f00010381b0000000000000032bb0000190100005f633100000e0000000400020000001c0000000000000032bb00001a0100005f633100000100000000000000",
    "f00011120232bb00001c0100005f6331000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
)

DISPLAY_INIT_F0_PACKETS: tuple[bytes, ...] = tuple(
    bytes.fromhex(packet) for packet in _DISPLAY_INIT_F0_HEX
)

_SPECIAL_CHAR_BYTES: dict[str, list[int]] = {
    "\u2190": [0xE2, 0x86, 0x90],
    "\u2191": [0xE2, 0x86, 0x91],
    "\u2192": [0xE2, 0x86, 0x92],
    "\u2193": [0xE2, 0x86, 0x93],
    "\u00b0": [0xC2, 0xB0],
    "\u2610": [0xE2, 0x98, 0x90],
    "\u0394": [0xCE, 0x94],
}

# WinWing colour ordinals (cduhub ColourExtensions.ToWinWingColourOrdinal).
_COLOR_ORDINAL: dict[int, int] = {
    COLOR_WHITE: 2,
    COLOR_AMBER: 1,
    COLOR_CYAN: 3,
    COLOR_GREEN: 4,
    COLOR_MAGENTA: 5,
    COLOR_RED: 6,
}


def build_control_packet(subcmd: int, value: int) -> bytes:
    packet = bytearray(HID_PACKET_SIZE)
    packet[0] = HID_OUTPUT_REPORT_CONTROL
    packet[1:7] = CONTROL_HEADER
    packet[7] = subcmd & 0xFF
    packet[8] = value & 0xFF
    return bytes(packet)


def build_probe_packet() -> bytes:
    return build_control_packet(0x00, 0x00)


def percent_to_byte(percent: float) -> int:
    clamped = max(0.0, min(100.0, percent))
    return int(round(clamped * 255.0 / 100.0))


def _next_multiple(value: int, step: int) -> int:
    return ((value + step - 1) // step) * step


def _char_bytes(char: str) -> list[int]:
    if not char:
        return [ord(" ")]
    if char in _SPECIAL_CHAR_BYTES:
        return list(_SPECIAL_CHAR_BYTES[char])
    return list(char.encode("utf-8"))


def _cell_style(cell: MCDUCell, *, position: int, total_cells: int) -> tuple[int, int]:
    ordinal = _COLOR_ORDINAL.get(cell.color, 2)
    code = ordinal * 0x21
    if cell.attribute == ATTR_SMALL:
        code += 0x016B
    if position == 0:
        code += 1
    elif position == total_cells - 1:
        code += 2
    return code & 0xFF, (code >> 8) & 0xFF


def _cell_to_payload(cell: MCDUCell, *, position: int, total_cells: int) -> list[int]:
    style_lo, style_hi = _cell_style(cell, position=position, total_cells=total_cells)
    payload = [style_lo, style_hi]
    payload.extend(_char_bytes(cell.char))
    return payload


def frame_to_f2_packets(frame: MCDUFrame) -> list[bytes]:
    total_cells = MCDU_ROWS * MCDU_COLS
    payload = bytearray()
    position = 0
    for row in range(MCDU_ROWS):
        for col in range(MCDU_COLS):
            payload.extend(
                _cell_to_payload(
                    frame.cell(row, col),
                    position=position,
                    total_cells=total_cells,
                )
            )
            position += 1

    if len(payload) % F2_CHUNK_SIZE != 0:
        payload.extend(
            b"\x00" * (_next_multiple(len(payload), F2_CHUNK_SIZE) - len(payload))
        )

    packets: list[bytes] = []
    for offset in range(0, len(payload), F2_CHUNK_SIZE):
        packet = bytearray(HID_PACKET_SIZE)
        packet[0] = HID_OUTPUT_REPORT_TEXT
        chunk = payload[offset : offset + F2_CHUNK_SIZE]
        packet[1 : 1 + len(chunk)] = chunk
        packets.append(bytes(packet))
    return packets
