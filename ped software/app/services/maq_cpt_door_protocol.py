"""MAQ CPT_DOOR.ino Seriell-Protokoll.

Hardware-Kette (M. Quatember):
    Flood/INTEG-PCB(s) + FO-Flood-PCB
        → Flachband → Connector → CPT-DOOR-Panel (Arduino, COM/USB)
    Nur CPT-DOOR hat USB; A0/A1/A2 lesen die entfernten Potis, LED1/BL steuern
    Backlight (5916-SR + PWM) fuer die Panel-Kette.

Firmware sendet:
    IDENT:CPT_DOOR, v1.0 MAQ, SN:DOOR-xxxx;STATE:RUNNING;REG:D-A320;
    IN1:00000000;A0:512;A1:300;A2:100;

und akzeptiert:
    LED1:bbbbbbbb;   (8-Bit Shift-Register = Backlight-Enable)
    LED2:bbbbbbbb;   (bit0=DOOR_FLT LED, bit1=DOOR_OPEN LED)
    BL:0..255;       (PWM-Backlight, active-HIGH)
    REQ;  VER;  RESET;

IN1-Bits (aus CPT_DOOR.ino readInputs):
    0=LOCK 1=UNLOCK 2=VIDEO 3=DFDR_EVT 4=PNL_DOOR 5=ADIRS_PRINT
A0=FLT_LGHT_MIP (Main-Flood MAIN)  A1=INTEG LIGHT  A2=FLT_LGHT_PED (Main-Flood PED)
"""
from __future__ import annotations

import re

from app.services.feltypaede_ecam_protocol import byte_to_bin8

_IDENT_RE = re.compile(r"IDENT:\s*([^;\r\n]+)", re.IGNORECASE)
_ANALOG_RE = re.compile(r"\bA([0-9]+)\s*:\s*(\d+)", re.IGNORECASE)
_IN_RE = re.compile(r"IN([1-4])\s*:\s*([01]{1,8})", re.IGNORECASE)

# IN1-Bit -> hardware_name (muss zu cpt_door.json inputs[].hardware_name passen)
CPT_DOOR_SWITCH_BITS: dict[int, str] = {
    0: "InputShifter:0",   # LOCK
    1: "InputShifter:1",   # UNLOCK
    2: "InputShifter:2",   # VIDEO
    3: "InputShifter:3",   # DFDR_EVT
    4: "InputShifter:4",   # PNL_DOOR
    5: "InputShifter:5",   # ADIRS_PRINT
}

# Analog-Index -> hardware_name (muss zu cpt_door.json inputs[].hardware_name passen)
CPT_DOOR_ANALOG_NAMES: dict[int, str] = {
    0: "A0",   # FLT_LGHT_MIP  -> A_MIP_LIGHTING_FLOOD_MAIN
    1: "A1",   # INTEG LIGHT   -> A_MIP_LIGHTING_INTEG* + A_PED_LIGHTING_PEDESTAL
    2: "A2",   # FLT_LGHT_PED  -> A_MIP_LIGHTING_FLOOD_PEDESTAL
}

# Flachband FO→Captain→Door: phys. links/rechts oft gegen A0/A2 vertauscht.
CPT_DOOR_SWAP_FLOOD_LR = True
# SR Bit 1/2 am Ribbon: Captain- vs FO-Backlight ebenfalls oft vertauscht.
CPT_DOOR_SWAP_BL_SR_LR = True
CPT_DOOR_BL_BIT_DOOR = 0x01


def cpt_door_logical_analog_name(name: str) -> str:
    """Physischen ADC-Kanal auf logisches Poti mappen (A0↔A2)."""
    if CPT_DOOR_SWAP_FLOOD_LR:
        if name == "A0":
            return "A2"
        if name == "A2":
            return "A0"
    return name


def cpt_door_bl_bit_left() -> int:
    return 0x04 if CPT_DOOR_SWAP_BL_SR_LR else 0x02


def cpt_door_bl_bit_right() -> int:
    return 0x02 if CPT_DOOR_SWAP_BL_SR_LR else 0x04


def cpt_door_bl_all_panels_mask() -> int:
    return CPT_DOOR_BL_BIT_DOOR | cpt_door_bl_bit_left() | cpt_door_bl_bit_right()


def cpt_door_bl_flood_side_pcts(cpt_pct: float, ped_pct: float) -> tuple[float, float]:
    """Logische Flood-Werte auf phys. links/rechts (Ribbon A0=Capt, A2=PED).

    CPT_DOOR_SWAP_FLOOD_LR tauscht nur die MSFS-Zuordnung — Backlight muss wieder
    auf physische Poti-Seite zurueckgebogen werden.
    """
    left, right = cpt_pct, ped_pct
    if CPT_DOOR_SWAP_FLOOD_LR:
        left, right = right, left
    return left, right


def is_cpt_door_ident_line(line: str) -> bool:
    upper = line.upper()
    if "IDENT:" not in upper:
        return False
    return "CPT_DOOR" in upper or "CPT-DOOR" in upper or "DOOR-" in upper


def is_cpt_door_status_line(line: str) -> bool:
    upper = line.upper()
    return "IN1:" in upper and "A0:" in upper


def parse_cpt_door_firmware_label(line: str) -> str:
    match = _IDENT_RE.search(line)
    if not match:
        return "1.0"
    text = match.group(1)
    if "v" in text.lower():
        part = text.lower().split("v", 1)[-1].strip()
        version = part.split(",")[0].split()[0] if part else ""
        return version.strip() or "1.0"
    return "1.0"


def parse_cpt_door_input_mask(line: str) -> int | None:
    """IN1[..IN4] (MSB-first bin8) -> 32-Bit-Maske. Nur IN1 nötig.

    Anders als der Feltypaede-Parser braucht CPT_DOOR kein IN2.
    """
    if "IN1:" not in line.upper():
        return None
    mask = 0
    found = False
    for match in _IN_RE.finditer(line):
        byte_index = int(match.group(1)) - 1
        bits = match.group(2)
        value = 0
        for ch in bits:  # MSB-first
            value = (value << 1) | (1 if ch == "1" else 0)
        mask |= value << (byte_index * 8)
        found = True
    return mask if found else None


def parse_cpt_door_analog(line: str) -> dict[str, int]:
    """A0:..;A1:..;A2:.. -> {"A0": int, "A1": int, "A2": int}."""
    values: dict[str, int] = {}
    for match in _ANALOG_RE.finditer(line):
        index = int(match.group(1))
        name = CPT_DOOR_ANALOG_NAMES.get(index)
        if name is not None:
            values[name] = int(match.group(2))
    return values


def build_cpt_door_command(*, led1: int = 0, led2: int = 0, bl: int = 0) -> str:
    return (
        f"LED1:{byte_to_bin8(led1 & 0xFF)};"
        f"LED2:{byte_to_bin8(led2 & 0xFF)};"
        f"BL:{max(0, min(255, int(bl)))};"
        "\n"
    )
