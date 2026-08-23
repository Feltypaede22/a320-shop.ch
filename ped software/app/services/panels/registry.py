"""Panel-Modul-Registry — Fundament für Plugin-System pro Panel-Typ."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

PanelZoneName = Literal["mip", "ohp", "ped"]


@dataclass(frozen=True)
class PanelModule:
    module_name: str
    label: str
    zone: PanelZoneName
    controller: str = "pro_micro"
    firmware_profile: str | None = None
    supports_sounds: bool = False


class PanelRegistry:
    def __init__(self) -> None:
        self._modules: dict[str, PanelModule] = {}

    def register(self, module: PanelModule) -> None:
        self._modules[module.module_name.upper()] = module

    def get(self, module_name: str) -> PanelModule | None:
        return self._modules.get((module_name or "").strip().upper())

    def label_for(self, module_name: str, *, fallback: str = "") -> str:
        module = self.get(module_name)
        if module is None:
            return fallback or module_name
        return module.label

    def zone_for(self, module_name: str) -> PanelZoneName | None:
        module = self.get(module_name)
        return module.zone if module else None

    def all_modules(self) -> list[PanelModule]:
        return list(self._modules.values())

    def modules_in_zone(self, zone: PanelZoneName) -> list[PanelModule]:
        return [m for m in self._modules.values() if m.zone == zone]


def build_default_registry() -> PanelRegistry:
    registry = PanelRegistry()
    for module in (
        PanelModule("MCDU", "MCDU", "mip", controller="winwing_hid"),
        PanelModule("FCU", "FCU", "mip", controller="winwing_hid"),
        PanelModule("MIP-HYD-PRS", "MIP ACCU PRESS", "mip", firmware_profile="accu_press"),
        PanelModule("Chrono", "Chrono", "mip", firmware_profile="chrono"),
        PanelModule("Autobrake", "Autobrake", "mip", firmware_profile="autobrake"),
        PanelModule("RMP", "Captain RMP", "ped", firmware_profile="rmp"),
        PanelModule("RMP-FO", "First Officer RMP", "ped", firmware_profile="rmp_fo"),
        PanelModule("ACP", "Captain ACP", "ped", firmware_profile="acp"),
        PanelModule("ACP-FO", "First Officer ACP", "ped", firmware_profile="acp"),
        PanelModule("ATC-TCAS", "TCAS", "ped", firmware_profile="tcas", supports_sounds=True),
        PanelModule("PED-WXR", "WXR", "ped", firmware_profile="wxr"),
        PanelModule("PED-ECAM-SW", "ECAM", "ped", firmware_profile="ecam"),
        PanelModule("PED-ENG-START", "Engine Start", "ped", firmware_profile="eng_start"),
        PanelModule("SPEED-BRAKE", "Speed Brake", "ped", firmware_profile="speed_brake"),
        PanelModule("CPT-DOOR", "CPT-DOOR + FLOOD/INTEG", "ped", firmware_profile="cpt_door"),
        PanelModule("FLOOD-LT", "FLOOD LT", "ohp", controller="pico"),
        PanelModule("HYD-FUEL", "Hyd Fuel", "ohp", controller="pico", firmware_profile="hyd_fuel"),
        PanelModule("PED-THROTTLE", "PED Throttle", "ped", controller="arduino_mega"),
    ):
        registry.register(module)
    return registry


_default_registry: PanelRegistry | None = None


def panel_registry() -> PanelRegistry:
    global _default_registry
    if _default_registry is None:
        _default_registry = build_default_registry()
    return _default_registry
