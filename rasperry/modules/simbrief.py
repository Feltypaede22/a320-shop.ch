"""SimBrief OFP-Abruf: Zeiten, Fuel, Frequenzen (Username oder Pilot-ID)."""

from __future__ import annotations

import logging
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import requests

from modules.airport_freqs import (
    AirportFreqs,
    FreqEntry,
    collect_route_firs,
    resolve_airport_freqs,
    resolve_enroute_freqs,
)

logger = logging.getLogger(__name__)

# Re-Export für UI
__all__ = ["SimBriefOfp", "AirportFreqs", "FreqEntry", "fetch_simbrief_ofp"]


@dataclass
class SimBriefOfp:
    origin: str = "----"
    destination: str = "----"
    alternate: str = "----"
    route: str = "—"
    flight_number: str = "----"
    aircraft: str = "----"
    callsign: str = ""  # ATC-Callsign z. B. LX1013
    sid: str = ""
    star: str = ""
    dep_rwy: str = ""
    arr_rwy: str = ""
    initial_alt_ft: Optional[int] = None
    cruise_alt_ft: Optional[int] = None
    ete: str = "--:--"  # reine Flugdauer HH:MM
    eta_zulu: str = "--:-- Z"  # Ankunftszeit Zulu
    eta_utc: Optional[datetime] = None
    fuel_plan_kg: Optional[float] = None
    fuel_capacity_kg: Optional[float] = None
    fuel_percent: Optional[float] = None
    dep_freqs: AirportFreqs = field(default_factory=lambda: AirportFreqs("----"))
    arr_freqs: AirportFreqs = field(default_factory=lambda: AirportFreqs("----"))
    enroute_freqs: list[FreqEntry] = field(default_factory=list)
    fir_codes: list[str] = field(default_factory=list)
    raw_ok: bool = False
    message: str = ""

    def _freq_role(self, side: str, role: str) -> str:
        af = self.dep_freqs if side == "dep" else self.arr_freqs
        for e in getattr(af, "entries", []) or []:
            if str(getattr(e, "role", "")).upper() == role.upper():
                return str(getattr(e, "frequency", "") or "")
        return ""

    def alt_display(self, prefer: str = "initial") -> str:
        """FL-Format für Phraseologie."""
        ft = self.initial_alt_ft if prefer == "initial" else self.cruise_alt_ft
        if ft is None:
            ft = self.cruise_alt_ft or self.initial_alt_ft
        if ft is None:
            return ""
        try:
            v = int(ft)
            if v >= 1000:
                return f"FL{v // 100}"
            return f"FL{v}"
        except (TypeError, ValueError):
            return ""

    def to_phrase_fields(self, *, phase_key: str = "clearance") -> dict[str, str]:
        """Platzhalter für Phraseologie-Buch aus OFP."""
        cs = (self.callsign or self.flight_number or "").strip().upper()
        # Frequenz je Phase
        role_map = {
            "basics": ("dep", "DEL"),
            "confirm_forgot": ("dep", "DEL"),
            "clearance": ("dep", "DEL"),
            "ground": ("dep", "GND"),
            "tower": ("dep", "TWR"),
            "departure": ("dep", "DEP"),
            "enroute": ("dep", "DEP"),
            "hold": ("arr", "APP"),
            "approach": ("arr", "APP"),
            "landing": ("arr", "TWR"),
            "taxi_in": ("arr", "GND"),
            "vfr_unicom": ("dep", "TWR"),
            "special": ("arr", "APP"),
            "emergency": ("arr", "TWR"),
        }
        side, role = role_map.get(phase_key, ("dep", "DEL"))
        freq = self._freq_role(side, role)
        if not freq and side == "arr":
            freq = self._freq_role("arr", "APP") or self._freq_role("dep", "DEP")
        if not freq:
            freq = self._freq_role("dep", "DEL") or self._freq_role("dep", "TWR")

        dep_phases = {
            "basics",
            "confirm_forgot",
            "clearance",
            "ground",
            "tower",
            "departure",
            "vfr_unicom",
        }
        rwy = self.dep_rwy if phase_key in dep_phases else self.arr_rwy
        if not rwy:
            rwy = self.dep_rwy or self.arr_rwy

        wpt = ""
        if self.sid:
            # SID-Name oft erster Fix-Hinweis
            wpt = self.sid.rstrip("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ") or self.sid[:5]
            # besser: SID selbst als WPT-Hinweis belassen wenn leer
            if len(wpt) < 3:
                wpt = self.sid[:5]

        atis_letter = ""  # OFP hat oft keins — leer lassen
        station_map = {
            "basics": "Radio",
            "confirm_forgot": "Delivery",
            "clearance": "Delivery",
            "ground": "Ground",
            "tower": "Tower",
            "departure": "Departure",
            "enroute": "Radar",
            "hold": "Approach",
            "approach": "Approach",
            "landing": "Tower",
            "taxi_in": "Ground",
            "vfr_unicom": "Traffic",
            "special": "Radar",
            "emergency": "Tower",
        }
        return {
            "CALLSIGN": cs,
            "DEP": self.origin if self.origin != "----" else "",
            "ARR": self.destination if self.destination != "----" else "",
            "ALTN": self.alternate if self.alternate != "----" else "",
            "RWY": rwy,
            "SID": self.sid,
            "STAR": self.star,
            "FREQ": freq,
            "ALT": self.alt_display(
                "cruise"
                if phase_key in {"enroute", "approach", "hold"}
                else "initial"
            ),
            "ATIS": atis_letter,
            "APPR": "ILS" if self.arr_rwy else "",
            "WPT": wpt or (self.sid[:5] if self.sid else ""),
            "STATION": station_map.get(phase_key, ""),
            "STAND": "",
            "SQUAWK": "",  # kommt von ATC/VATSIM, nicht OFP
        }

    def ete_display(self) -> str:
        if not self.ete or self.ete in {"--:--", "—"}:
            return "--:-- h"
        return f"{self.ete} h"

    def eta_zulu_display(self) -> str:
        if self.eta_utc is not None:
            return self.eta_utc.strftime("%H:%M ZULU")
        if self.eta_zulu and self.eta_zulu not in {"--:-- Z", "—"}:
            return self.eta_zulu.replace(" Z", " ZULU")
        return "--:-- ZULU"

    def live_countdown(self, in_flight: bool) -> str:
        if not in_flight:
            return "STANDBY / NOT IN FLIGHT"
        if self.eta_utc is None:
            return "COUNTDOWN n/a"
        now = datetime.now(timezone.utc)
        secs = int((self.eta_utc - now).total_seconds())
        if secs < 0:
            return "00:00:00 bis Landung"
        h, rem = divmod(secs, 3600)
        m, s = divmod(rem, 60)
        return f"{h:02d}:{m:02d}:{s:02d} bis Landung"


def fetch_simbrief_ofp(username: str, timeout_s: float = 12.0) -> SimBriefOfp:
    user = (username or "").strip()
    if not user or user.lower() in {"deinusername", "yourusername"}:
        return SimBriefOfp(message="SimBrief Username oder Pilot-ID eingeben", raw_ok=False)

    params: dict[str, str] = {"json": "v2"}
    if user.isdigit():
        params["userid"] = user
    else:
        params["username"] = user

    url = "https://www.simbrief.com/api/xml.fetcher.php"
    try:
        response = requests.get(
            url,
            params=params,
            timeout=timeout_s,
            headers={"User-Agent": "HomeCockpit/1.0"},
        )
    except requests.RequestException as exc:
        logger.warning("SimBrief Netzfehler: %s", exc)
        return SimBriefOfp(message=f"SimBrief offline ({exc})", raw_ok=False)

    if response.status_code == 400:
        return SimBriefOfp(
            message=_parse_error_body(response)
            or "Kein Flugplan vorhanden – OFP in SimBrief generieren",
            raw_ok=False,
        )
    if response.status_code != 200:
        return SimBriefOfp(message=f"SimBrief HTTP {response.status_code}", raw_ok=False)

    try:
        data = response.json()
    except ValueError:
        return SimBriefOfp(message="Ungültige SimBrief-JSON-Antwort", raw_ok=False)
    if not isinstance(data, dict):
        return SimBriefOfp(message="Ungültige SimBrief-Antwort", raw_ok=False)

    fetch = data.get("fetch") or {}
    status = str(fetch.get("status") or "")
    if status.lower().startswith("error"):
        return SimBriefOfp(message=_humanize_status(status), raw_ok=False)

    origin_node = data.get("origin") or {}
    dest_node = data.get("destination") or {}
    origin = _icao(origin_node)
    dest = _icao(dest_node)
    altn = _icao(data.get("alternate") or data.get("alternate_nav"))
    general = data.get("general") or {}
    atc_node = data.get("atc") or {}
    params_node = data.get("params") or {}
    route = str(general.get("route") or general.get("dx_rmk") or "—")
    airline = str(general.get("icao_airline") or "").strip()
    fnum = str(general.get("flight_number") or "").strip()
    flight_number = f"{airline}{fnum}" if airline and fnum else (fnum or "----")
    callsign = str(atc_node.get("callsign") or flight_number or "").strip().upper()
    sid = str(general.get("sid_ident") or "").strip().upper()
    star = str(general.get("star_ident") or "").strip().upper()
    dep_rwy = str(origin_node.get("plan_rwy") or "").strip().upper()
    arr_rwy = str(dest_node.get("plan_rwy") or "").strip().upper()
    initial_alt_ft = _num(general.get("initial_altitude"))
    # ATC initial_alt oft in FL (z. B. 370)
    if initial_alt_ft is None:
        ia = _num(atc_node.get("initial_alt"))
        if ia is not None:
            initial_alt_ft = ia * 100.0 if ia < 1000 else ia
    cruise_alt_ft = initial_alt_ft
    aircraft_node = data.get("aircraft") or {}
    aircraft = str(
        aircraft_node.get("icaocode")
        or aircraft_node.get("name")
        or general.get("aircraft_icao")
        or "----"
    )

    times = data.get("times") or {}
    # ETE: params zuerst, dann times – reine Flugdauer
    ete_raw = (
        params_node.get("est_time_enroute")
        or times.get("est_time_enroute")
        or times.get("sched_time_enroute")
        or times.get("ete")
    )
    ete_secs = _ete_seconds(ete_raw)
    # Blockzeit NICHT als ETE verwenden (das war die Verwechslung)
    if ete_secs is None:
        ete_secs = _ete_seconds(times.get("est_time_enroute"))
    ete = _format_ete_secs(ete_secs) if ete_secs is not None else "--:--"

    # ETA: absolute Ankunftszeit (nicht ETE!)
    eta_utc = _parse_arrival_time(times, params_node)
    if eta_utc is None and ete_secs is not None:
        out = _coerce_time(
            times.get("est_out")
            or times.get("sched_out")
            or times.get("est_off")
            or times.get("sched_off")
        )
        if out is not None:
            eta_utc = out + timedelta(seconds=ete_secs)
    eta_zulu = eta_utc.strftime("%H:%M Z") if eta_utc else "--:-- Z"

    fuel = data.get("fuel") or {}
    plan = _num(fuel.get("plan_ramp") or fuel.get("plan_takeoff"))
    cap = _num(
        fuel.get("max_tanks")
        or aircraft_node.get("max_fuel")
        or (data.get("weights") or {}).get("max_fuel")
    )
    pct = None
    if plan is not None and cap and cap > 0:
        pct = max(0.0, min(100.0, plan / cap * 100.0))
    elif plan is not None:
        land = _num(fuel.get("plan_landing"))
        if land is not None and plan > 0:
            pct = max(0.0, min(100.0, land / plan * 100.0))

    # Statische Lookup-Frequenzen (Referenz) + FIR-Codes für VATSIM-Live-Filter
    dep_freqs = resolve_airport_freqs(origin, side="dep")
    arr_freqs = resolve_airport_freqs(dest, side="arr")
    fir_codes = collect_route_firs(origin, dest, route=route, ofp_data=data)
    enroute = resolve_enroute_freqs(origin, dest, route=route, ofp_data=data)

    return SimBriefOfp(
        origin=origin,
        destination=dest,
        alternate=altn,
        route=route,
        flight_number=flight_number,
        aircraft=aircraft,
        callsign=callsign,
        sid=sid,
        star=star,
        dep_rwy=dep_rwy,
        arr_rwy=arr_rwy,
        initial_alt_ft=int(initial_alt_ft) if initial_alt_ft is not None else None,
        cruise_alt_ft=int(cruise_alt_ft) if cruise_alt_ft is not None else None,
        ete=ete,
        eta_zulu=eta_zulu,
        eta_utc=eta_utc,
        fuel_plan_kg=plan,
        fuel_capacity_kg=cap,
        fuel_percent=pct,
        dep_freqs=dep_freqs,
        arr_freqs=arr_freqs,
        enroute_freqs=enroute,
        fir_codes=fir_codes,
        raw_ok=True,
        message="OFP geladen",
    )


# ---------------------------------------------------------------------------
# Zeiten
# ---------------------------------------------------------------------------

def _parse_arrival_time(times: dict, params: dict) -> Optional[datetime]:
    for key in (
        "est_in",
        "sched_in",
        "eta_zulu",
        "sta_zulu",
        "est_arr",
        "sched_arr",
        "arrive",
        "est_on",
        "sched_on",
    ):
        dt = _coerce_time(times.get(key) or params.get(key))
        if dt is not None:
            return dt
    return None


def _ete_seconds(raw: Any) -> Optional[int]:
    if raw is None or raw == "":
        return None
    text = str(raw).strip()
    if ":" in text:
        try:
            parts = [int(p) for p in text.split(":")]
            if len(parts) == 2:
                return parts[0] * 3600 + parts[1] * 60
            if len(parts) >= 3:
                return parts[0] * 3600 + parts[1] * 60 + parts[2]
        except ValueError:
            return None
    try:
        val = int(float(text))
        # SimBrief liefert ETE oft in Sekunden; Werte < 100 eher Minuten
        if val < 100:
            return val * 60
        return val
    except (TypeError, ValueError):
        return None


def _format_ete_secs(secs: int) -> str:
    h, rem = divmod(max(0, secs), 3600)
    m, _ = divmod(rem, 60)
    return f"{h:02d}:{m:02d}"


def _coerce_time(raw: Any) -> Optional[datetime]:
    if raw is None or raw == "":
        return None

    # SimBrief JSON v2: ISO-8601, z. B. "2026-08-09T20:59:26Z"
    text_raw = str(raw).strip()
    if "T" in text_raw and any(ch.isdigit() for ch in text_raw[:4]):
        iso = text_raw.replace("Z", "+00:00").replace("z", "+00:00")
        try:
            dt = datetime.fromisoformat(iso)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        except ValueError:
            pass

    try:
        ts = int(float(text_raw))
        if ts > 1_000_000_000:
            return datetime.fromtimestamp(ts, tz=timezone.utc)
        if 0 <= ts < 86400:
            now = datetime.now(timezone.utc)
            base = now.replace(hour=0, minute=0, second=0, microsecond=0)
            eta = base + timedelta(seconds=ts)
            if eta < now - timedelta(hours=6):
                eta += timedelta(days=1)
            return eta
    except (TypeError, ValueError):
        pass

    # Reine Uhrzeit "HH:MM" / "HH:MM:SS" (kein Datum)
    text = text_raw.upper().replace("Z", "").replace("UTC", "").strip()
    if re.fullmatch(r"\d{1,2}:\d{2}(:\d{2})?", text):
        try:
            parts = [int(p) for p in text.split(":")]
            now = datetime.now(timezone.utc)
            hh, mm = parts[0] % 24, parts[1] % 60
            ss = (parts[2] if len(parts) > 2 else 0) % 60
            eta = now.replace(hour=hh, minute=mm, second=ss, microsecond=0)
            if eta < now:
                eta += timedelta(days=1)
            return eta
        except (TypeError, ValueError):
            return None

    digits = re.sub(r"\D", "", text)
    if len(digits) >= 4:
        digits = digits[:4]
        hh, mm = int(digits[:2]), int(digits[2:])
        if hh <= 23 and mm <= 59:
            now = datetime.now(timezone.utc)
            eta = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
            if eta < now:
                eta += timedelta(days=1)
            return eta
    return None


def _icao(node: Any) -> str:
    if isinstance(node, dict):
        return str(node.get("icao_code") or node.get("icao") or "----").upper()
    if isinstance(node, str) and node:
        return node.upper()
    return "----"


def _num(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _parse_error_body(response: requests.Response) -> str:
    text = (response.text or "").strip()
    try:
        data = response.json()
        if isinstance(data, dict):
            fetch = data.get("fetch") or {}
            status = str(fetch.get("status") or fetch.get("status_text") or "")
            if status:
                return _humanize_status(status)
    except ValueError:
        pass
    try:
        root = ET.fromstring(text)
        status_el = root.find(".//status")
        if status_el is not None and status_el.text:
            return _humanize_status(status_el.text)
    except ET.ParseError:
        pass
    clean = " ".join(re.sub(r"<[^>]+>", " ", text).split())
    return _humanize_status(clean[:180]) if clean else ""


def _humanize_status(status: str) -> str:
    s = (status or "").strip()
    low = s.lower()
    if "no flight plan" in low or "on file" in low:
        return "Kein OFP vorhanden – in SimBrief generieren, dann erneut laden"
    if s.lower().startswith("error:"):
        return s[6:].strip() or s
    return s or "SimBrief Fehler"
