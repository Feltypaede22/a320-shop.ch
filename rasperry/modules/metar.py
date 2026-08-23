"""METAR-Abruf (NOAA tgftp) + Flight-Category Decode."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Optional

import requests

logger = logging.getLogger(__name__)

NOAA_METAR_URL = (
    "https://tgftp.nws.noaa.gov/data/observations/metar/stations/{icao}.TXT"
)


@dataclass
class MetarInfo:
    icao: str
    raw: str = ""
    category: str = "—"  # VFR / MVFR / IFR / LIFR / UNK
    wind: str = "—"
    temperature_c: Optional[float] = None
    dewpoint_c: Optional[float] = None
    qnh_hpa: Optional[int] = None
    visibility_sm: Optional[float] = None
    ceiling_ft: Optional[int] = None
    ok: bool = False
    message: str = ""


def fetch_metar(icao: str, timeout_s: float = 8.0) -> Optional[str]:
    """Roh-METAR-Zeile (Kompatibilität)."""
    info = fetch_metar_info(icao, timeout_s=timeout_s)
    return info.raw if info.ok else None


def fetch_metar_info(icao: str, timeout_s: float = 8.0) -> MetarInfo:
    code = (icao or "").strip().upper()
    if len(code) != 4 or not code.isalpha():
        return MetarInfo(icao=code or "----", message="Ungültiger ICAO")

    url = NOAA_METAR_URL.format(icao=code)
    try:
        response = requests.get(
            url,
            timeout=timeout_s,
            headers={"User-Agent": "HomeCockpit/1.0"},
        )
        response.raise_for_status()
        text = (response.text or "").strip()
    except requests.RequestException as exc:
        logger.warning("METAR NOAA fehlgeschlagen (%s): %s", code, exc)
        # Fallback aviationweather.gov
        return _fetch_aviationweather(code, timeout_s) or MetarInfo(
            icao=code, message=f"METAR offline ({exc})"
        )

    # Datei: erste Zeile oft Datum, zweite METAR
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    raw = ""
    for line in lines:
        if line.upper().startswith(code):
            raw = line
            break
    if not raw and lines:
        raw = lines[-1]

    if not raw:
        return MetarInfo(icao=code, message="METAR leer")

    return parse_metar(code, raw)


def _fetch_aviationweather(icao: str, timeout_s: float) -> Optional[MetarInfo]:
    url = (
        "https://aviationweather.gov/api/data/metar"
        f"?ids={icao}&format=raw&hours=0&taf=false"
    )
    try:
        response = requests.get(
            url,
            timeout=timeout_s,
            headers={"User-Agent": "HomeCockpit/1.0"},
        )
        response.raise_for_status()
        text = (response.text or "").strip()
        if not text:
            return None
        return parse_metar(icao, text.splitlines()[0].strip())
    except requests.RequestException:
        return None


def parse_metar(icao: str, raw: str) -> MetarInfo:
    info = MetarInfo(icao=icao, raw=raw, ok=True, message="OK")

    # Wind: 27015KT / 27015G25KT / VRB03KT
    wind_m = re.search(r"\b((?:VRB|\d{3})\d{2}(?:G\d{2})?KT)\b", raw)
    if wind_m:
        info.wind = wind_m.group(1)

    # CAVOK ⇒ VFR (>=10 km Sicht, keine signifikante Bewölkung)
    if re.search(r"\bCAVOK\b", raw):
        info.visibility_sm = 10.0
        info.ceiling_ft = None
    else:
        # Visibility statute miles: 10SM / 3SM / 1/2SM / P6SM
        vis_m = re.search(r"\b(P?\d+(?:/\d+)?SM)\b", raw)
        if vis_m:
            info.visibility_sm = _parse_sm(vis_m.group(1))
        else:
            # meters e.g. 9999 / 3000 (nicht als Temp missbrauchen)
            vis_m2 = re.search(r"\b(\d{4})\b", raw)
            if vis_m2:
                meters = int(vis_m2.group(1))
                if meters >= 50:  # 0000–9999 Sicht
                    info.visibility_sm = meters / 1609.34

        # Ceiling: lowest BKN/OVC
        ceilings = [
            int(m.group(2)) * 100
            for m in re.finditer(r"\b(BKN|OVC)(\d{3})\b", raw)
        ]
        if ceilings:
            info.ceiling_ft = min(ceilings)

    # Temp/Dew: M02/M05 or 15/08
    td = re.search(r"\b(M?\d{2})/(M?\d{2})\b", raw)
    if td:
        info.temperature_c = _parse_temp(td.group(1))
        info.dewpoint_c = _parse_temp(td.group(2))

    # QNH: A2992 (inHg) or Q1013
    q = re.search(r"\bQ(\d{4})\b", raw)
    if q:
        info.qnh_hpa = int(q.group(1))
    else:
        a = re.search(r"\bA(\d{4})\b", raw)
        if a:
            inhg = int(a.group(1)) / 100.0
            info.qnh_hpa = int(round(inhg * 33.8639))

    # CAVOK / hohe Sicht ohne Ceiling → VFR
    if re.search(r"\bCAVOK\b", raw) or (
        info.visibility_sm is not None
        and info.visibility_sm > 5
        and info.ceiling_ft is None
    ):
        info.category = "VFR"
    else:
        info.category = flight_category(info.visibility_sm, info.ceiling_ft)
    return info


def flight_category(
    visibility_sm: Optional[float], ceiling_ft: Optional[int]
) -> str:
    """FAA-ähnliche Kategorien."""
    vis = visibility_sm
    ceil = ceiling_ft

    # fehlende Decks: konservativ UNK wenn beides fehlt
    if vis is None and ceil is None:
        return "UNK"

    def is_lifr() -> bool:
        return (vis is not None and vis < 1.0) or (ceil is not None and ceil < 500)

    def is_ifr() -> bool:
        return (vis is not None and vis < 3.0) or (ceil is not None and ceil < 1000)

    def is_mvfr() -> bool:
        return (vis is not None and vis <= 5.0) or (
            ceil is not None and ceil <= 3000
        )

    if is_lifr():
        return "LIFR"
    if is_ifr():
        return "IFR"
    if is_mvfr():
        return "MVFR"
    return "VFR"


def _parse_sm(token: str) -> Optional[float]:
    t = token.upper().replace("SM", "")
    if t.startswith("P"):
        return 6.0
    if "/" in t:
        try:
            a, b = t.split("/", 1)
            return float(a) / float(b)
        except ValueError:
            return None
    try:
        return float(t)
    except ValueError:
        return None


def _parse_temp(token: str) -> Optional[float]:
    try:
        if token.startswith("M"):
            return -float(token[1:])
        return float(token)
    except ValueError:
        return None
