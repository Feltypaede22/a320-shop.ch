"""WinWing FCU / EFIS 7-Segment-Protokoll (mcdu-dotnet / WinWing FcuAndEfis README)."""

from __future__ import annotations

import time
from typing import Callable

_lcd_sequence = 0


def _next_sequence() -> tuple[int, int]:
    global _lcd_sequence
    _lcd_sequence = (_lcd_sequence + 1) & 0xFFFF
    return (_lcd_sequence >> 8) & 0xFF, _lcd_sequence & 0xFF

SEGMENT_MAP: dict[str, int] = {
    "0": 0xFA,
    "1": 0x60,
    "2": 0xD6,
    "3": 0xF4,
    "4": 0x6C,
    "5": 0xBC,
    "6": 0xBE,
    "7": 0xE0,
    "8": 0xFE,
    "9": 0xFC,
    "A": 0xEE,
    "B": 0xFE,
    "C": 0x9A,
    "D": 0x76,
    "E": 0x9E,
    "F": 0x8E,
    "G": 0xBE,
    "H": 0x6E,
    "I": 0x60,
    "J": 0x70,
    "K": 0x0E,
    "L": 0x1A,
    "M": 0xA6,
    "N": 0x26,
    "O": 0xFA,
    "P": 0xCE,
    "Q": 0xEC,
    "R": 0x06,
    "S": 0xBC,
    "T": 0x1E,
    "U": 0x7A,
    "V": 0x32,
    "W": 0x58,
    "X": 0x6E,
    "Y": 0x7C,
    "Z": 0xD6,
    "-": 0x04,
    "#": 0x36,
    "/": 0x60,
    "\\": 0xA0,
    " ": 0x00,
}

LCD_INIT_PACKET = bytes(
    [
        0xF0,
        0x02,
        *([0x00] * 62),
    ]
)


def _fix_digits(value: str, length: int) -> str:
    """Zero-pad numerische FCU-Werte (schenlap: string_fix_length mit '0')."""
    text = str(value).upper().strip()
    if not text or set(text) <= {"-", " "}:
        return ("-" * length)[:length]
    digits = "".join(ch for ch in text if ch.isdigit())
    if digits:
        return f"{int(digits):0{length}d}"[-length:]
    return text.rjust(length, "0")[:length]


def _fix_length(value: str, length: int) -> str:
    return _fix_digits(value, length)


def _digits_normal(count: int, text: str) -> list[int]:
    fixed = _fix_length(text, count)
    values = [0] * count
    for index, char in enumerate(fixed):
        values[count - 1 - index] = SEGMENT_MAP.get(char, 0x00)
    return values


def _digits_swapped(count: int, text: str) -> list[int]:
    """FCU 7-segment encoding with WinWing nibble swapping (HDG, ALT, VS displays).

    Reverse-engineered protocol from schenlap/winwing_fcu:
    1. Build raw segment bytes (rightmost char = index 0)
    2. Append one zero byte → count+1 elements
    3. Swap nibbles of all bytes
    4. Redistribute high nibbles upward through the array
    Returns count+1 elements; caller combines last alt byte with first vs byte.
    """
    d = _digits_normal(count, text)
    d.append(0)

    for i in range(len(d)):
        d[i] = (d[i] & 0x0F) << 4 | (d[i] & 0xF0) >> 4

    for i in range(len(d) - 1):
        d[count - i] = (d[count - i] & 0x0F) | (d[count - 1 - i] & 0xF0)
        d[count - 1 - i] = d[count - 1 - i] & 0x0F

    return d


def _digits_efis(count: int, text: str) -> list[int]:
    """EFIS-Baro: schenlap data_from_string_swapped_efis."""
    raw = _digits_normal(count, text)
    result = [0] * count
    for i in range(len(raw)):
        n = 0
        n |= 0x01 if raw[i] & 0x08 else 0
        n |= 0x02 if raw[i] & 0x04 else 0
        n |= 0x04 if raw[i] & 0x02 else 0
        n |= 0x08 if raw[i] & 0x10 else 0
        n |= 0x10 if raw[i] & 0x80 else 0
        n |= 0x20 if raw[i] & 0x40 else 0
        n |= 0x40 if raw[i] & 0x20 else 0
        n |= 0x80 if raw[i] & 0x01 else 0
        result[i] = n
    return result


_FCU_HDR_TAIL = (0xFF, 0xFF, 0x02)


def build_led_packet(component_hi: int, component_lo: int, led_id: int, brightness: int) -> bytes:
    level = max(0, min(255, int(brightness)))
    # Status-LEDs (AP1, FD, LS …) erwarten 0/1 — nicht Helligkeit 180 (schenlap/mcdu-dotnet)
    if led_id not in (0, 1):
        level = 1 if level > 0 else 0
    return bytes(
        [
            0x02,
            component_lo,
            component_hi,
            0x00,
            0x00,
            0x03,
            0x49,
            led_id & 0xFF,
            level,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
        ]
    )


# schenlap/winwing_fcu Flag-Byte-Indizes (Byte-Enum)
_FLAG_H0 = 0
_FLAG_H3 = 1
_FLAG_A0 = 2
_FLAG_A1 = 3
_FLAG_A2 = 4
_FLAG_A3 = 5
_FLAG_A4 = 6
_FLAG_A5 = 7
_FLAG_V2 = 8
_FLAG_V3 = 9
_FLAG_V0 = 10
_FLAG_V1 = 11
_FLAG_S1 = 12
_FLAG_EFISR_B0 = 13
_FLAG_EFISR_B2 = 14
_FLAG_EFISL_B0 = 15
_FLAG_EFISL_B2 = 16


def _build_fcu_flag_bytes(
    speed: str,
    heading: str,
    altitude: str,
    vertical_speed: str,
) -> list[int]:
    """Annunciator-Bits — ohne diese fehlen Nullen/Labels auf der Hardware."""
    bl = [0] * 17

    def _set(idx: int, mask: int, on: bool) -> None:
        if on:
            bl[idx] |= mask

    spd_managed = speed.strip().startswith("-")
    hdg_managed = heading.strip().startswith("-")
    alt_managed = altitude.strip().startswith("-")
    vs_managed = vertical_speed.strip().startswith("-")

    _set(_FLAG_S1, 0x08, not spd_managed)
    _set(_FLAG_H3, 0x02, spd_managed)
    _set(_FLAG_H3, 0x04, False)  # MACH — Fenix liefert meist Knoten

    _set(_FLAG_H0, 0x80, not hdg_managed)
    _set(_FLAG_H0, 0x10, hdg_managed)
    _set(_FLAG_H0, 0x20, True)   # LAT (schenlap default)
    _set(_FLAG_H0, 0x40, False)  # TRK

    _set(_FLAG_A5, 0x08, False)
    _set(_FLAG_A5, 0x04, not vs_managed)
    _set(_FLAG_A4, 0x10, True)   # ALT label
    _set(_FLAG_A0, 0x10, True)   # V/S horizontal bar
    _set(_FLAG_A2, 0x10, True)   # LVL CH
    _set(_FLAG_A3, 0x10, True)   # LVL CH left
    _set(_FLAG_A1, 0x10, True)   # LVL CH right
    _set(_FLAG_V1, 0x10, alt_managed)
    _set(_FLAG_V0, 0x40, not vs_managed)
    return bl


def _build_efis_flag_bytes(
    side: str,
    *,
    std: bool = False,
    hpa: bool = True,
) -> list[int]:
    bl = [0] * 17
    flag_b0 = _FLAG_EFISL_B0 if side.upper() == "L" else _FLAG_EFISR_B0
    flag_b2 = _FLAG_EFISL_B2 if side.upper() == "L" else _FLAG_EFISR_B2
    if not std:
        bl[flag_b0] |= 0x02  # QNH
    if not hpa and not std:
        bl[flag_b2] |= 0x80  # inHg-Dezimalpunkt
    return bl


def build_null_f0_packet() -> bytes:
    seq_hi, seq_lo = _next_sequence()
    packet = bytearray(64)
    packet[0] = 0xF0
    packet[1] = seq_hi
    packet[2] = seq_lo
    return bytes(packet)


def build_fcu_lcd_packets(
    speed: str,
    heading: str,
    altitude: str,
    vertical_speed: str,
) -> tuple[bytes, bytes]:
    seq_hi, seq_lo = _next_sequence()
    speed_digits = _digits_normal(3, _fix_digits(speed, 3))
    heading_digits = _digits_swapped(3, _fix_digits(heading, 3))
    alt_digits = _digits_swapped(5, _fix_digits(altitude, 5))
    vs_digits = _digits_swapped(4, _fix_digits(vertical_speed, 4))
    bl = _build_fcu_flag_bytes(speed, heading, altitude, vertical_speed)

    data_packet = bytes(
        [
            0xF0,
            seq_hi,
            seq_lo,
            0x31,
            0x10,
            0xBB,
            0x00,
            0x00,
            0x02,
            0x01,
            0x00,
            0x00,
            *_FCU_HDR_TAIL,
            0x00,
            0x00,
            0x20,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            speed_digits[2],
            speed_digits[1] | bl[_FLAG_S1],
            speed_digits[0],
            (heading_digits[3] if len(heading_digits) > 3 else 0) | bl[_FLAG_H3],
            heading_digits[2] if len(heading_digits) > 2 else 0,
            heading_digits[1] if len(heading_digits) > 1 else 0,
            (heading_digits[0] if len(heading_digits) > 0 else 0) | bl[_FLAG_H0],
            (alt_digits[5] if len(alt_digits) > 5 else 0) | bl[_FLAG_A5],
            (alt_digits[4] if len(alt_digits) > 4 else 0) | bl[_FLAG_A4],
            (alt_digits[3] if len(alt_digits) > 3 else 0) | bl[_FLAG_A3],
            (alt_digits[2] if len(alt_digits) > 2 else 0) | bl[_FLAG_A2],
            (alt_digits[1] if len(alt_digits) > 1 else 0) | bl[_FLAG_A1],
            (alt_digits[0] if len(alt_digits) > 0 else 0)
            | (vs_digits[4] if len(vs_digits) > 4 else 0)
            | bl[_FLAG_A0],
            (vs_digits[3] if len(vs_digits) > 3 else 0) | bl[_FLAG_V3],
            (vs_digits[2] if len(vs_digits) > 2 else 0) | bl[_FLAG_V2],
            (vs_digits[1] if len(vs_digits) > 1 else 0) | bl[_FLAG_V1],
            (vs_digits[0] if len(vs_digits) > 0 else 0) | bl[_FLAG_V0],
            *([0x00] * 22),
        ]
    )
    commit_hi, commit_lo = _next_sequence()
    commit_packet = bytes(
        [
            0xF0,
            commit_hi,
            commit_lo,
            0x11,
            0x10,
            0xBB,
            0x00,
            0x00,
            0x03,
            0x01,
            0x00,
            0x00,
            *_FCU_HDR_TAIL,
            0x00,
            0x00,
            0x00,
            *([0x00] * 46),
        ]
    )
    return data_packet, commit_packet


def build_efis_lcd_packet(
    side: str,
    baro_text: str,
    *,
    std: bool = False,
    hpa: bool = True,
) -> bytes:
    """EFIS F0 — schenlap/winwing_fcu (0x1A, nicht mcdu 0x2B)."""
    seq_hi, seq_lo = _next_sequence()
    component_lo = 0x0D if side.upper() == "L" else 0x0E
    baro = baro_text.upper().strip()
    if baro in {"STD", "STD."}:
        baro = "STD "
        std = True
    else:
        baro = _fix_digits(baro, 4)
    digits = _digits_efis(4, baro)
    bl = _build_efis_flag_bytes(side, std=std, hpa=hpa)
    flag_b0 = _FLAG_EFISL_B0 if side.upper() == "L" else _FLAG_EFISR_B0
    flag_b2 = _FLAG_EFISL_B2 if side.upper() == "L" else _FLAG_EFISR_B2
    return bytes(
        [
            0xF0,
            seq_hi,
            seq_lo,
            0x1A,
            component_lo,
            0xBF,
            0x00,
            0x00,
            0x02,
            0x01,
            0x00,
            0x00,
            0xFF,
            0xFF,
            0x1D,
            0x00,
            0x00,
            0x09,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            digits[3] if len(digits) > 3 else 0,
            (digits[2] if len(digits) > 2 else 0) | bl[flag_b2],
            digits[1] if len(digits) > 1 else 0,
            digits[0] if len(digits) > 0 else 0,
            bl[flag_b0],
            0x0E,
            0xBF,
            0x00,
            0x00,
            0x03,
            0x01,
            0x00,
            0x00,
            0x4C,
            0x0C,
            0x1D,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
        ]
    )


def send_fcu_lcd(
    write_report: Callable[[bytes], None],
    speed: str,
    heading: str,
    altitude: str,
    vertical_speed: str,
) -> int:
    data_packet, commit_packet = build_fcu_lcd_packets(
        speed,
        heading,
        altitude,
        vertical_speed,
    )
    write_report(data_packet)
    time.sleep(0.005)
    write_report(commit_packet)
    return 2


def send_efis_lcd(
    write_report: Callable[[bytes], None],
    side: str,
    text: str,
    *,
    std: bool = False,
    hpa: bool = True,
) -> int:
    write_report(build_efis_lcd_packet(side, text, std=std, hpa=hpa))
    time.sleep(0.005)
    return 1
