"""MAQ ATC.ino Seriell-Protokoll (IDENT / IN1-3 / LED1-2 / BL / DSP1-3 / STATE)."""
from __future__ import annotations

import re

from app.services.feltypaede_ecam_protocol import byte_to_bin8, parse_input_mask

_IDENT_RE = re.compile(r"IDENT:\s*([^;\r\n]+)", re.IGNORECASE)

# IN1 bits 0-7 + IN2 bits 0-7 → InputShifter:0-15
MAQ_ATC_SHIFTER_BITS = frozenset(range(16))

# IN3 im 32-Bit-Mask (IN1=0..7, IN2=8..15, IN3=16..23) → direkte Taster
MAQ_ATC_DIRECT_BITS: dict[int, str] = {
    19: "IDENT",
    20: "MS_AUTO",
    21: "CLR",
    22: "MS_STBY",
    18: "XPDR_1",
    17: "ALT_RPTG_ON",
    16: "ALT_RPTG_OFF",
}


def is_maq_atc_ident_line(line: str) -> bool:
    upper = line.upper()
    if "IDENT:" not in upper:
        return False
    if "ATC" not in upper:
        return False
    return "MAQ" in upper or "V1" in upper or "V 1" in upper


def parse_maq_atc_firmware_label(line: str) -> str:
    match = _IDENT_RE.search(line)
    if not match:
        return "1.1"
    text = match.group(1)
    if "v" in text.lower():
        part = text.lower().split("v", 1)[-1].strip()
        version = part.split(",")[0].split()[0] if part else ""
        return version.strip() or "1.1"
    return "1.1"


def maq_atc_status_mask(line: str) -> int | None:
    return parse_input_mask(line)


def build_maq_atc_command(
    *,
    led1: int = 0,
    atc_fail: bool = False,
    bl: int = 0,
    dsp1: str = "",
    dsp2: int = 4,
    dsp3: str = "",
    online: bool = True,
) -> str:
    led2 = 0x01 if atc_fail else 0x00
    d1 = (dsp1 or "    ")[:4].ljust(4)
    d3 = (dsp3 or "    ")[:4].ljust(4)
    dsp2_val = max(0, min(4, int(dsp2)))
    state = "01" if online else "00"
    return (
        f"LED1:{byte_to_bin8(led1 & 0xFF)};"
        f"LED2:{byte_to_bin8(led2)};"
        f"BL:{max(0, min(255, int(bl)))};"
        f"DSP1:{d1};"
        f"DSP2:{dsp2_val};"
        f"DSP3:{d3};"
        f"STATE:{state};"
        "\n"
    )

