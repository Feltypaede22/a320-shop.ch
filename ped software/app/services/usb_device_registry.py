"""USB VID/PID — aus config/usb_devices.json + firmware hardware.ini."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class UsbIdEntry:
    vid: int
    pid: int
    mode: str = "application"
    label: str = ""
    module_name: str = ""
    controller: str = ""


def _parse_hex(value: str) -> int:
    cleaned = str(value).strip().upper().replace("0X", "")
    return int(cleaned, 16)


def _config_path() -> Path:
    from app.services.app_paths import bundle_root

    return bundle_root() / "config" / "usb_devices.json"


def load_usb_registry(config_path: Path | None = None) -> list[UsbIdEntry]:
    path = config_path or _config_path()
    if not path.is_file():
        return _builtin_entries()

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return _builtin_entries()

    entries: list[UsbIdEntry] = []
    if not isinstance(data, dict):
        return _builtin_entries()

    for module_name, spec in data.items():
        if not isinstance(spec, dict):
            continue
        controller = str(spec.get("controller", "") or "")
        for item in spec.get("usb_ids", []):
            if not isinstance(item, dict):
                continue
            try:
                entries.append(
                    UsbIdEntry(
                        vid=_parse_hex(item["vid"]),
                        pid=_parse_hex(item["pid"]),
                        mode=str(item.get("mode", "application") or "application"),
                        label=str(item.get("label", "") or ""),
                        module_name=str(module_name),
                        controller=controller,
                    )
                )
            except (KeyError, ValueError):
                continue

    if not entries:
        return _builtin_entries()
    return entries


def _builtin_entries() -> list[UsbIdEntry]:
    from app.services.flasher import PRO_MICRO_VID_PIDS
    from app.services.mega_flasher import MEGA_VID_PIDS

    entries: list[UsbIdEntry] = []
    for vid, pid in PRO_MICRO_VID_PIDS:
        entries.append(
            UsbIdEntry(
                vid=vid,
                pid=pid,
                module_name="PED-ECAM-SW",
                controller="pro_micro",
            )
        )
    for vid, pid in MEGA_VID_PIDS:
        entries.append(
            UsbIdEntry(
                vid=vid,
                pid=pid,
                module_name="PED-THROTTLE",
                controller="arduino_mega",
            )
        )
    return entries


_REGISTRY_CACHE: list[UsbIdEntry] | None = None


def usb_registry() -> list[UsbIdEntry]:
    global _REGISTRY_CACHE
    if _REGISTRY_CACHE is None:
        _REGISTRY_CACHE = load_usb_registry()
    return list(_REGISTRY_CACHE)


def reload_usb_registry() -> list[UsbIdEntry]:
    global _REGISTRY_CACHE
    _REGISTRY_CACHE = load_usb_registry()
    return list(_REGISTRY_CACHE)


def vid_pid_sets() -> tuple[set[tuple[int, int]], set[tuple[int, int]], set[tuple[int, int]]]:
    """pro_micro_all, pro_micro_app, mega_all"""
    pro_all: set[tuple[int, int]] = set()
    pro_app: set[tuple[int, int]] = set()
    mega_all: set[tuple[int, int]] = set()
    for entry in usb_registry():
        key = (entry.vid, entry.pid)
        if entry.controller == "arduino_mega":
            mega_all.add(key)
        elif entry.controller == "pro_micro":
            pro_all.add(key)
            if entry.mode != "bootloader":
                pro_app.add(key)
    return pro_all, pro_app, mega_all


def module_for_device(
    *,
    vid: int | None,
    pid: int | None,
    description: str = "",
) -> str | None:
    if vid is None or pid is None:
        return None
    upper = description.upper()
    for entry in usb_registry():
        if entry.vid == vid and entry.pid == pid:
            return entry.module_name
    if "MEGA" in upper:
        return "PED-THROTTLE"
    if "MAQ" in upper or "PRO MICRO" in upper or "LEONARDO" in upper:
        return "PED-ECAM-SW"
    return None


def controller_for_module(module_name: str) -> str | None:
    for entry in usb_registry():
        if entry.module_name == module_name and entry.controller:
            return entry.controller
    return None
