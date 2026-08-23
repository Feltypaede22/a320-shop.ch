"""
Airport- & FIR-Frequenz-Lookup.

Priorität:
  1) Eingebaute Hauptflughafen-Datenbank
  2) OurAirports CSV (Cache unter data/)
  3) UNICOM 122.800 nur als letzter Fallback
"""

from __future__ import annotations

import csv
import io
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import requests

logger = logging.getLogger(__name__)

UNICOM = "122.800"
CACHE_DIR = Path(__file__).resolve().parent.parent / "data"
OA_FREQ_URL = (
    "https://davidmegginson.github.io/ourairports-data/airport-frequencies.csv"
)
OA_CACHE_TTL_S = 7 * 24 * 3600

# ---------------------------------------------------------------------------
# Eingebaute Frequenzen (Hauptflughäfen Europa / International)
# Rollen: ATIS, DEL, GND, TWR, DEP, APP
# ---------------------------------------------------------------------------
AIRPORT_DB: dict[str, dict[str, str]] = {
    "LSZH": {
        "ATIS": "125.725",
        "DEL": "121.900",
        "GND": "121.750",
        "TWR": "118.100",
        "DEP": "125.950",
        "APP": "118.000",
    },
    "LSGG": {
        "ATIS": "124.750",
        "DEL": "121.925",
        "GND": "121.675",
        "TWR": "118.700",
        "DEP": "119.575",
        "APP": "120.300",
    },
    "LFSB": {
        "ATIS": "127.875",
        "DEL": "121.800",
        "GND": "121.600",
        "TWR": "118.300",
        "DEP": "119.875",
        "APP": "119.875",
    },
    "EDDF": {
        "ATIS": "118.025",
        "DEL": "121.900",
        "GND": "121.800",
        "TWR": "119.900",
        "DEP": "120.150",
        "APP": "119.700",
    },
    "EDDM": {
        "ATIS": "123.125",
        "DEL": "121.775",
        "GND": "121.700",
        "TWR": "118.700",
        "DEP": "123.900",
        "APP": "123.900",
    },
    "EDDL": {
        "ATIS": "123.775",
        "DEL": "121.775",
        "GND": "121.900",
        "TWR": "118.300",
        "DEP": "128.650",
        "APP": "128.650",
    },
    "EDDB": {
        "ATIS": "124.575",
        "DEL": "121.600",
        "GND": "121.700",
        "TWR": "118.650",
        "DEP": "119.500",
        "APP": "119.500",
    },
    "EDDH": {
        "ATIS": "124.325",
        "DEL": "121.800",
        "GND": "121.700",
        "TWR": "121.275",
        "DEP": "119.550",
        "APP": "119.550",
    },
    "LOWW": {
        "ATIS": "122.950",
        "DEL": "122.125",
        "GND": "121.600",
        "TWR": "119.400",
        "DEP": "119.800",
        "APP": "119.800",
    },
    "LOWS": {
        "ATIS": "125.425",
        "GND": "121.700",
        "TWR": "118.100",
        "APP": "123.725",
    },
    "EGLL": {
        "ATIS": "128.075",
        "DEL": "121.975",
        "GND": "121.900",
        "TWR": "118.500",
        "DEP": "120.400",
        "APP": "119.725",
    },
    "EGKK": {
        "ATIS": "136.525",
        "DEL": "121.950",
        "GND": "121.800",
        "TWR": "124.225",
        "DEP": "118.950",
        "APP": "126.825",
    },
    "EHAM": {
        "ATIS": "132.975",
        "DEL": "121.975",
        "GND": "121.700",
        "TWR": "118.100",
        "DEP": "119.050",
        "APP": "118.800",
    },
    "EBBR": {
        "ATIS": "132.475",
        "DEL": "121.925",
        "GND": "121.875",
        "TWR": "118.600",
        "DEP": "118.250",
        "APP": "118.250",
    },
    "LFPG": {
        "ATIS": "127.125",
        "DEL": "121.950",
        "GND": "121.800",
        "TWR": "119.250",
        "DEP": "121.150",
        "APP": "121.150",
    },
    "LFPO": {
        "ATIS": "126.575",
        "DEL": "121.825",
        "GND": "121.700",
        "TWR": "118.700",
        "DEP": "120.850",
        "APP": "120.850",
    },
    "LEMD": {
        "ATIS": "132.825",
        "DEL": "130.300",
        "GND": "121.700",
        "TWR": "118.150",
        "DEP": "130.850",
        "APP": "130.850",
    },
    "LEBL": {
        "ATIS": "119.100",
        "DEL": "121.800",
        "GND": "121.700",
        "TWR": "118.100",
        "DEP": "119.100",
        "APP": "119.100",
    },
    "LIRF": {
        "ATIS": "126.875",
        "DEL": "121.800",
        "GND": "121.900",
        "TWR": "118.700",
        "DEP": "125.500",
        "APP": "125.500",
    },
    "LIMC": {
        "ATIS": "135.075",
        "DEL": "121.900",
        "GND": "121.800",
        "TWR": "118.800",
        "DEP": "126.750",
        "APP": "126.750",
    },
    "EKCH": {
        "ATIS": "122.750",
        "DEL": "121.825",
        "GND": "121.900",
        "TWR": "118.100",
        "DEP": "119.800",
        "APP": "119.800",
    },
    "ENGM": {
        "ATIS": "126.175",
        "DEL": "121.600",
        "GND": "121.900",
        "TWR": "118.300",
        "DEP": "120.100",
        "APP": "120.100",
    },
    "ESSA": {
        "ATIS": "119.000",
        "DEL": "121.625",
        "GND": "121.700",
        "TWR": "118.500",
        "DEP": "126.650",
        "APP": "126.650",
    },
    "EFHK": {
        "ATIS": "135.075",
        "DEL": "121.975",
        "GND": "121.800",
        "TWR": "118.600",
        "DEP": "119.100",
        "APP": "119.100",
    },
    "KJFK": {
        "ATIS": "128.725",
        "DEL": "135.050",
        "GND": "121.900",
        "TWR": "119.100",
        "DEP": "135.900",
        "APP": "125.700",
    },
    "KLAX": {
        "ATIS": "133.800",
        "DEL": "121.400",
        "GND": "121.750",
        "TWR": "120.950",
        "DEP": "124.300",
        "APP": "124.500",
    },
    "OMDB": {
        "ATIS": "131.700",
        "DEL": "124.900",
        "GND": "118.350",
        "TWR": "118.750",
        "DEP": "124.550",
        "APP": "124.550",
    },
    "VHHH": {
        "ATIS": "128.200",
        "DEL": "121.900",
        "GND": "121.600",
        "TWR": "118.400",
        "DEP": "123.800",
        "APP": "119.100",
    },
    "RJAA": {
        "ATIS": "128.250",
        "DEL": "121.900",
        "GND": "121.700",
        "TWR": "118.200",
        "DEP": "124.700",
        "APP": "119.500",
    },
    "WSSS": {
        "ATIS": "128.600",
        "DEL": "121.650",
        "GND": "121.800",
        "TWR": "118.600",
        "DEP": "120.300",
        "APP": "120.300",
    },
}

# FIR / CTR Enroute (Route-Sektoren)
FIR_DB: dict[str, tuple[str, str]] = {
    "LSAS": ("Swiss Radar", "132.850"),
    "EDGG": ("Langen Radar", "124.725"),
    "EDUU": ("Rhein Radar", "125.225"),
    "EDMM": ("München Radar", "125.225"),
    "EDWW": ("Bremen Radar", "125.225"),
    "EDYY": ("Maastricht Radar", "132.850"),
    "LOVV": ("Wien Radar", "134.350"),
    "LIMM": ("Milano Radar", "125.900"),
    "LIRR": ("Roma Radar", "125.100"),
    "LFFF": ("Paris Control", "128.100"),
    "LFBB": ("Bordeaux Control", "128.800"),
    "EGTT": ("London Control", "127.100"),
    "EGPX": ("Scottish Control", "124.050"),
    "EHAA": ("Amsterdam Radar", "125.750"),
    "EBBU": ("Brussels Control", "129.575"),
    "LECM": ("Madrid Control", "133.350"),
    "LECB": ("Barcelona Control", "124.700"),
    "LKAA": ("Praha Radar", "125.825"),
    "LHCC": ("Budapest Radar", "133.800"),
    "EPWW": ("Warszawa Radar", "134.950"),
    "ESAA": ("Sweden Control", "124.650"),
    "EKDK": ("København Control", "134.075"),
    "ENOR": ("Norway Control", "124.700"),
    "EFIN": ("Finland Control", "127.100"),
    "LGGG": ("Athens Control", "129.150"),
    "LTAA": ("Ankara Control", "126.100"),
    "OIIX": ("Tehran Control", "125.700"),
    "KZNY": ("New York Center", "128.300"),
    "KZLA": ("Los Angeles Center", "125.800"),
}

# ICAO-Prefix → typische FIR(s) entlang typischer Routen
PREFIX_FIRS: dict[str, tuple[str, ...]] = {
    "LS": ("LSAS",),
    "ED": ("EDGG", "EDUU", "EDMM"),
    "ET": ("EDGG", "EDUU"),
    "LO": ("LOVV",),
    "LI": ("LIMM", "LIRR"),
    "LF": ("LFFF", "LFBB"),
    "EG": ("EGTT",),
    "EH": ("EHAA",),
    "EB": ("EBBU",),
    "EL": ("EBBU",),
    "LE": ("LECM", "LECB"),
    "LP": ("LPPC",),
    "LK": ("LKAA",),
    "LH": ("LHCC",),
    "EP": ("EPWW",),
    "EK": ("EKDK",),
    "ES": ("ESAA",),
    "EN": ("ENOR",),
    "EF": ("EFIN",),
    "LG": ("LGGG",),
    "LT": ("LTAA",),
}

DEP_ROLES = ("DEL", "GND", "TWR", "DEP")
ARR_ROLES = ("ATIS", "APP", "TWR", "GND")


@dataclass
class FreqEntry:
    role: str
    frequency: str
    label: str = ""
    source: str = ""  # builtin | ourairports | unicom | fir


@dataclass
class AirportFreqs:
    icao: str
    entries: list[FreqEntry] = field(default_factory=list)


def resolve_airport_freqs(icao: str, side: str = "dep") -> AirportFreqs:
    code = (icao or "").strip().upper()
    roles = DEP_ROLES if side == "dep" else ARR_ROLES
    raw = _lookup_airport_raw(code)
    entries: list[FreqEntry] = []
    for role in roles:
        freq = raw.get(role)
        if freq:
            entries.append(
                FreqEntry(role=role, frequency=_fmt(freq), label=role, source=raw.get("_src", "builtin"))
            )
        else:
            # DEP/APP oft gleich APP/DEP – gegenseitig füllen
            alt = raw.get("APP") if role == "DEP" else raw.get("DEP") if role == "APP" else None
            if alt:
                entries.append(
                    FreqEntry(role=role, frequency=_fmt(alt), label=role, source=raw.get("_src", "builtin"))
                )
            else:
                entries.append(
                    FreqEntry(role=role, frequency=UNICOM, label="UNICOM", source="unicom")
                )
    return AirportFreqs(icao=code or "----", entries=entries)


def collect_route_firs(
    origin: str,
    destination: str,
    route: str = "",
    ofp_data: Optional[dict[str, Any]] = None,
) -> list[str]:
    """FIR-Codes entlang der SimBrief-Route (für VATSIM-Filter)."""
    return _collect_fir_codes(origin, destination, route, ofp_data or {})


def resolve_enroute_freqs(
    origin: str,
    destination: str,
    route: str = "",
    ofp_data: Optional[dict[str, Any]] = None,
) -> list[FreqEntry]:
    """FIR/CTR entlang DEP→ARR Route (nur relevante Sektoren)."""
    fir_codes = collect_route_firs(origin, destination, route, ofp_data)
    entries: list[FreqEntry] = []
    seen: set[str] = set()
    for fir in fir_codes:
        if fir in seen or fir not in FIR_DB:
            continue
        seen.add(fir)
        name, freq = FIR_DB[fir]
        entries.append(
            FreqEntry(
                role="CTR",
                frequency=_fmt(freq),
                label=f"{name} ({fir})",
                source="fir",
            )
        )
    return entries


def _lookup_airport_raw(icao: str) -> dict[str, str]:
    if not icao or len(icao) != 4:
        return {}
    if icao in AIRPORT_DB:
        data = dict(AIRPORT_DB[icao])
        data["_src"] = "builtin"
        return data
    oa = _ourairports_lookup(icao)
    if oa:
        oa["_src"] = "ourairports"
        return oa
    return {}


def _ourairports_lookup(icao: str) -> dict[str, str]:
    """Lädt OurAirports-Frequenzen (CSV-Cache) und mappt Typen."""
    try:
        rows = _load_oa_freq_rows()
    except Exception as exc:  # noqa: BLE001
        logger.debug("OurAirports Cache: %s", exc)
        return {}

    mapped: dict[str, str] = {}
    type_map = {
        "ATIS": "ATIS",
        "DEL": "DEL",
        "CLD": "DEL",
        "CLEARANCE": "DEL",
        "GND": "GND",
        "GROUND": "GND",
        "TWR": "TWR",
        "TOWER": "TWR",
        "DEP": "DEP",
        "DEPARTURE": "DEP",
        "APP": "APP",
        "ARR": "APP",
        "APPROACH": "APP",
        "CTR": "APP",
    }
    for row in rows:
        if (row.get("airport_ident") or "").upper() != icao:
            continue
        typ = (row.get("type") or "").upper().strip()
        role = type_map.get(typ)
        if not role:
            # description-basiert
            desc = (row.get("description") or "").upper()
            for key, mapped_role in (
                ("ATIS", "ATIS"),
                ("DELIVERY", "DEL"),
                ("CLEARANCE", "DEL"),
                ("GROUND", "GND"),
                ("TOWER", "TWR"),
                ("DEPARTURE", "DEP"),
                ("APPROACH", "APP"),
                ("ARRIVAL", "APP"),
            ):
                if key in desc:
                    role = mapped_role
                    break
        if not role:
            continue
        try:
            mhz = float(row.get("frequency_mhz") or 0)
        except ValueError:
            continue
        if mhz < 118 or mhz > 137:
            continue
        # erste passende Frequenz je Rolle behalten
        mapped.setdefault(role, f"{mhz:.3f}".rstrip("0").rstrip("."))
    return mapped


def _load_oa_freq_rows() -> list[dict[str, str]]:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_path = CACHE_DIR / "airport-frequencies.csv"
    need_download = True
    if cache_path.exists():
        age = time.time() - cache_path.stat().st_mtime
        if age < OA_CACHE_TTL_S and cache_path.stat().st_size > 1000:
            need_download = False
    if need_download:
        logger.info("OurAirports Frequenzen werden geladen…")
        resp = requests.get(OA_FREQ_URL, timeout=30, headers={"User-Agent": "HomeCockpit/1.0"})
        resp.raise_for_status()
        cache_path.write_bytes(resp.content)
    text = cache_path.read_text(encoding="utf-8", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    return list(reader)


def _collect_fir_codes(
    origin: str,
    destination: str,
    route: str,
    data: dict[str, Any],
) -> list[str]:
    ordered: list[str] = []

    def add(code: str) -> None:
        c = (code or "").strip().upper()
        if len(c) >= 4:
            c = c[:4]
        if c and c not in ordered and c in FIR_DB:
            ordered.append(c)

    # 1) Explizite FIR-Felder im OFP
    for key in ("fir_etops", "fir", "firs"):
        node = data.get(key)
        if isinstance(node, list):
            for item in node:
                if isinstance(item, str):
                    add(item)
                elif isinstance(item, dict):
                    add(str(item.get("fir") or item.get("ident") or item.get("icao") or ""))
        elif isinstance(node, str):
            for part in node.replace(",", " ").split():
                add(part)

    general = data.get("general") or {}
    for key in ("initial_fir", "fir", "dx_rmk"):
        val = general.get(key)
        if isinstance(val, str):
            for part in val.replace(",", " ").split():
                if len(part) == 4 and part.isalpha():
                    add(part)

    # navlog fixes
    navlog = data.get("navlog") or {}
    fixes = navlog.get("fix") if isinstance(navlog, dict) else navlog
    if isinstance(fixes, list):
        for fix in fixes:
            if not isinstance(fix, dict):
                continue
            for key in ("fir", "fir_ident", "is_fir_fix", "airway"):
                val = fix.get(key)
                if isinstance(val, str) and len(val) >= 4 and val[:4].isalpha():
                    add(val[:4])

    # 2) Prefix aus Origin / Destination / Route-ICAOs
    for icao in (origin, destination):
        for fir in PREFIX_FIRS.get((icao or "")[:2], ()):
            add(fir)

    # ICAOs in Route-String (selten)
    import re

    for m in re.finditer(r"\b([A-Z]{4})\b", (route or "").upper()):
        code = m.group(1)
        if code in AIRPORT_DB or code[:2] in PREFIX_FIRS:
            for fir in PREFIX_FIRS.get(code[:2], ()):
                add(fir)

    # 3) Korridor-Heuristik: LS* → ED* = Swiss + Langen + Rhein
    o, d = (origin or "")[:2], (destination or "")[:2]
    if {o, d} == {"LS", "ED"} or (o == "LS" and d == "ED") or (o == "ED" and d == "LS"):
        for fir in ("LSAS", "EDUU", "EDGG"):
            add(fir)

    return ordered


def _fmt(freq: str) -> str:
    try:
        val = float(str(freq).replace(",", "."))
        return f"{val:.3f}"
    except ValueError:
        return str(freq).strip() or UNICOM
