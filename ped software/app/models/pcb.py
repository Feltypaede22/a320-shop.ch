from __future__ import annotations

import uuid
from dataclasses import dataclass, asdict
from typing import Any

from app.models.hardware import HardwareConfig


@dataclass
class PcbBoard:
    id: str
    name: str
    module_name: str
    source_file: str
    device_count: int = 0
    serial_port: str = ""
    usb_serial: str = ""
    usb_connected: bool = False
    msfs_active: bool = False
    module_serial: str = ""
    controller: str = "pico"
    last_serial_port: str = ""
    pilot_seat: str = ""
    seat_label: str = ""
    # Manuelle Zonen-Zuordnung (mip/ohp/ped) — überschreibt die Heuristik in
    # panel_zone.panel_zone(), gedacht für frisch registrierte/eigene Panels
    # ohne Eintrag in der Registry (siehe main_integration_diag "Panel
    # registrieren"). Leer = automatische Erkennung.
    zone_override: str = ""

    @classmethod
    def from_hardware(cls, config: HardwareConfig) -> PcbBoard:
        return cls(
            id=str(uuid.uuid4()),
            name=config.module_name or "Overhead PCB",
            module_name=config.module_name,
            source_file=config.source_file,
            device_count=len(config.devices),
            module_serial=config.module_name,
            controller=config.controller,
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PcbBoard:
        return cls(
            id=data.get("id", str(uuid.uuid4())),
            name=data.get("name", "Overhead PCB"),
            module_name=data.get("module_name", ""),
            source_file=data.get("source_file", ""),
            device_count=data.get("device_count", 0),
            serial_port=data.get("serial_port", ""),
            usb_serial=data.get("usb_serial", ""),
            usb_connected=data.get("usb_connected", False),
            msfs_active=data.get("msfs_active", False),
            module_serial=data.get("module_serial", data.get("module_name", "")),
            controller=data.get("controller", "pico"),
            last_serial_port=data.get("last_serial_port", data.get("serial_port", "")),
            pilot_seat=str(data.get("pilot_seat", "") or "").strip().upper(),
            seat_label=str(data.get("seat_label", "") or "").strip(),
            zone_override=str(data.get("zone_override", "") or "").strip().lower(),
        )
