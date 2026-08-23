"""VATSIM v3 Datafeed – nur LIVE-Controller entlang der SimBrief-Route."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any, Optional

import requests

logger = logging.getLogger(__name__)

VATSIM_DATA_URL = "https://data.vatsim.net/v3/vatsim-data.json"
UNICOM = "122.800"

# Callsign-Suffix → Reihenfolge Departure (Boden → Luft)
_POS_ORDER_DEP = {
    "DEL": 0,
    "GND": 1,
    "TWR": 2,
    "DEP": 3,
    "APP": 4,
    "ARR": 5,
    "ATIS": 6,
    "CTR": 7,
    "FSS": 8,
    "OBS": 9,
}
# Arrival: Anflug-Reihenfolge
_POS_ORDER_ARR = {
    "APP": 0,
    "ARR": 1,
    "DEP": 2,
    "TWR": 3,
    "GND": 4,
    "DEL": 5,
    "ATIS": 6,
    "CTR": 7,
    "FSS": 8,
    "OBS": 9,
}
# Alias (ältere Imports / Enroute)
_POS_ORDER = _POS_ORDER_DEP


@dataclass
class VatsimController:
    callsign: str
    name: str
    frequency: str
    position: str  # DEL / GND / TWR / APP / CTR …
    facility: str = ""  # ICAO oder FIR (LSZH / LSAS)


@dataclass
class VatsimPilotStatus:
    callsign: str
    altitude_ft: Optional[int] = None
    groundspeed_kts: Optional[int] = None
    squawk: str = "—"
    departure: str = "—"
    arrival: str = "—"
    online: bool = False


@dataclass
class VatsimRouteAtc:
    """Live-ATC gruppiert nach Route-Abschnitt."""

    dep_icao: str = "----"
    arr_icao: str = "----"
    firs: list[str] = field(default_factory=list)
    departure: list[VatsimController] = field(default_factory=list)
    enroute: list[VatsimController] = field(default_factory=list)
    arrival: list[VatsimController] = field(default_factory=list)
    pilot: Optional[VatsimPilotStatus] = None
    ok: bool = False
    message: str = ""

    @property
    def total_online(self) -> int:
        return len(self.departure) + len(self.enroute) + len(self.arrival)


# Rückwärtskompatibilität für ältere Imports
@dataclass
class VatsimAirportStatus:
    icao: str
    controllers: list[VatsimController] = field(default_factory=list)

    @property
    def online(self) -> bool:
        return bool(self.controllers)


@dataclass
class VatsimSnapshot:
    airports: list[VatsimAirportStatus] = field(default_factory=list)
    pilot: Optional[VatsimPilotStatus] = None
    ok: bool = False
    message: str = ""
    route: Optional[VatsimRouteAtc] = None


def fetch_vatsim_route_atc(
    dep_icao: str,
    arr_icao: str,
    fir_codes: Optional[list[str]] = None,
    own_callsign: str = "",
    timeout_s: float = 12.0,
) -> VatsimRouteAtc:
    """Filtert VATSIM-Controller exakt für DEP / ARR / FIRs der Route."""
    dep = (dep_icao or "").strip().upper()
    arr = (arr_icao or "").strip().upper()
    firs = [f.strip().upper()[:4] for f in (fir_codes or []) if f and len(f.strip()) >= 4]
    firs = list(dict.fromkeys(firs))

    result = VatsimRouteAtc(dep_icao=dep or "----", arr_icao=arr or "----", firs=firs)

    try:
        response = requests.get(
            VATSIM_DATA_URL,
            timeout=timeout_s,
            headers={"User-Agent": "HomeCockpit/1.0"},
        )
        response.raise_for_status()
        data = response.json()
    except (requests.RequestException, ValueError) as exc:
        logger.warning("VATSIM Feed Fehler: %s", exc)
        result.message = f"VATSIM offline ({exc})"
        result.ok = False
        return result

    controllers_raw = list(data.get("controllers") or [])
    # ATIS kommt oft als "atis" separat
    for atis in data.get("atis") or []:
        controllers_raw.append(atis)

    dep_list: list[VatsimController] = []
    arr_list: list[VatsimController] = []
    enr_list: list[VatsimController] = []
    seen: set[str] = set()

    for ctrl in controllers_raw:
        cs = str(ctrl.get("callsign") or "").upper().strip()
        if not cs or cs in seen:
            continue
        freq = _norm_freq(ctrl.get("frequency"))
        if not freq or freq in {"199.998", "0", "0.000"}:
            continue  # observer / inactive
        name = str(ctrl.get("name") or "ATC").strip()
        pos = _position_from_callsign(cs)
        facility = cs.split("_")[0] if "_" in cs else cs[:4]

        item = VatsimController(
            callsign=cs,
            name=name,
            frequency=freq,
            position=pos,
            facility=facility,
        )

        if dep and _matches_airport(cs, dep) and pos != "CTR":
            seen.add(cs)
            dep_list.append(item)
        elif arr and _matches_airport(cs, arr) and pos != "CTR":
            seen.add(cs)
            arr_list.append(item)
        elif _matches_fir(cs, firs) or (pos == "CTR" and facility in {dep, arr}):
            # CTR am Airport-Callsign selten; primär FIR_*_CTR
            seen.add(cs)
            enr_list.append(item)

    dep_list.sort(key=lambda c: (_POS_ORDER_DEP.get(c.position, 8), c.callsign))
    arr_list.sort(key=lambda c: (_POS_ORDER_ARR.get(c.position, 8), c.callsign))
    enr_list.sort(key=lambda c: (_POS_ORDER_DEP.get(c.position, 8), c.callsign))

    result.departure = dep_list
    result.arrival = arr_list
    result.enroute = enr_list
    result.pilot = _find_pilot(data, own_callsign)
    result.ok = True
    result.message = (
        f"VATSIM LIVE: {result.total_online} ATC "
        f"(DEP {len(dep_list)} / CTR {len(enr_list)} / ARR {len(arr_list)})"
    )
    return result


def fetch_vatsim_snapshot(
    airport_icaos: list[str],
    own_callsign: str = "",
    fir_codes: Optional[list[str]] = None,
    timeout_s: float = 12.0,
) -> VatsimSnapshot:
    """Kompatibler Wrapper + Route-ATC."""
    icaos = [c.strip().upper() for c in airport_icaos if c and len(c.strip()) == 4]
    dep = icaos[0] if icaos else ""
    arr = icaos[1] if len(icaos) > 1 else (icaos[0] if icaos else "")
    route = fetch_vatsim_route_atc(
        dep, arr, fir_codes=fir_codes, own_callsign=own_callsign, timeout_s=timeout_s
    )
    airports = [
        VatsimAirportStatus(icao=route.dep_icao, controllers=list(route.departure)),
        VatsimAirportStatus(icao=route.arr_icao, controllers=list(route.arrival)),
    ]
    if route.enroute:
        airports.append(
            VatsimAirportStatus(icao="ENR", controllers=list(route.enroute))
        )
    return VatsimSnapshot(
        airports=airports,
        pilot=route.pilot,
        ok=route.ok,
        message=route.message,
        route=route,
    )


def _matches_airport(callsign: str, icao: str) -> bool:
    if not icao:
        return False
    # LSZH_TWR, LSZH_GND_1, LSZH_APP, LSZH_DEL
    if callsign == icao or callsign.startswith(f"{icao}_"):
        return True
    return False


def _matches_fir(callsign: str, firs: list[str]) -> bool:
    if not firs:
        return False
    for fir in firs:
        if callsign == fir or callsign.startswith(f"{fir}_"):
            # CTR / FSS / APP (Center-ähnliche) entlang der FIR
            suffix = callsign.split("_")[-1] if "_" in callsign else ""
            if suffix in {"CTR", "FSS", "APP", "DEP"} or callsign.endswith("_CTR"):
                return True
            if suffix.startswith("CTR"):
                return True
    return False


def _position_from_callsign(callsign: str) -> str:
    parts = callsign.split("_")
    if not parts:
        return "ATC"
    last = parts[-1]
    # LSZH_GND_1 → GND
    if last.isdigit() and len(parts) >= 2:
        last = parts[-2]
    last = re.sub(r"\d+$", "", last)
    if last in _POS_ORDER or last in {"ATIS", "DEL", "GND", "TWR", "DEP", "APP", "ARR", "CTR", "FSS"}:
        return last
    return last or "ATC"


def _norm_freq(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip().replace(",", ".")
    try:
        val = float(text)
        if val <= 0 or val >= 199:
            return ""
        return f"{val:.3f}"
    except ValueError:
        return text if re.match(r"^1\d{2}\.\d+", text) else ""


def _find_pilot(data: dict, own_callsign: str) -> Optional[VatsimPilotStatus]:
    callsign = (own_callsign or "").strip().upper()
    if not callsign:
        return None
    for p in data.get("pilots") or []:
        if str(p.get("callsign") or "").upper() != callsign:
            continue
        flight = p.get("flight_plan") or {}
        return VatsimPilotStatus(
            callsign=callsign,
            altitude_ft=_int(p.get("altitude")),
            groundspeed_kts=_int(p.get("groundspeed")),
            squawk=str(p.get("transponder") or "—"),
            departure=str(flight.get("departure") or "—"),
            arrival=str(flight.get("arrival") or "—"),
            online=True,
        )
    return VatsimPilotStatus(callsign=callsign, online=False)


def _int(value: Any) -> Optional[int]:
    try:
        if value is None:
            return None
        return int(value)
    except (TypeError, ValueError):
        return None
