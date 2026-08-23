"""Panel-Zonen, Anzeigenamen und Sortierung für Panel Hub."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

PanelZone = Literal["pedestal", "mip", "ohp", "other"]

# module_name → Anzeigename in der UI
PANEL_DISPLAY_NAMES: dict[str, str] = {
    "ACP": "CPT ACP",
    "ACP-FO": "FO ACP",
    "RMP": "CPT RMP",
    "RMP-FO": "FO RMP",
    "ATC-TCAS": "TCAS",
    "CPT-DOOR": "CPT Door",
    "PED-WXR": "WXR",
    "PED-ENG-START": "Engine Start",
    "PED-ECAM-SW": "ECAM Switching",
    "SPEED-BRAKE": "Speed Brake",
    "ACARS-PRINTER": "ACARS Drucker",
    "Chrono": "Chrono",
    "Autobrake": "Autobrake",
    "MIP-HYD-PRS": "ACCU PRESS",
    "Hyd Fuel": "Hyd Fuel",
    "OHP-AIR-COND": "AIR COND",
    "OHP-LIGHT": "LIGHT",
    "FLOOD-LT": "Flood Light",
    "MCDU": "MCDU",
}

# Reihenfolge je Zone (module_name oder synthetischer Schlüssel)
ZONE_ORDER: dict[PanelZone, tuple[str, ...]] = {
    "pedestal": (
        "MCDU",
        "RMP",
        "RMP-FO",
        "ACP",
        "ACP-FO",
        "ATC-TCAS",
        "CPT-DOOR",
        "PED-WXR",
        "PED-ENG-START",
        "PED-ECAM-SW",
        "SPEED-BRAKE",
        "ACARS-PRINTER",
    ),
    "mip": ("Chrono", "Autobrake", "MIP-HYD-PRS", "FLOOD-LT"),
    "ohp": ("Hyd Fuel", "OHP-AIR-COND", "OHP-LIGHT"),
    "other": (),
}

# Kein eigenes USB-Board in der Tabelle (Hardware über CPT-DOOR-Flachband).
SKIP_BOARD_MODULES: frozenset[str] = frozenset({"FLOOD-LT"})


@dataclass(frozen=True)
class SyntheticPanel:
    """Zeile ohne eigenes Board (z. B. Flood Light am CPT-DOOR-Flachband)."""

    module_name: str
    zone: PanelZone
    panel: str
    status: str
    note: str


SYNTHETIC_PANELS: tuple[SyntheticPanel, ...] = (
    SyntheticPanel(
        module_name="FLOOD-LT",
        zone="mip",
        panel="Flood Light",
        status="via CPT Door",
        note="Potis/Backlight am CPT-DOOR-Flachband (kein eigener COM)",
    ),
)


def display_name(module_name: str, fallback: str = "") -> str:
    key = (module_name or "").strip()
    if not key:
        return fallback or "—"
    return PANEL_DISPLAY_NAMES.get(key, key)


def zone_for_module(module_name: str) -> PanelZone:
    key = (module_name or "").strip()
    for zone, modules in ZONE_ORDER.items():
        if key in modules:
            return zone
    return "other"


def sort_key(module_name: str, zone: PanelZone) -> tuple[int, str]:
    order = ZONE_ORDER.get(zone, ())
    try:
        idx = order.index(module_name)
    except ValueError:
        idx = 999
    return idx, module_name
