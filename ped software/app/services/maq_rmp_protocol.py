"""MAQ RMP.ino Seriell-Protokoll (Desktop-Firmware v1.6).

Firmware sendet:
    IDENT:RMP CPT, v1.6 MAQ, SN:...;STATE:RUNNING;SEAT:CPT;SEAT_LABEL:...;REG:...;
    IN1:bbbbbbbb;IN2:bbbbbbbb;RT1:0;RT2:0;

IN1-Bits: 0=XFER 1=VHF1 2=VHF2 3=VHF3 4=HF1 5=SEL 6=AM 7=HF2
IN2-Bits: 0=NAV 1=VOR 2=ILS 3=MLS 4=ADF 5=ON/OFF
RT1 = innerer Encoder (Freq_SEL), RT2 = aeusserer (Freq_SEL-B)

Host sendet ausschließlich MAQ-Text (kein MobiFlight-JSON):
    LED1:bbbbbbbb; LED2:bbbbbbbb; BL:n; DISP_BL:n; DSP1:...; DSP2:...;
"""
from __future__ import annotations

import re

_IDENT_RE = re.compile(r"IDENT:\s*([^;\r\n]+)", re.IGNORECASE)
_SEAT_RE = re.compile(r"SEAT:\s*([^;\r\n]+)", re.IGNORECASE)
_SEAT_LABEL_RE = re.compile(r"SEAT_LABEL:\s*([^;\r\n]+)", re.IGNORECASE)
_IN_RE = re.compile(r"IN([12])\s*:\s*([01]{8})", re.IGNORECASE)
_RT_RE = re.compile(r"RT([12])\s*:\s*(-?\d+)", re.IGNORECASE)

RMP_BIT_TO_HARDWARE: dict[int, str] = {
    0: "IS-Keys:0",
    1: "IS-Keys:1",
    2: "IS-Keys:2",
    3: "IS-Keys:3",
    4: "IS-Keys:4",
    6: "IS-Keys:6",
    7: "IS-Keys:7",
    8: "IS-Keys:8",
    9: "IS-Keys:9",
    10: "IS-Keys:10",
    11: "IS-Keys:11",
    12: "IS-Keys:12",
    13: "IS-Keys:13",
}

RMP_ENCODER_HARDWARE = {
    1: "Freq_SEL",
    2: "Freq_SEL-B",
}

RMP_ON_SWITCH_BIT = 13


def rmp_on_switch_is_on(raw_bit_set: bool) -> bool:
    """ON/OFF — Firmware XOR (IN2 bit5) + Desktop-Panel: Host invertiert."""
    return not raw_bit_set


def _is_rmp_panel_token(panel: str) -> bool:
    """Captain (RMP) und First Officer (RMP-FO) — beide melden unterschiedliche IDENT-Token."""
    from app.services.serial_devices import canonical_module_name

    return canonical_module_name(panel) in ("RMP", "RMP-FO")


def is_rmp_maq_ident_line(line: str) -> bool:
    from app.services.maq_ident import parse_maq_ident_line

    info = parse_maq_ident_line(line)
    return info is not None and _is_rmp_panel_token(info.panel) and info.is_maq


def is_rmp_ident_line(line: str) -> bool:
    """Beliebige RMP-IDENT-Zeile (MAQ oder Eigen-Firmware)."""
    from app.services.maq_ident import parse_maq_ident_line

    info = parse_maq_ident_line(line)
    return info is not None and _is_rmp_panel_token(info.panel)


def is_rmp_maq_status_line(line: str) -> bool:
    upper = line.upper()
    if "IN1:" not in upper or "IN2:" not in upper:
        return False
    if "A0:" in upper or "POT1:" in upper or upper.startswith("PUSH;"):
        return False
    if "IN3:" in upper or "IN4:" in upper:
        return False
    return True


def parse_rmp_firmware_label(line: str) -> str:
    from app.services.maq_ident import parse_maq_ident_line

    info = parse_maq_ident_line(line)
    if info and info.firmware_version:
        return info.firmware_version
    match = _IDENT_RE.search(line)
    if not match:
        return "1.7"
    text = match.group(1)
    if "v" in text.lower():
        part = text.lower().split("v", 1)[-1].strip()
        version = part.split(",")[0].split()[0] if part else ""
        return version.strip() or "1.7"
    return "1.7"


def parse_rmp_pilot_seat(line: str) -> str:
    match = _SEAT_RE.search(line)
    if not match:
        return ""
    return match.group(1).strip().upper()


def parse_rmp_seat_label(line: str) -> str:
    match = _SEAT_LABEL_RE.search(line)
    if not match:
        return ""
    return match.group(1).strip()


def parse_rmp_input_mask(line: str) -> int | None:
    if "IN1:" not in line.upper():
        return None
    mask = 0
    found = False
    for match in _IN_RE.finditer(line):
        byte_index = int(match.group(1)) - 1
        bits = match.group(2)
        value = 0
        for ch in bits:
            value = (value << 1) | (1 if ch == "1" else 0)
        mask |= value << (byte_index * 8)
        found = True
    return mask if found else None


def _normalize_encoder_delta(delta: int) -> int:
    """Ein Detent = ein Tick — Firmware kann mehrere Quadrature-Edges sammeln."""
    if delta == 0:
        return 0
    return 1 if delta > 0 else -1


def parse_rmp_encoder_deltas(line: str) -> dict[str, int]:
    deltas: dict[str, int] = {}
    for match in _RT_RE.finditer(line):
        rt_index = int(match.group(1))
        hw = RMP_ENCODER_HARDWARE.get(rt_index)
        if hw is None:
            continue
        deltas[hw] = _normalize_encoder_delta(int(match.group(2)))
    return deltas


def coalesce_rmp_encoder_deltas(deltas: dict[str, int]) -> dict[str, int]:
    """Dual-Ring unabhängig — Innen und Außen gleichzeitig durchreichen."""
    return dict(deltas)


def build_rmp_sr_command(sr_mask: int) -> str:
    """MAQ v1.6 — nur LED1/LED2 Text, kein JSON."""
    mask = sr_mask & 0xFFFF
    led1 = (mask >> 8) & 0xFF
    led2 = mask & 0xFF
    return f"LED1:{led1:08b};\nLED2:{led2:08b};\n"


def build_rmp_sr_json(sr_mask: int) -> str:
    return build_rmp_sr_command(sr_mask)


def _rmp_bl_to_disp_bl(bl_pwm: int) -> int:
    """MAX7219 0–15 — bei Panel-PWM > 0 immer sichtbar halten."""
    bl = max(0, min(255, int(bl_pwm)))
    if bl <= 0:
        return 0
    return max(8, min(15, int(round(bl * 15 / 255))))


def build_rmp_panel_bl_command(*, bl_pwm: int) -> str:
    """Panel-Hintergrund (LED/Tasten) — MAQ BL: nur."""
    bl = max(0, min(255, int(bl_pwm)))
    return f"BL:{bl};\n"


def build_rmp_disp_bl_command(*, disp_bl: int) -> str:
    """MAX7219 Segment-Helligkeit — unabhängig von Frequenz-Updates (DSP1/DSP2)."""
    level = max(0, min(15, int(disp_bl)))
    return f"DISP_BL:{level};\n"


def build_rmp_bl_command(
    *, bl_pwm: int, light_pct: float | None = None, disp_bl: int | None = None
) -> str:
    """Komfort-Wrapper (Power-Off): Panel-BL + optional DISP_BL."""
    del light_pct
    bl = max(0, min(255, int(bl_pwm)))
    if disp_bl is None:
        disp_bl = _rmp_bl_to_disp_bl(bl)
    return build_rmp_panel_bl_command(bl_pwm=bl) + build_rmp_disp_bl_command(
        disp_bl=disp_bl
    )


def build_rmp_led3_command(*, ils: bool = False, mls: bool = False) -> str:
    """MAQ RMP.ino — nur 2 Binärzeichen (MLS|ILS), nicht 8 (sonst parseBin8=0x40)."""
    ils_ch = "1" if ils else "0"
    mls_ch = "1" if mls else "0"
    return f"LED3:{mls_ch}{ils_ch};\n"


def build_rmp_dsp_command(*, module: int, text: str) -> str:
    """MAQ DSP1/DSP2 — zuverlässiger als JSON auf Desktop-Firmware v1.6."""
    safe = (text or "").replace(";", "")[:11]
    key = "DSP1" if int(module) == 0 else "DSP2"
    return f"{key}:{safe};\n"


def build_rmp_state_command(*, online: bool) -> str:
    return f"STATE:{'01' if online else '00'};\n"


def build_rmp_dark_commands(*, clear_displays: bool = True) -> str:
    """LEDs/BL aus — STATE bleibt online (Encoder/Tasten weiter aktiv)."""
    parts = [
        "LED1:00000000;\nLED2:00000000;\n",
        build_rmp_led3_command(ils=False, mls=False),
        "BL:0;\n",
        build_rmp_disp_bl_command(disp_bl=0),
    ]
    if clear_displays:
        parts.extend(("DSP1:       ;\n", "DSP2:       ;\n"))
    return "".join(parts)


def build_rmp_power_off_commands() -> tuple[str, ...]:
    return (
        build_rmp_state_command(online=False) + build_rmp_dark_commands(clear_displays=True),
    )
