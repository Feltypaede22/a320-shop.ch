"""Gemeinsamer Parser für MAQ/Feltypaede IDENT-Zeilen (VER;/REQ; Antwort).

Beispiel:
    IDENT:RMP, v1.6 MAQ, SN:RMP-AEF5F5F2;STATE:RUNNING;REG:D-A320;
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from app.services.serial_devices import (
    normalize_hardware_serial,
    normalize_panel_name,
    panel_name_from_ident_text,
    parse_hardware_serial_line,
)

_IDENT_LINE_RE = re.compile(r"IDENT:\s*([^;\r\n]+)", re.IGNORECASE)
_VERSION_RE = re.compile(r"\bv\s*(\d+(?:\.\d+)*)", re.IGNORECASE)


@dataclass(frozen=True)
class MaqIdentInfo:
    panel: str
    raw_panel_token: str
    firmware_version: str
    firmware_family: str  # maq | feltypaede | json | custom
    hardware_sn: str
    is_maq: bool

    @property
    def display_label(self) -> str:
        if self.firmware_family == "maq":
            suffix = f" MAQ v{self.firmware_version}" if self.firmware_version else " MAQ"
            return f"{self.panel}{suffix}"
        if self.firmware_family == "feltypaede":
            suffix = f" v{self.firmware_version}" if self.firmware_version else ""
            return f"Feltypaede {self.panel}{suffix}"
        if self.firmware_version:
            return f"{self.panel} v{self.firmware_version} ({self.firmware_family})"
        return self.panel


def _firmware_family_from_text(ident_text: str, full_line: str) -> tuple[str, bool]:
    upper = ident_text.upper()
    full_upper = full_line.upper()
    if "FELTYPAEDE" in upper or "FELTYPAEDE" in full_upper:
        return "feltypaede", False
    if "MAQ" in upper or "MAQ" in full_upper:
        return "maq", True
    if "BIGMAQ" in upper or "BIGMAQ" in full_upper:
        return "maq", True
    return "custom", False


def parse_maq_ident_line(line: str) -> MaqIdentInfo | None:
    """Panel, Version, MAQ-Typ und EEPROM-SN aus IDENT-Zeile extrahieren."""
    if not line or "IDENT:" not in line.upper():
        return None
    match = _IDENT_LINE_RE.search(line)
    if not match:
        return None
    ident_text = match.group(1).strip()
    panel = panel_name_from_ident_text(ident_text)
    if not panel:
        return None
    raw_token = ident_text.split(",")[0].strip().split()[0].strip()
    version_match = _VERSION_RE.search(ident_text)
    firmware_version = version_match.group(1) if version_match else ""
    family, is_maq = _firmware_family_from_text(ident_text, line)
    hardware_sn = normalize_hardware_serial(parse_hardware_serial_line(line))
    return MaqIdentInfo(
        panel=normalize_panel_name(panel),
        raw_panel_token=raw_token.upper(),
        firmware_version=firmware_version,
        firmware_family=family,
        hardware_sn=hardware_sn,
        is_maq=is_maq,
    )


def ident_line_indicates_panel_firmware(line: str) -> bool:
    return parse_maq_ident_line(line) is not None
