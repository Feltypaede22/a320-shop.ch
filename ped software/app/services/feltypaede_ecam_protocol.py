"""Feltypaede ECAM Serial-Protokoll (IDENT / LED1-4 / IN1-4 / POT1-2)."""
from __future__ import annotations

import re

_IDENT_RE = re.compile(r"IDENT:\s*([^;\r\n]+)", re.IGNORECASE)
_POT_RE = re.compile(r"POT([12]):(\d+)", re.IGNORECASE)
_IN_RE = re.compile(r"IN([1-4]):([01]{8})", re.IGNORECASE)


def is_feltypaede_ident_line(line: str) -> bool:
    upper = line.upper()
    if "IDENT:" not in upper:
        return False
    return any(
        token in upper
        for token in (
            "ECAM",
            "FELTYPAEDE",
            "MAQ",
            "PED-ECAM",
            "ENG-START",
            "PED-ENG",
            "ATC",
            "ACP",
            "PED-ACP",
            "CHRONO",
            "AUTOBRAKE",
        )
    )


def is_feltypaede_push_line(line: str) -> bool:
    upper = line.upper()
    return upper.startswith("PUSH;") or (
        "POT1:" in upper and "IN1:" not in upper and "IN2:" not in upper
    )


def is_feltypaede_firmware_push(line: str) -> bool:
    upper = line.upper()
    return "PUSH" in upper and ("V3" in upper or "3.0" in upper)


def is_feltypaede_status_line(line: str) -> bool:
    upper = line.upper()
    if is_feltypaede_push_line(line):
        return "IN1:" in upper and "IN2:" in upper
    return "IN1:" in upper and "IN2:" in upper


def is_acp_mux_status_line(line: str) -> bool:
    """ACP v2.x MUX-only fallback frames (no IN1/IN2 shift-register mask)."""
    if is_feltypaede_status_line(line):
        return False
    upper = line.upper()
    if "MUX" not in upper:
        return False
    return bool(re.search(r"(?:^|;|\s)MUX\d+:", line, re.IGNORECASE))


def is_feltypaede_protocol_line(line: str) -> bool:
    """Feltypaede-Zeile oder Fragment (z. B. nur ;IN3:… ohne IN1/IN2)."""
    if is_feltypaede_ident_line(line) or is_feltypaede_status_line(line):
        return True
    upper = line.upper()
    return any(
        token in upper
        for token in (
            "IN1:",
            "IN2:",
            "IN3:",
            "IN4:",
            "POT1:",
            "POT2:",
            "LED1:",
            "LED2:",
            "LED3:",
            "LED4:",
            "IDENT:",
            "PUSH;",
            ";BL:",
            ";AN:",
            "BL:",
            "AN:",
        )
    )


def parse_ident_panel(line: str) -> str:
    from app.services.serial_devices import panel_name_from_ident_text

    match = _IDENT_RE.search(line)
    if not match:
        return ""
    return panel_name_from_ident_text(match.group(1)) or ""


def parse_feltypaede_firmware_label(line: str) -> str:
    match = _IDENT_RE.search(line)
    if not match:
        return ""
    text = match.group(1).strip()
    if "v" in text.lower():
        part = text.lower().split("v", 1)[-1].strip()
        version = part.split()[0] if part else ""
        return version.replace("push", "").strip() or version
    return "1.0"


def _bin8_to_byte(bits: str) -> int:
    value = 0
    for index, char in enumerate(bits[:8]):
        if char == "1":
            value |= 1 << (7 - index)
    return value


def byte_to_bin8(value: int) -> str:
    value &= 0xFF
    return "".join("1" if (value >> bit) & 1 else "0" for bit in range(7, -1, -1))


def parse_input_mask(line: str) -> int | None:
    if not is_feltypaede_status_line(line):
        return None
    mask = 0
    for match in _IN_RE.finditer(line):
        byte_index = int(match.group(1)) - 1
        if byte_index < 0 or byte_index > 3:
            continue
        mask |= _bin8_to_byte(match.group(2)) << (byte_index * 8)
    return mask


def parse_pot_values(line: str) -> dict[str, int]:
    values: dict[str, int] = {}
    for match in _POT_RE.finditer(line):
        key = f"POT{match.group(1)}"
        try:
            values[key] = int(match.group(2))
        except ValueError:
            continue
    return values


def mask_to_led_command(mask: int, *, bl: int = 0, an: int = 0) -> str:
    l1 = mask & 0xFF
    l2 = (mask >> 8) & 0xFF
    l3 = (mask >> 16) & 0xFF
    l4 = (mask >> 24) & 0xFF
    return (
        f"LED1:{byte_to_bin8(l1)};"
        f"LED2:{byte_to_bin8(l2)};"
        f"LED3:{byte_to_bin8(l3)};"
        f"LED4:{byte_to_bin8(l4)};"
        f"BL:{max(0, min(255, int(bl)))};"
        f"AN:{max(0, min(255, int(an)))};"
    )


def pwm_device_to_led_key(device_name: str) -> str | None:
    upper = device_name.upper().replace("-", "_")
    if "ANNU" in upper:
        return "AN"
    if "BACKLIGHT" in upper or upper in {"BL", "BRT"}:
        return "BL"
    return None


# Abwärtskompatibilität (alte MAQ-Firmware)
is_maq_ident_line = is_feltypaede_ident_line
is_maq_status_line = is_feltypaede_status_line
parse_maq_firmware_label = parse_feltypaede_firmware_label
pwm_device_to_maq_key = pwm_device_to_led_key
