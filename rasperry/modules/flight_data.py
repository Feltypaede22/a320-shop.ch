"""MSFS Flugdaten-Modell, Phasen-Logik und Offline-Standby."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


HEADING_CARDINALS = (
    (0, "N"),
    (45, "NE"),
    (90, "E"),
    (135, "SE"),
    (180, "S"),
    (225, "SW"),
    (270, "W"),
    (315, "NW"),
)


@dataclass
class FlightData:
    connected: bool = False
    source: str = "offline"  # simconnect | udp | offline | mock

    altitude_ft: Optional[float] = None
    airspeed_kts: Optional[float] = None
    heading_deg: Optional[float] = None
    vertical_speed_fpm: Optional[float] = None

    ap_master: bool = False
    ap_nav: bool = False
    ap_alt: bool = False
    ap_app: bool = False

    on_ground: bool = True
    phase: str = "OFFLINE"

    def heading_label(self) -> str:
        if self.heading_deg is None:
            return "---°"
        hdg = int(round(self.heading_deg)) % 360
        return f"{hdg:03d}° {heading_cardinal(hdg)}"


def heading_cardinal(deg: float) -> str:
    d = deg % 360
    best = "N"
    best_diff = 999.0
    for angle, name in HEADING_CARDINALS:
        diff = min(abs(d - angle), 360 - abs(d - angle))
        if diff < best_diff:
            best_diff = diff
            best = name
    return best


def offline_flight_data() -> FlightData:
    return FlightData(connected=False, source="offline", phase="OFFLINE")


def derive_flight_phase(data: FlightData) -> str:
    """Einfache Phasen-Heuristik aus Ground/Speed/VS/ALT."""
    if not data.connected:
        return "OFFLINE"

    spd = data.airspeed_kts if data.airspeed_kts is not None else 0.0
    alt = data.altitude_ft if data.altitude_ft is not None else 0.0
    vs = data.vertical_speed_fpm if data.vertical_speed_fpm is not None else 0.0
    on_gnd = data.on_ground

    if on_gnd and spd < 2:
        return "PARKED"
    if on_gnd and spd >= 2:
        return "TAXI"
    if not on_gnd and vs > 400:
        return "CLIMB"
    if not on_gnd and vs < -400:
        if alt < 3000 or data.ap_app:
            return "APPROACH"
        return "DESCENT"
    if not on_gnd and abs(vs) <= 400 and alt > 8000:
        return "CRUISE"
    if not on_gnd and alt < 3000 and spd > 80:
        return "APPROACH"
    if not on_gnd:
        return "CRUISE"
    return "TAXI"


PHASES = ("PARKED", "TAXI", "CLIMB", "CRUISE", "DESCENT", "APPROACH")
