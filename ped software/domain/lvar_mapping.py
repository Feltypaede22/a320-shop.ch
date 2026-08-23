from __future__ import annotations

import configparser
import re
from dataclasses import dataclass
from enum import Enum


class MappingType(str, Enum):
    INPUT = "input"
    OUTPUT = "output"
    UNKNOWN = "unknown"


@dataclass
class LVARMapping:
    hw_id: str
    lvar: str
    modifier: str = ""
    mode: str = ""
    is_channel: bool = False
    channel_assign_raw: str = ""
    led_register: str = ""


_LVAR_RE = re.compile(r"(L:[A-Za-z0-9_]+)")


def _extract_lvar(value: str) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    m = _LVAR_RE.search(text)
    if m:
        return m.group(1)
    return text


class LVARMappingParser:
    """INI-Parser-Adapter für den externen LVAR-Editor."""

    def __init__(self, debug=None) -> None:
        self._debug = debug

    def parse_ini_file(self, path: str) -> dict[str, list[LVARMapping]]:
        cfg = configparser.ConfigParser(interpolation=None, strict=False)
        cfg.optionxform = str
        cfg.read(path, encoding="utf-8")
        out: dict[str, list[LVARMapping]] = {}
        for section in cfg.sections():
            if section.upper() == "GENERAL":
                continue
            by_key: dict[str, LVARMapping] = {}
            for key, value in cfg.items(section):
                k = (key or "").strip()
                if not k:
                    continue
                lower = k.lower()
                if lower.endswith(".modifier") or lower.endswith(".mode") or lower.endswith(".assign"):
                    continue
                hw_id = k.upper()
                led_match = re.match(r"LED[_: -]*([1-5])", hw_id, re.IGNORECASE)
                by_key[k.lower()] = LVARMapping(
                    hw_id=hw_id,
                    lvar=_extract_lvar(value),
                    modifier="",
                    mode="",
                    is_channel=False,
                    channel_assign_raw="",
                    led_register=f"LED{led_match.group(1)}" if led_match else "",
                )
            for key, value in cfg.items(section):
                k = (key or "").strip()
                if not k:
                    continue
                base = k
                suffix = ""
                lk = k.lower()
                if lk.endswith(".modifier"):
                    base = k[: -len(".modifier")]
                    suffix = "modifier"
                elif lk.endswith(".mode"):
                    base = k[: -len(".mode")]
                    suffix = "mode"
                elif lk.endswith(".assign"):
                    base = k[: -len(".assign")]
                    suffix = "assign"
                if not suffix:
                    continue
                key_norm = base.lower().strip()
                if key_norm not in by_key:
                    by_key[key_norm] = LVARMapping(hw_id=base.upper(), lvar="")
                mapping = by_key[key_norm]
                raw = str(value or "").strip()
                if suffix == "modifier":
                    mapping.modifier = raw
                elif suffix == "mode":
                    mapping.mode = raw
                elif suffix == "assign":
                    mapping.channel_assign_raw = raw
            rows = list(by_key.values())
            for mapping in rows:
                mod = (mapping.modifier or "").strip().upper()
                if mapping.channel_assign_raw or mod.startswith("CH:"):
                    mapping.is_channel = True
                    if not mapping.channel_assign_raw and mapping.modifier:
                        mapping.channel_assign_raw = mapping.modifier
            out[section] = rows
        return out

