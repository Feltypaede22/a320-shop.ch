from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any


@dataclass
class HardwareDevice:
    name: str
    device_type: str
    pins: dict[str, str] = field(default_factory=dict)

    def pin_summary(self) -> str:
        if not self.pins:
            return "—"
        return ", ".join(f"{key}={value}" for key, value in self.pins.items())


@dataclass
class HardwareConfig:
    module_name: str = ""
    power_saving_time: int = 0
    devices: list[HardwareDevice] = field(default_factory=list)
    source_file: str = ""
    controller: str = "pico"
    boot_splash: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "module_name": self.module_name,
            "power_saving_time": self.power_saving_time,
            "source_file": self.source_file,
            "controller": self.controller,
            "devices": [
                {
                    "name": device.name,
                    "type": device.device_type,
                    "pins": device.pins,
                }
                for device in self.devices
            ],
        }
        if self.boot_splash:
            payload["boot_splash"] = self.boot_splash
        return payload

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> HardwareConfig:
        devices = [
            HardwareDevice(
                name=item["name"],
                device_type=item["type"],
                pins=item.get("pins", {}),
            )
            for item in data.get("devices", [])
        ]
        return cls(
            module_name=data.get("module_name", ""),
            power_saving_time=data.get("power_saving_time", 0),
            devices=devices,
            source_file=data.get("source_file", ""),
            controller=data.get("controller", "pico"),
            boot_splash=data.get("boot_splash", {}),
        )
