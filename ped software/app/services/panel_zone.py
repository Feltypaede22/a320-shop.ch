"""Zuordnung von Panels zu Fenix-Connect-Zonen: MIP, OHP, PED."""

from __future__ import annotations

from typing import Literal

PanelZone = Literal["mip", "ohp", "ped"]

MIP_MODULES = frozenset({"MCDU", "FCU", "MIP-HYD-PRS", "Chrono", "Autobrake"})

OHP_MODULES = frozenset({"Hyd Fuel"})

PED_MODULES = frozenset(
    {
        "RMP",
        "RMP-FO",
        "ACP",
        "ACP-FO",
        "ATC-TCAS",
        "PED-WXR",
        "PED-ECAM-SW",
        "PED-ENG-START",
        "SPEED-BRAKE",
        "FLOOD-LT",
        "CPT-DOOR",
    }
)

# Reihenfolge Fenix Connect (PED): RMP links+rechts, dann ACP links+rechts, Rest.
PED_CONNECT_ORDER: dict[str, int] = {
    "RMP": 10,
    "RMP-FO": 11,
    "ACP": 20,
    "ACP-FO": 21,
    "PED-WXR": 30,
    "PED-ECAM-SW": 40,
    "CPT-DOOR": 50,
    "PED-ENG-START": 60,
    "SPEED-BRAKE": 65,
    "ATC-TCAS": 70,
    "FLOOD-LT": 999,
}

# FLOOD/INTEG läuft über CPT-DOOR-Hardware — nicht als eigene Tabellenzeile.
PED_TABLE_SKIP_MODULES = frozenset({"FLOOD-LT"})


def panel_zone(
    *,
    module_name: str,
    name: str = "",
    controller: str = "",
) -> PanelZone:
    """Bestimmt MIP / OHP / PED anhand Modul, Anzeigename und Controller."""
    mod = (module_name or "").strip()
    mod_upper = mod.upper()
    name_upper = (name or "").upper()

    if mod in MIP_MODULES:
        return "mip"

    if mod in OHP_MODULES or "OHP" in name_upper or "OVERHEAD" in name_upper:
        return "ohp"

    if mod in PED_MODULES:
        return "ped"

    if name_upper.startswith("PED") or " PED" in f" {name_upper}":
        return "ped"

    ped_markers = ("ECAM", "RMP", "ACP", "TCAS", "WXR", "SPEED")
    if any(marker in name_upper for marker in ped_markers):
        return "ped"

    controller_key = (controller or "").lower()
    if controller_key in {"pico", "arduino_mega"}:
        return "ohp"
    if controller_key == "pro_micro":
        return "ped"

    return "ped"


def resolve_board_zone(board: object) -> PanelZone:
    """Ermittelt die Zone eines PcbBoard: manueller ``zone_override`` gewinnt,
    sonst greift die Heuristik in :func:`panel_zone`."""
    override = str(getattr(board, "zone_override", "") or "").strip().lower()
    if override in ("mip", "ohp", "ped"):
        return override  # type: ignore[return-value]

    return panel_zone(
        module_name=getattr(board, "module_name", "") or "",
        name=getattr(board, "name", "") or "",
        controller=getattr(board, "controller", "") or "",
    )


def ped_connect_sort_key(
    module_name: str,
    *,
    pilot_seat: str = "",
) -> tuple[int, int, str]:
    """Panel-Familien gruppiert (RMP×2, ACP×2), innerhalb CPT vor FO."""
    mod = (module_name or "").strip()
    order = PED_CONNECT_ORDER.get(mod, 500)
    seat = (pilot_seat or "").strip().upper()
    seat_rank = {"CPT": 0, "FO": 1}.get(seat, 2)
    return (order, seat_rank, mod)
