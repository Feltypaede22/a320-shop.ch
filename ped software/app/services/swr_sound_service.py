"""SWR — Fenix-Cabin-Ansagen in exakter Trigger-Reihenfolge (projektintern)."""
from __future__ import annotations
import configparser, csv, json, logging, re, subprocess, tempfile, threading, time, urllib.error as urllib, urllib.request as urllib
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from PySide6.QtCore import QObject, QThread, QTimer, QUrl, Signal, Slot
from app.services.backend_lvar_client import BackendLvarClient
from app.services.backend_simvar_client import BackendSimVarClient
from app.services.settings_manager import SettingsManager
from app.services.sim_backend.shared import peek_shared_sim_backend, try_acquire_shared_sim_backend, try_upgrade_shared_backend_to_wasm

from app.services.swr_library import build_library, normalize_runway, resolve_announcement_files, scan_runway_variants
from app.services.swr_sound_packs import list_sound_pack_choices, resolve_pack_path, resolve_sound_pack, sync_desktop_pack_if_empty
from app.services.swr_runway import detect_runway_designator
from app.services.sim_backend.wasm_push import add_lvar_listener, add_listener, lvar_cache_get, remove_lvar_listener, remove_listener; _log = logging.getLogger(__name__); SWR_SUFFIXES = {".occ", ".mp3", ".ogg", ".wav"}; CAB_VOLUME_LVAR = "A_ASP_CAB_VOLUME"
FENIX_ANNOUNCEMENT_SEQUENCE: "tuple[tuple[str, tuple[str, ...]], ...]" = (("boarding_welcome", ("BoardingWelcome", "BoardingWelcome[Refueling]")), ("arm_doors", ("ArmDoors")), ("presafety_briefing", ("PreSafetyBriefing")), ("safety_briefing", ("SafetyBriefing")), ("cabin_dim_takeoff", ("CabinDimTakeoff")), ("crew_seats_takeoff", ("CrewSeatsTakeoff")), ("secure_takeoff", ("CallCabinSecureTakeoff")), ("after_takeoff", ("AfterTakeoff")), ("fasten_seatbelt", ("FastenSeatbelts")), ("descent_seatbelts", ("DescentSeatbelts")), ("crew_seats_landing", ("CrewSeatsLanding")), ("secure_landing", ("CallCabinSecureLanding")), ("after_landing", ("AfterLanding")), ("disarm_doors", ("DisarmDoors")), ("disembark", ("DisembarkStarted", "BoardingComplete")))
FENIX_PREREQUISITES: "dict[str, tuple[str, ...]]" = {"presafety_briefing": ("arm_doors"), "safety_briefing": ("presafety_briefing"), "cabin_dim_takeoff": ("safety_briefing"), "crew_seats_takeoff": ("cabin_dim_takeoff"), "secure_takeoff": ("crew_seats_takeoff"), "after_takeoff": ("secure_takeoff"), "fasten_seatbelt": ("after_takeoff"), "descent_seatbelts": ("fasten_seatbelt"), "crew_seats_landing": ("descent_seatbelts"), "secure_landing": ("crew_seats_landing"), "after_landing": ("secure_landing"), "disarm_doors": ("after_landing"), "disembark": ("after_landing")}

OPTIONAL_TRIGGERS = frozenset({"fasten_seatbelt", "cabin_dim_takeoff", "presafety_briefing"}); AIRPORT_SOUND_NAMES = ("Airport-Sounds", "AirportSound", "Airport", "AirportSounds", "AirportAmbience", "AirportBackground", "airport-sounds", "airportsound"); WARMUP_SEC = 5.0; STABLE_GROUND_POLLS = 5; MIN_AIRBORNE_BEFORE_LANDING_SEC = 90.0
SWR_SIMVAR_SUBSCRIPTIONS: "tuple[str, ...]" = ("(A:SIM ON GROUND, Bool)", "(A:GENERAL ENG COMBUSTION:1, Bool)", "(A:GENERAL ENG COMBUSTION:2, Bool)", "(A:GROUND VELOCITY, Knots)", "(A:PLANE ALT ABOVE GROUND, Feet)", "(A:VERTICAL SPEED, Feet per minute)", "(A:PLANE FLIGHT PHASE, Enum)", "(A:CABIN SEATBELTS ALERT SWITCH, Bool)", "(A:SPOILERS LEFT POSITION, Percent)", "(A:SPOILERS RIGHT POSITION, Percent)", "(A:LIGHT LOGO, Bool)", "(A:ATC RUNWAY SELECTED, Bool)", "(A:NAV LOC RUNWAY NUMBER, Number)", "(A:PUSHBACK WAIT, Bool)", "(A:PUSHBACK STATE, Enum)", "(A:PLANE HEADING DEGREES MAGNETIC, Degrees)", "(A:ATC RUNWAY NUMBER, Number)", "(A:ATC RUNWAY DESIGNATOR, Enum)", "(A:PLANE LATITUDE, Degrees)", "(A:PLANE LONGITUDE, Degrees)", "(A:EXTERNAL POWER ON:1, Bool)", "(A:BRAKE PARKING INDICATOR, Bool)", "(A:BRAKE PARKING POSITION, Position)", "(A:SURFACE TYPE, Enum)")

SWR_PROBE_LAT_LVAR = "L:FDC_SWR_LAT"; SWR_PROBE_LON_LVAR = "L:FDC_SWR_LON"; _PROBE_POSITION_AT = 0.0
SWR_LVAR_SUBSCRIPTIONS: "tuple[str, ...]" = (SWR_PROBE_LAT_LVAR, SWR_PROBE_LON_LVAR, "L:S_AIRPORT_IDENT", "L:AIRPORT_IDENT",
    
    "L:S_DEPARTURE_ICAO", "L:S_DESTINATION_ICAO", "L:A32NX_FMGC_DEPARTURE_AIRPORT", "L:A32NX_FMGC_DESTINATION_AIRPORT", "L:FSDT_GSX_PARKINGSTATE", "L:FSDT_GSX_SetGate_Name", "L:FSDT_GSX_SetGate_Number", "L:FSDT_GSX_SetGate_Suffix", "L:FSDT_GSX_PARKING_NAME", "L:FSDT_GSX_PARKINGNAME", "L:FSDT_GSX_PARKING_NUMBER", "L:FSDT_GSX_PARKING_SUFFIX", "L:FSDT_GSX_GATE_NAME", "L:FSDT_GSX_GATE_NUMBER", "L:FSDT_GSX_GATE_SUFFIX", "L:FSDT_GSX_AIRPORT", "L:FSDT_GSX_CURRENTAIRPORT")

_AIRPORTS_DB = None
_AIRPORT_GEO_CACHE: "dict[str, object]" = {"lat": 0.0, "lon": 0.0, "icao": "", "at": 0.0}
_RUNWAY_DB_CACHE: "dict[str, object]" = {"loaded": False, "by_airport": {}}
FLIGHT_SEGMENT_LABELS: "dict[str, str]" = {"gate": "Gate", "boarding": "Boarding", "pushback": "Pushback", "taxi": "Taxi", "takeoff": "Takeoff", "climb": "Steigflug", "cruise": "Cruise", "descent": "Sinkflug", "approach": "Approach", "landing": "Landing", "taxi_in": "Taxi"}
_SEGMENT_ALIASES: "dict[str, str]" = {"runway": "takeoff"}

def _embedded_swr_resources() -> "Path":
    try:
        from app.resources.swr import RESOURCES_DIR
        return RESOURCES_DIR
    except ImportError:
        pass
    
    return (Path(__file__).parent.parent) / "resources" / "swr"

def default_swr_folder() -> "Path":
    return _embedded_swr_resources()

def _normalize_stem(name: "str") -> "str":
    stem = name.lower()
    if "[" in stem:
        stem = stem.split("[", 1)[0]
    return stem.strip()

def _is_audio_payload(data: "bytes") -> "bool":
    if len(data) < 4:
        return False
    elif data.startswith("OggS") and data.startswith("RIFF") or data.startswith("ID3"):
        return True
    return data[:2] in ("��", "��", "��")

def resolve_playable_path(path: "Path") -> "Path | None":
    if not path.is_file():
        return None
    suffix = path.suffix.lower()
    if suffix not in SWR_SUFFIXES:
        return None
    try:
        data = path.read_bytes()
        if not _is_audio_payload(data):
            return None
        elif suffix in (".mp3", ".ogg", ".wav"):
            return path
        ext = ".mp3"
        cache_dir = Path(tempfile.gettempdir()) / "fenix_swr_cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        cached = cache_dir / f"{path.stem}_{path.stat().st_mtime_ns}{ext}"
        if cached.exists() and cached.stat().st_size != len(data):
            cached.write_bytes(data)
        return cached
    except OSError:
        pass

def _format_runway_for_tts(runway: "str") -> "str":
    runway = runway.strip().upper()
    if not runway:
        return ""
    suffix_map = {"L": "left", "R": "right", "C": "center"}
    if runway[-1] in suffix_map:
        suffix = " " + suffix_map[runway[-1]]
        digits = runway[:-1]
    else:
        suffix = ""
        digits = runway
    try:
        num = int(digits)
        spoken_digits = " ".join((_digit_word(d) for d in f"{num:02d}"))
        return spoken_digits + suffix
    except:
        pass

def _digit_word(d: "str") -> "str":
    words = {"0": "zero", "1": "one", "2": "two", "3": "three", "4": "four", "5": "five", "6": "six", "7": "seven", "8": "eight", "9": "niner"}
    return words.get(d, d)

def generate_runway_tts(runway: "str") -> "Path | None":
    if not runway:
        return None
    normalized = runway.strip().upper(); generic = normalized in ("AUTO", "GENERIC", "UNKNOWN"); spoken = _format_runway_for_tts(runway)
    if not spoken and generic:
        return None
    safe = runway.replace("/", "_").replace("\\", "_").replace(" ", "_"); tmp = Path(tempfile.gettempdir()) / f"swr_runway_v3_{safe}.wav"
    if tmp.exists() and tmp.stat().st_size > 100:
        return tmp
    elif generic:
        text = "Cabin crew, arm doors and crosscheck. We are now on the runway."
    
    else:
        text = f"Cabin crew, arm doors and crosscheck. Runway {spoken}."
    tmp_str = str(tmp).replace("\\", "/"); text_escaped = text.replace("'", "''"); ps_cmd = f"Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; $voice = $null; $preferred = @('zira','katja','heda','hortense','david','mark'); foreach ($name in $preferred) {{   $v = $s.GetInstalledVoices() | ForEach-Object {{ $_.VoiceInfo }} |        Where-Object {{ $_.Name.ToLower().Contains($name) }} | Select-Object -First 1;   if ($v -ne $null) {{ $voice = $v.Name; break; }} }}; if ($voice -eq $null) {{   $voice = ($s.GetInstalledVoices() | ForEach-Object {{ $_.VoiceInfo.Name }} | Select-Object -First 1); }}; if ($voice) {{ try {{ $s.SelectVoice($voice) }} catch {{}} }}; $s.Volume = 100; $s.Rate = 1; $s.SetOutputToWaveFile('{tmp_str}'); $s.Speak('{text_escaped}'); $s.Dispose()"
    try:
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_cmd], capture_output=True, timeout=12)
        if tmp.exists() and tmp.stat().st_size > 100:
            return tmp
    except Exception:
        pass

def _detect_runway_from_heading(heading_deg: "float") -> "str":
    if heading_deg < 0:
        return ""
    number = int(round(heading_deg / 10.0)) % 36
    if number == 0:
        number = 36
    return f"{number:02d}"

@dataclass
class _SimSnapshot:
    on_ground: "bool"
    engine: "bool"
    engine2: "bool"
    gs: "float"
    alt: "float"
    vs: "float"
    flight_phase: "int"
    seatbelt: "bool"
    seatbelt_toggled_on: "bool"
    spoilers_deployed: "bool"
    logo_light: "bool"
    prev_on_ground: "bool"
    airborne_ever: "bool"
    ground_stable: "bool"
    segment: "str"
    pushback: "bool"
    parking_brake: "bool"
    departure_started: "bool"
    heading_mag: "float"
    atc_runway_number: "float"
    atc_runway_designator: "int"
    atc_runway_selected: "bool"
    
    @property
    def on_runway_hold(self) -> "bool":
        if not self.segment == "takeoff":
            self.segment == "takeoff"
            if self.segment == "taxi":
                self.segment == "taxi"
                if self.engine2:
                    self.engine2
        
        return not self.pushback and self.gs < 8.0 and (self.atc_runway_selected or self.atc_runway_number > 0 or self.heading_mag > 0)
    
    @property
    def climb_phase(self) -> "bool":
        return self.segment == "climb" or self.flight_phase == 3
    
    @property
    def descent_phase(self) -> "bool":
        return self.segment in ("descent", "landing", "approach")
    
    @property
    def done_phase(self) -> "bool":
        return self.segment in ("landing", "taxi_in") and self.on_ground and self.airborne_ever
    
    @property
    def just_landed(self) -> "bool":
        return self.ground_stable and self.on_ground and not self.prev_on_ground and self.airborne_ever

def _pushback_active(simvars: "BackendSimVarClient", *, on_ground: "bool", gs: "float", engine: "bool", flight_phase: "int") -> "bool":
    if not on_ground:
        return False
    moving = gs >= 0.4
    if _sim_bool(simvars, "PUSHBACK WAIT") and moving:
        return True
    state = int(_sim_float(simvars, "PUSHBACK STATE", "Enum"))
    if state > 0 and moving:
        return True
    elif not gs >= 1.0 and gs < 22.0 and flight_phase <= 1 and engine:
        return True
    return False

def _parking_brake_set(simvars: "BackendSimVarClient") -> "bool":
    if _sim_bool(simvars, "BRAKE PARKING INDICATOR"):
        return True
    pos = _sim_float(simvars, "BRAKE PARKING POSITION", "Position")
    return pos > 0.05

def _decode_packed_ascii(value: "float", *, max_len: "int") -> "str":
    try:
        n = int(round(float(value)))
        if n <= 0:
            return ""
        for byte_order in ("le", "be"):
            chars = []
            if byte_order == "le":
                temp = n
                if temp > 0 and len(chars) < max_len:
                    code = temp & 255
                    if code == 0:
                        pass
                    elif 32 <= code <= 126:
                        chars.append(chr(code))
                else:
                    temp >>= 8
                    if temp > 0 and len(chars) < max_len:
                        pass
                text = "".join(reversed(chars))
            else:
                for shift in range((max_len - 1) * 8, -1, -8):
                    code = n >> shift & 255
                    if code == 0:
                        continue
                    elif 32 <= code <= 126:
                        chars.append(chr(code))
                text = "".join(chars)
            text = text.strip().upper()
            if not len(text) >= 3:
                continue
            if not text.replace(" ", "").isalnum():
                continue
        return text[:max_len]
        return ""
    except:
        pass

def _lvar_cached(name: "str", *, max_age: "float") -> "float | None":
    from app.services.sim_backend.wasm_push import lvar_cache_get; raw = lvar_cache_get(name if name.startswith("L:") else f"L:{name}", max_age=max_age)
    if raw is None:
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        pass

def _lvar_cached_raw(name: "str", *, max_age: "float"):
    from app.services.sim_backend.wasm_push import lvar_cache_get
    if name.startswith("L:"):
        return lvar_cache_get(name, max_age=max_age)
    
    return lvar_cache_get(f"L:{name}", max_age=max_age)

def _decode_lvar_text(raw_value, *, max_len: "int") -> "str":
    if raw_value is None:
        return ""
    elif isinstance(raw_value, str):
        text = raw_value.strip().upper()
        if text:
            return text[:max_len]
        return ""
    decoded = _decode_packed_ascii(raw_value, max_len=max_len)
    return decoded.strip().upper()

def _as_float(raw_value) -> "float | None":
    try:
        return float(raw_value)
    except (TypeError, ValueError):
        pass

def _extract_gate_token(text: "str") -> "str":
    raw = (text or "").strip().upper()
    if not raw:
        return ""
    compact = re.sub("\\s+", " ", raw); kw = re.search("\\b(?:GATE|STAND|PARKING)\\s*([A-Z]{0,2})\\s*[- ]?\\s*(\\d{1,3}[A-Z]?)\\b", compact)
    if kw:
        prefix = (kw.group(1) or "").strip()
        number = (kw.group(2) or "").strip()
        token = f"{prefix}{number}".strip()
        if any((ch.isdigit() for ch in token)):
            return token
    compact_token = re.search("\\b([A-Z]{1,2}\\d{1,3}[A-Z]?)\\b", compact)
    if compact_token:
        return compact_token.group(1).strip()
    stripped = compact.strip()
    if stripped.isdigit() and 1 <= len(stripped) <= 3:
        return stripped
    return ""

def _airport_icao_from_lvar_cache() -> "str":
    for key in ("L:S_AIRPORT_IDENT", "L:AIRPORT_IDENT", "L:S_DEPARTURE_ICAO", "L:S_DESTINATION_ICAO", "L:A32NX_FMGC_DEPARTURE_AIRPORT", "L:A32NX_FMGC_DESTINATION_AIRPORT", "L:FSDT_GSX_AIRPORT", "L:FSDT_GSX_CURRENTAIRPORT"):
        raw = _lvar_cached_raw(key, max_age=60.0)
        if raw is None:
            continue
        decoded = _decode_lvar_text(raw, max_len=4)
        if decoded:
            return decoded
    
    return _airport_icao_from_gsx_profile_hint()

def _airport_icao_from_live_lvars() -> "str":
    for key in ("L:FSDT_GSX_AIRPORT", "L:FSDT_GSX_CURRENTAIRPORT", "L:S_AIRPORT_IDENT", "L:AIRPORT_IDENT", "L:S_DEPARTURE_ICAO", "L:S_DESTINATION_ICAO", "L:A32NX_FMGC_DEPARTURE_AIRPORT", "L:A32NX_FMGC_DESTINATION_AIRPORT"):
        raw = _lvar_cached_raw(key, max_age=20.0)
        if raw is None:
            continue
        decoded = _decode_lvar_text(raw, max_len=4)
        if decoded:
            return decoded
    
    return ""

def _gsx_profile_hint() -> "tuple[str, str]":
    """Lese neuesten GSX-Profil-Hinweis (ICAO + Gate) aus Virtuali-INI."""
    try:
        from app.services.sim_backend.wasm_push import lvar_cache_snapshot
        snapshot = lvar_cache_snapshot(max_age=20.0)
    except Exception:
        snapshot = {}
    
    parking = _lvar_cached("L:FSDT_GSX_PARKINGSTATE", max_age=20.0)
    gate_num = _lvar_cached("L:FSDT_GSX_SetGate_Number", max_age=20.0)
    gate_name_raw = _lvar_cached_raw("L:FSDT_GSX_SetGate_Name", max_age=20.0)
    gate_name_txt = _decode_lvar_text(gate_name_raw, max_len=24)
    gsx_active = ((parking is not None and parking > 0) or (gate_num is not None and gate_num > 0) or bool(gate_name_txt) or any(("FSDT_GSX" in str(k).upper() for k in snapshot)))
    if not gsx_active:
        return ("", "")
    
    root = Path.home() / "AppData" / "Roaming" / "Virtuali" / "GSX" / "MSFS"
    if not root.is_dir():
        return ("", "")
    
    preferred_airport = _airport_icao_from_live_lvars()
    
    plane_lat = None
    plane_lon = None
    try:
        from app.services.sim_backend.wasm_push import lvar_cache_get
        for lat_key, lon_key in ((SWR_PROBE_LAT_LVAR, SWR_PROBE_LON_LVAR), ("(A:PLANE LATITUDE, Degrees)", "(A:PLANE LONGITUDE, Degrees)"), ("(A:PLANE LATITUDE, degrees)", "(A:PLANE LONGITUDE, degrees)")):
            lat_raw = lvar_cache_get(lat_key, max_age=20.0)
            lon_raw = lvar_cache_get(lon_key, max_age=20.0)
            lat = _as_float(lat_raw)
            lon = _as_float(lon_raw)
            if lat is not None and lon is not None and (abs(lat) >= 0.01 or abs(lon) >= 0.01):
                plane_lat, plane_lon = (lat, lon)
                break
    except Exception:
        pass
    
    if not preferred_airport and plane_lat is not None and plane_lon is not None:
        preferred_airport = _lookup_nearest_airport_icao(plane_lat, plane_lon)
    
    newest_ini = None
    newest_mtime = 0.0
    preferred_ini = None
    preferred_mtime = 0.0
    for ini in root.glob("*.ini"):
        stem = ini.stem.upper()
        if len(stem) < 4 or not stem[:4].isalpha():
            continue
        icao = stem[:4]
        try:
            mtime = ini.stat().st_mtime
        except OSError:
            continue
        if mtime >= newest_mtime:
            newest_mtime = mtime
            newest_ini = ini
        if preferred_airport and icao == preferred_airport and mtime >= preferred_mtime:
            preferred_mtime = mtime
            preferred_ini = ini
    
    selected_ini = preferred_ini or newest_ini
    if selected_ini is None:
        return ("", "")
    
    stem = selected_ini.stem.upper()
    airport = stem[:4] if len(stem) >= 4 and stem[:4].isalpha() else preferred_airport
    
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str
    gate_token = ""
    try:
        parser.read(selected_ini, encoding="utf-8")
    except Exception:
        parser = configparser.ConfigParser(interpolation=None)
    
    best_choice = None
    for section in parser.sections():
        section_up = str(section).upper().strip()
        token = _extract_gate_token(section_up)
        if not token:
            continue
        
        score = 0
        if section_up.startswith("GATE"):
            score += 10
        if section_up.startswith("STAND") or section_up.startswith("PARKING"):
            score += 8
        if " CARGO" in section_up or "RAMP" in section_up:
            score -= 3
        
        sec_lat = None
        sec_lon = None
        for key, val in parser.items(section):
            if str(key).strip().lower() != "this_parking_pos":
                continue
            nums = re.findall("[-+]?\\d+(?:\\.\\d+)?", str(val))
            if len(nums) >= 2:
                sec_lat = _as_float(nums[0])
                sec_lon = _as_float(nums[1])
            break
        
        if plane_lat is not None and plane_lon is not None and sec_lat is not None and sec_lon is not None:
            distance = (sec_lat - plane_lat) ** 2 + (sec_lon - plane_lon) ** 2
        else:
            distance = 999999.0
        
        choice = (distance, -score, token)
        if best_choice is None or choice < best_choice:
            best_choice = choice
    
    if best_choice is not None:
        gate_token = best_choice[2]
    
    gate_label = f"Gate {gate_token}" if gate_token else ""
    return (airport, gate_label)

def _airport_icao_from_gsx_profile_hint() -> "str":
    airport, _ = _gsx_profile_hint()
    return airport

def _gate_from_gsx_profile_hint() -> "str":
    _, gate = _gsx_profile_hint()
    return gate

def _lookup_nearest_airport_icao(lat_deg: "float", lon_deg: "float") -> "str":
    if abs(lat_deg) < 0.01 and abs(lon_deg) < 0.01:
        return ""
    try:
        import math
        db = _get_airports_db()
        best_icao = ""
        best_dist = 40.0
        for icao in db.icao_codes:
            if len(icao) != 4:
                continue
            info = db.find_by_icao_code(icao)
            if not info:
                continue
            a_lat = float(info.get("latitude") or 0)
            a_lon = float(info.get("longitude") or 0)
            dlat = math.radians(a_lat - lat_deg)
            dlon = math.radians(a_lon - lon_deg)
            a = math.sin(dlat / 2)**2 + math.cos(math.radians(lat_deg)) * math.cos(math.radians(a_lat)) * math.sin(dlon / 2)**2
            dist_km = 12742.0 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
            if not dist_km < best_dist:
                continue
            best_dist = dist_km
            best_icao = str(icao).upper()
        return best_icao
        return ""
    except ImportError:
        logging.getLogger(__name__).warning("Flughafen-Erkennung: Paket 'airports' fehlt — bitte pip install airports>=0.1.2")
    except Exception as exc:
        logging.getLogger(__name__).debug("Airports-DB: %s", exc)
    except Exception:
        pass
    return ""

def _probe_position_via_mf() -> "None":
    global _PROBE_POSITION_AT
    now = time.monotonic()
    if now - _PROBE_POSITION_AT < 1.0:
        return None
    _PROBE_POSITION_AT = now
    try:
        from app.services.wasm_interface_service import WasmInterfaceService
        svc = WasmInterfaceService.instance()
        if not svc.is_connected:
            return None
        lat_short = SWR_PROBE_LAT_LVAR[2:]
        lon_short = SWR_PROBE_LON_LVAR[2:]
        svc.send_mf_command(f"MF.SimVars.Set.1 (A:PLANE LATITUDE, degrees) (>L:{lat_short})", settle_s=0.0)
        svc.send_mf_command(f"MF.SimVars.Set.1 (A:PLANE LONGITUDE, degrees) (>L:{lon_short})", settle_s=0.0)
    except Exception:
        pass

def _read_position_deg(simvars: "BackendSimVarClient") -> "tuple[float, float]":
    from app.services.sim_backend.wasm_push import lvar_cache_get
    for lat_key, lon_key in ((SWR_PROBE_LAT_LVAR, SWR_PROBE_LON_LVAR), ("(A:PLANE LATITUDE, Degrees)", "(A:PLANE LONGITUDE, Degrees)"), ("(A:PLANE LATITUDE, degrees)", "(A:PLANE LONGITUDE, degrees)")):
        raw_lat = lvar_cache_get(lat_key, max_age=15.0)
        raw_lon = lvar_cache_get(lon_key, max_age=15.0)
        if raw_lat is None:
            continue
        elif raw_lon is None:
            continue
        lon = float(raw_lon)
        lat = float(raw_lat)
        if not abs(lat) >= 0.01 and abs(lon) >= 0.01:
            pass
    
    return (lat, lon)
    
    lat = _sim_float(simvars, "PLANE LATITUDE", "Degrees"); lon = _sim_float(simvars, "PLANE LONGITUDE", "Degrees")
    if abs(lat) >= 0.01 or abs(lon) >= 0.01:
        return (lat, lon)
    elif _swr_simvar_poller is not None:
        lat = _swr_simvar_poller.get("PLANE LATITUDE", "Degrees") or 0.0
        lon = _swr_simvar_poller.get("PLANE LONGITUDE", "Degrees") or 0.0
        if abs(lat) >= 0.01 or abs(lon) >= 0.01:
            return (lat, lon)
    _probe_position_via_mf(); raw_lat = lvar_cache_get(SWR_PROBE_LAT_LVAR, max_age=5.0); raw_lon = lvar_cache_get(SWR_PROBE_LON_LVAR, max_age=5.0)
    if raw_lat is not None and raw_lon is None:
        return (float(raw_lat), float(raw_lon))
    return (0.0, 0.0)

_airport_lookup_callback: "Callable[[str], None] | None" = None

_airport_lookup_inflight = False
_airport_lookup_pending: "tuple[float, float] | None" = None

_airport_lookup_lock = threading.Lock()
def _schedule_airport_lookup(lat_deg: "float", lon_deg: "float") -> "None":
    global _airport_lookup_pending
    global _airport_lookup_inflight
    def _run() -> "None":
        global _airport_lookup_pending
        global _airport_lookup_inflight
        try:
            with _airport_lookup_lock:
                pending = _airport_lookup_pending
                _airport_lookup_pending = None
            if pending is not None:
                lat, lon = pending
                icao = _lookup_nearest_airport_icao(lat, lon)
                if icao:
                    now = time.monotonic()
                    _AIRPORT_GEO_CACHE.update({"lat": lat, "lon": lon, "icao": icao, "at": now})
                    cb = _airport_lookup_callback
                    if cb is not None:
                        cb(icao)
            with _airport_lookup_lock:
                more = _airport_lookup_pending is not None
                _airport_lookup_inflight = False
            if more:
                with _airport_lookup_lock:
                    nxt = _airport_lookup_pending
                if nxt is not None:
                    _schedule_airport_lookup(nxt[0], nxt[1])
        except Exception:
            pass
    
    with _airport_lookup_lock:
        _airport_lookup_pending = (lat_deg, lon_deg)
    if _airport_lookup_inflight:
        return None
    _airport_lookup_inflight = True
    threading.Thread(target=_run, name="SWR-AirportLookup", daemon=True).start()

def _airport_icao_for_sim(simvars: "BackendSimVarClient") -> "str":
    lvar_icao = _airport_icao_from_lvar_cache()
    if lvar_icao:
        return lvar_icao
    cache = _AIRPORT_GEO_CACHE; cached_icao = str(cache.get("icao") or "")
    if cached_icao:
        return cached_icao
    lat, lon = _read_position_deg(simvars)
    if abs(lat) >= 0.01 or abs(lon) >= 0.01:
        _schedule_airport_lookup(lat, lon)
    return ""

def _prewarm_airports_db() -> "None":
    def _run() -> "None":
        try:
            _get_airports_db()
        except Exception:
            pass
    
    threading.Thread(target=_run, name="SWR-AirportsPrewarm", daemon=True).start()

def _load_runway_db() -> "dict[str, set[str]]":
    cached = _RUNWAY_DB_CACHE.get("by_airport")
    if _RUNWAY_DB_CACHE.get("loaded") and isinstance(cached, dict):
        return cached
    data = {}; cache_dir = Path.home() / "AppData" / "Roaming" / "FenixHardwareControl" / "cache"; cache_file = cache_dir / "ourairports_runways.csv"
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    
    use_file = cache_file.is_file()
    if use_file:
        try:
            age_s = time.time() - (cache_file.stat().st_mtime)
            if age_s > 604_800:
                use_file = False
        except Exception:
            use_file = False
    
    if not use_file:
        try:
            with urllib.request.urlopen("https://ourairports.com/data/runways.csv", timeout=4.0) as resp:
                payload = resp.read()
            cache_file.write_bytes(payload)
            use_file = True
        except (urllib.error.URLError, TimeoutError, OSError):
            use_file = cache_file.is_file()
    
    if use_file:
        try:
            with cache_file.open("r", encoding="utf-8", errors="ignore", newline="") as fh:
                reader = csv.DictReader(fh)
                for row in reader:
                    icao = str(row.get("airport_ident") or "").strip().upper()
                    if len(icao) != 4:
                        continue
                    bucket = data.setdefault(icao, set())
                    for key in ("le_ident", "he_ident"):
                        ident = normalize_runway(str(row.get(key) or ""))
                        if not ident:
                            continue
                        bucket.add(ident)
        except Exception:
            data = {}
    
    _RUNWAY_DB_CACHE["loaded"] = True
    _RUNWAY_DB_CACHE["by_airport"] = data
    return data

def _gate_from_gsx_cache() -> "str":
    gate_name_keys = ("L:FSDT_GSX_SetGate_Name", "L:FSDT_GSX_PARKING_NAME", "L:FSDT_GSX_PARKINGNAME", "L:FSDT_GSX_GATE_NAME"); gate_num_keys = ("L:FSDT_GSX_SetGate_Number", "L:FSDT_GSX_PARKING_NUMBER", "L:FSDT_GSX_GATE_NUMBER"); gate_suffix_keys = ("L:FSDT_GSX_SetGate_Suffix", "L:FSDT_GSX_PARKING_SUFFIX"); name_raw = None
    for key in gate_name_keys:
        name_raw = _lvar_cached_raw(key, max_age=20.0)
        if name_raw is None:
            pass
    number = None
    for key in gate_num_keys:
        number = _lvar_cached(key, max_age=20.0)
        if number is None:
            pass
    suffix = None
    for key in gate_suffix_keys:
        suffix = _lvar_cached(key, max_age=20.0)
        if suffix is None:
            pass
    def _name_to_gate_label(name_text: "str") -> "str":
        text = (name_text or "").strip().upper()
        if not text:
            return ""
        elif text.startswith("GATE "):
            return text.title()
        elif text.startswith("STAND "):
            return text.title()
        
        return f"Gate {text}"
    
    def _number_to_gate_label(number_val: "float | None", suffix_val: "float | None") -> "str":
        if number_val is None or number_val <= 0:
            return ""
        gate = str(int(round(number_val)))
        if suffix_val is None and suffix_val > 0:
            if suffix_val < 128:
                suf = chr(int(round(suffix_val)))
                if suf.isalnum():
                    gate += suf
                else:
                    suf = _decode_packed_ascii(suffix_val, max_len=4)
                    if suf:
                        gate += suf
        return f"Gate {gate}"
    
    numeric_label = _number_to_gate_label(number, suffix); name = _decode_lvar_text(name_raw, max_len=24)
    if name:
        label = _name_to_gate_label(name)
        if label:
            if numeric_label:
                num_part = numeric_label.replace("Gate ", "").strip()
                if num_part and num_part.upper() not in label.upper():
                    return f"{label} {num_part}".strip()
            return label
    elif numeric_label:
        return numeric_label
    try:
        from app.services.sim_backend.wasm_push import lvar_cache_snapshot
        snapshot = lvar_cache_snapshot(max_age=20.0)
        while 1:
            for k, v in snapshot.items():
                pass
            gsx_items = [(str(k).upper(), v)]
            k = k
            v = v
            if not gsx_items:
                return ""
            best_name = ""
            best_num = None
            best_suffix = None
            best_token = ""
            for key, value in gsx_items:
                if any((token in key for token in ("GATE_NAME", "PARKING_NAME", "PARKINGNAME", "SETGATE_NAME", "SETPARKING_NAME", "PARKING_SPOT"))):
                    text = _decode_lvar_text(value, max_len=24)
                    if text and len(text) > len(best_name):
                        best_name = text
                    token_from_text = _extract_gate_token(text)
                    if token_from_text and len(token_from_text) >= len(best_token):
                        best_token = token_from_text
                parsed = _as_float(value)
                if any((token in key for token in ("GATE_NUMBER", "PARKING_NUMBER", "SETGATE_NUMBER", "SETPARKING_NUMBER"))):
                    if parsed is None and parsed > 0:
                        best_num = parsed
                    elif isinstance(value, str):
                        token_from_text = _extract_gate_token(value)
                        if token_from_text and len(token_from_text) >= len(best_token):
                            best_token = token_from_text
                if not any((token in key for token in ("GATE_SUFFIX", "PARKING_SUFFIX", "SETGATE_SUFFIX", "SETPARKING_SUFFIX"))):
                    continue
                elif parsed is None:
                    continue
                elif not parsed > 0:
                    continue
                best_suffix = parsed
            if best_name:
                label = _name_to_gate_label(best_name)
                if label:
                    numeric_label = _number_to_gate_label(best_num, best_suffix)
                    if numeric_label:
                        num_part = numeric_label.replace("Gate ", "").strip()
                        if num_part and num_part.upper() not in label.upper():
                            return f"{label} {num_part}".strip()
                    return label
            numeric_label = _number_to_gate_label(best_num, best_suffix)
            if numeric_label:
                return numeric_label
            elif best_token:
                return f"Gate {best_token}"
            profile_gate = _gate_from_gsx_profile_hint()
            if profile_gate:
                return profile_gate
    except:
        pass
    v = None; k = None

def _get_airports_db():
    global _AIRPORTS_DB
    if _AIRPORTS_DB is None:
        from airports import Airports
        _AIRPORTS_DB = Airports()
    return _AIRPORTS_DB

def _resolve_airport_icao(lat_deg: "float", lon_deg: "float") -> "str":
    lvar_icao = _airport_icao_from_lvar_cache()
    if lvar_icao:
        return lvar_icao
    
    return _lookup_nearest_airport_icao(lat_deg, lon_deg)

def _normalize_segment(segment: "str") -> "str":
    return _SEGMENT_ALIASES.get(segment, segment)

def _phase_display_label(segment: "str", *, gate_hint: "str", alt_ft: "float") -> "str":
    segment = _normalize_segment(segment)
    if segment == "gate":
        if gate_hint:
            return gate_hint
        return FLIGHT_SEGMENT_LABELS.get("gate", "Gate")
    elif segment == "climb" and alt_ft > 0.0 and alt_ft < 10000.0:
        return FLIGHT_SEGMENT_LABELS.get("takeoff", "Takeoff")
    
    return FLIGHT_SEGMENT_LABELS.get(segment, segment)

def _resolve_stand_label(segment: "str", *, on_ground: "bool", airborne_ever: "bool", gs: "float", gate_hint: "str") -> "str":
    segment = _normalize_segment(segment)
    if segment in ("taxi", "takeoff", "pushback"):
        return ""
    elif gate_hint and on_ground and segment == "taxi_in" and gs < 3.0:
        return gate_hint
    elif gate_hint and on_ground and airborne_ever and segment == "gate":
        return gate_hint
    elif segment == "gate":
        return ""
    return ""

def _holding_on_runway() -> "bool":
    if on_ground and engine and gs >= 25.0:
        return False
    elif flight_phase >= 2:
        return True
    elif atc_runway_selected or atc_runway_number > 0:
        return True
    return False

def _classify_flight_segment() -> "str":
    if on_ground and airborne_ever and pushback and parking_brake and gs < 0.5 and flight_phase <= 1:
        return "gate"
    departure_started = engine and not parking_brake
    if on_ground:
        if airborne_ever:
            match engine:
                case 25.0 if flight_phase >= 7:
                    return "landing"
            match engine:
                case 1 if gs >= 0.5:
                    return "taxi_in"
                case _:
                    return "gate"
        elif pushback:
            return "pushback"
        elif _holding_on_runway(on_ground=on_ground, engine=engine, gs=gs, flight_phase=flight_phase, atc_runway_selected=atc_runway_selected, atc_runway_number=atc_runway_number):
            return "takeoff"
        elif engine:
            match engine:
                case 2.5:
                    return "taxi"
        elif departure_started:
            match engine:
                case 30.0:
                    return "takeoff"
        elif not departure_started:
            match engine:
                case 1 if gs >= 0.5:
                    return "taxi"
                case _:
                    return "gate"
    segment_by_phase = {2: "takeoff", 3: "climb", 4: "cruise", 5: "descent", 6: "approach", 7: "landing"}
    return segment_by_phase.get(flight_phase, "cruise")

def _segment_label(segment: "str") -> "str":
    return _phase_display_label(_normalize_segment(segment))

class _FenixAnnouncementEngine:
    """Fenix-Cabin-Ansagen — offizielle Trigger-Kette + Abhängigkeiten."""
    def __init__(self) -> "None":
        self._played = set(); self._prev_on_ground = True; self._airborne_ever = False; self._ground_same_count = 0; self._last_on_ground = None; self._started_at = 0.0; self._airborne_since = None; self._bootstrapped = False; self._after_takeoff_at = None; self._current_segment = "gate"; self._prev_seatbelt = False; self._pending_trigger = None; self._departed_gate_latched = False
        
        self._conditions = {"boarding_welcome": (lambda s: not s.airborne_ever and (s.segment == "pushback" or (s.on_ground and s.segment == "gate" and not s.parking_brake) or (s.segment in ("taxi", "takeoff") and not s.pushback and (s.departure_started or s.gs >= 1.0)))), "arm_doors": (lambda s: s.segment in ("taxi", "takeoff") and s.engine and not s.pushback), "presafety_briefing": (lambda s: s.segment == "taxi" and s.engine and not s.pushback and s.gs >= 8.0), "safety_briefing": (lambda s: s.engine2 and not s.pushback and (s.on_runway_hold or s.segment == "taxi" and s.gs >= 22.0)), "cabin_dim_takeoff": (lambda s: s.segment == "takeoff" and s.gs >= 10.0), "crew_seats_takeoff": (lambda s: s.segment == "takeoff" and s.gs >= 18.0), "secure_takeoff": (lambda s: s.segment == "takeoff" and s.gs >= 28.0), "after_takeoff": (lambda s: s.segment in ("climb", "takeoff") and s.alt >= 3000.0 and s.seatbelt), "fasten_seatbelt": (lambda s: "after_takeoff" in self._played and s.seatbelt_toggled_on), "descent_seatbelts": (lambda s: s.segment in ("descent", "approach") and s.alt >= 4000.0 and s.seatbelt), "crew_seats_landing": (lambda s: s.segment in ("descent", "approach") and s.alt < 8000.0), "secure_landing": (lambda s: s.segment in ("landing", "approach") and s.alt < 4500.0 and s.vs < -200.0), "after_landing": (lambda s: self._airborne_long_enough() and (s.segment in ("gate", "landing", "taxi_in") and s.on_ground and (s.ground_stable or s.gs < 15.0) and s.seatbelt and not s.spoilers_deployed)), "disarm_doors": (lambda s: s.segment in ("gate", "taxi_in") and self._airborne_ever and not s.engine and s.gs < 8.0), "disembark": (lambda s: s.segment == "gate" and self._airborne_ever and not s.engine and not s.seatbelt)}
    
    def reset(self) -> "None":
        self._played.clear(); self._pending_trigger = None; self._prev_on_ground = True; self._airborne_ever = False; self._ground_same_count = 0; self._last_on_ground = None; self._started_at = time.monotonic(); self._airborne_since = None; self._bootstrapped = False; self._after_takeoff_at = None; self._prev_seatbelt = False; self._departed_gate_latched = False
    
    def current_segment(self, simvars: "BackendSimVarClient") -> "str":
        snap = self._read_snapshot(simvars)
        return snap.segment
    
    def observe(self, simvars: "BackendSimVarClient", *, library: "dict[str, Path]", runway: "str") -> "tuple[str, tuple[str, ...]] | None":
        if time.monotonic() - (self._started_at) < WARMUP_SEC:
            return None
        snap = self._read_snapshot(simvars); self._current_segment = snap.segment
        if not snap.on_ground:
            self._airborne_ever = True
            if self._airborne_since is None:
                self._airborne_since = time.monotonic()
        if not self._bootstrapped:
            self._bootstrap_from_snapshot(snap, library)
            self._bootstrapped = True
        self._skip_missing_optional(library)
        
        if not "fasten_seatbelt" in self._played and snap.seatbelt:
            self._played.discard("fasten_seatbelt")
        triggered = None
        
        if self._pending_trigger and self._pending_trigger not in self._played:
            pending_id = self._pending_trigger
            for trigger_id, names in FENIX_ANNOUNCEMENT_SEQUENCE:
                if trigger_id != pending_id:
                    pass
                elif not self._prerequisites_met(trigger_id):
                    self._pending_trigger = None
                    break
                cond = self._conditions.get(trigger_id)
                if cond is not None or cond(snap):
                    self._pending_trigger = None
                    break
                triggered = (trigger_id, names)
        if triggered is None:
            triggered = self._next_new_trigger(snap)
        self._prev_on_ground = snap.on_ground; self._prev_seatbelt = snap.seatbelt
        return triggered
    
    def _next_new_trigger(self, snap: "_SimSnapshot") -> "tuple[str, tuple[str, ...]] | None":
        triggered = None
        for trigger_id, names in FENIX_ANNOUNCEMENT_SEQUENCE:
            if trigger_id in self._played:
                pass
            elif not self._prerequisites_met(trigger_id):
                return triggered
            cond = self._conditions.get(trigger_id)
            if cond is not None or cond(snap):
                return triggered
            self._pending_trigger = trigger_id
            triggered = (trigger_id, names)
        return triggered
    
    def commit(self, trigger_id: "str") -> "None":
        self._played.add(trigger_id)
        if trigger_id == "after_takeoff":
            self._after_takeoff_at = time.monotonic()
        if self._pending_trigger == trigger_id:
            self._pending_trigger = None
            return None
    
    def export_state(self) -> "dict[str, object]":
        return {"played": sorted(self._played), "pending": self._pending_trigger or "", "airborne_ever": bool(self._airborne_ever), "departed_gate_latched": bool(self._departed_gate_latched)}
    
    def import_state(self, state: "dict[str, object]") -> "None":
        for trigger_id, _ in FENIX_ANNOUNCEMENT_SEQUENCE:
            pass
        valid_ids = {trigger_id}; trigger_id = trigger_id; _ = _; played_raw = state.get("played", [])
        if isinstance(played_raw, list):
            played = {str(item) for item in played_raw if not str(item) in valid_ids}
            item = None
            self._played = played
        pending = str(state.get("pending", "") or ""); self._pending_trigger = None
        
        self._airborne_ever = bool(state.get("airborne_ever", self._airborne_ever))
        
        self._departed_gate_latched = bool(state.get("departed_gate_latched", self._departed_gate_latched)); _ = None; trigger_id = None; item = None
    
    def discard_pending(self, trigger_id: "str") -> "None":
        if self._pending_trigger == trigger_id:
            self._pending_trigger = None
            return None
    
    def _airborne_long_enough(self) -> "bool":
        if not self._airborne_ever:
            return False
        elif self._airborne_since is None:
            return False
        return time.monotonic() - (self._airborne_since) >= MIN_AIRBORNE_BEFORE_LANDING_SEC
    
    def _prerequisites_met(self, trigger_id: "str") -> "bool":
        required = FENIX_PREREQUISITES.get(trigger_id, ())
        return all((item in self._played for item in required))
    
    def _skip_missing_optional(self, library: "dict[str, Path]") -> "None":
        while 1:
            skipped = False
            for trigger_id, names in FENIX_ANNOUNCEMENT_SEQUENCE:
                if trigger_id in self._played:
                    pass
                elif not self._prerequisites_met(trigger_id):
                    library
                    return None
                elif not trigger_id in OPTIONAL_TRIGGERS and any((name in library for name in names)):
                    self._played.add(trigger_id)
                    skipped = True
                    break
            return None
            if not skipped:
                return None
    
    def _bootstrap_from_snapshot(self, snap: "_SimSnapshot", library: "dict[str, Path]") -> "None":
        if not snap.segment == "gate" and snap.airborne_ever:
            return None
        elif snap.segment in ("climb", "cruise") and snap.alt >= 3000.0:
            self._mark_through("after_takeoff")
        elif snap.segment in ("descent", "approach"):
            self._mark_through("descent_seatbelts")
        elif snap.segment in ("landing", "taxi_in"):
            self._mark_through("after_landing")
        
        elif snap.segment in ("taxi", "takeoff"):
            if snap.on_runway_hold and snap.gs < 8.0:
                self._mark_through("safety_briefing")
            else:
                self._mark_through("boarding_welcome")
        
        elif snap.segment == "pushback":
            return None
        
        self._skip_missing_optional(library)
    
    def _mark_through(self, trigger_id: "str") -> "None":
        for step_id, _ in FENIX_ANNOUNCEMENT_SEQUENCE:
            self._played.add(step_id)
            if not step_id == trigger_id:
                pass
    
    def _read_snapshot(self, simvars: "BackendSimVarClient") -> "_SimSnapshot":
        on_ground = _sim_bool(simvars, "SIM ON GROUND")
        if self._last_on_ground is not None:
            pass
        match engine_1:
            case 0.0 | 40.0 | 50.0 | 2.0 as gs if alt < 120.0 and surface_type > 0 and alt < 300.0:
                seatbelt_toggled_on = seatbelt; spoiler_l = _sim_float(simvars, "SPOILERS LEFT POSITION", "Percent"); spoiler_r = _sim_float(simvars, "SPOILERS RIGHT POSITION", "Percent")
            case 1.0 as spoilers_deployed:
                departure_started = not parking_brake; segment = _classify_flight_segment(on_ground=on_ground, engine=engine, engine2=engine_2, gs=gs, flight_phase=flight_phase, airborne_ever=self._airborne_ever, pushback=pushback, parking_brake=parking_brake, atc_runway_selected=atc_runway_selected, atc_runway_number=atc_runway_number)
                if not on_ground and self._airborne_ever:
                    if not pushback and segment in ("taxi", "takeoff", "pushback"):
                        pass
                    self._departed_gate_latched = True
                self._departed_gate_latched = False
                return _SimSnapshot(on_ground=on_ground, engine=engine, engine2=engine_2, gs=gs, alt=alt, vs=vs, flight_phase=flight_phase, seatbelt=seatbelt, seatbelt_toggled_on=seatbelt_toggled_on, spoilers_deployed=spoilers_deployed, logo_light=logo_light, prev_on_ground=self._prev_on_ground, airborne_ever=self._airborne_ever, ground_stable=self._ground_same_count >= STABLE_GROUND_POLLS, segment=segment, pushback=pushback, parking_brake=parking_brake, departure_started=departure_started, heading_mag=heading_mag, atc_runway_number=atc_runway_number, atc_runway_designator=atc_runway_designator, atc_runway_selected=atc_runway_selected)

class _SimVarPoller:
    """Pollt SimVars alle 500ms in einem Daemon-Thread via WasmBridgeClient (TCP).
    
        Verhindert, dass der UI-Thread beim SimVar-Lesen blockiert, wenn der
        MobiFlight-Push-Cache leer ist (z.B. bei nicht verbundenem WasmClientInterface).
        """
    VARS: "tuple[tuple[str, str], ...]" = (("SIM ON GROUND", "Bool"), ("GENERAL ENG COMBUSTION:1", "Bool"), ("GENERAL ENG COMBUSTION:2", "Bool"), ("GROUND VELOCITY", "Knots"), ("PLANE ALT ABOVE GROUND", "Feet"), ("VERTICAL SPEED", "Feet per minute"), ("PLANE FLIGHT PHASE", "Enum"), ("CABIN SEATBELTS ALERT SWITCH", "Bool"), ("SPOILERS LEFT POSITION", "Percent"), ("SPOILERS RIGHT POSITION", "Percent"), ("LIGHT LOGO", "Bool"), ("ATC RUNWAY SELECTED", "Bool"), ("NAV LOC RUNWAY NUMBER", "Number"), ("PUSHBACK WAIT", "Bool"), ("PUSHBACK STATE", "Enum"), ("PLANE HEADING DEGREES MAGNETIC", "Degrees"), ("ATC RUNWAY NUMBER", "Number"), ("ATC RUNWAY DESIGNATOR", "Enum"), ("PLANE LATITUDE", "Degrees"), ("PLANE LONGITUDE", "Degrees"), ("EXTERNAL POWER ON:1", "Bool"), ("BRAKE PARKING INDICATOR", "Bool"), ("BRAKE PARKING POSITION", "Position"))
    
    def __init__(self) -> "None":
        self._cache = {}; self._lock = threading.Lock(); self._backend = None; self._thread = None; self._stop = threading.Event(); self._airport_icao = ""; self._airport_detect_at = 0.0
    
    def set_backend(self, backend) -> "None":
        self._backend = backend
    
    def get(self, name: "str", units: "str") -> "float | None":
        with self._lock:
            return self._cache.get(f"{name}|{units}")
    
    @property
    def airport_icao(self) -> "str":
        with self._lock:
            return self._airport_icao
    
    def start(self) -> "None":
        if self._thread and self._thread.is_alive():
            return None
        self._stop.clear(); self._thread = threading.Thread(target=self._run, name="SWRSimVarPoller", daemon=True); self._thread.start()
    
    def stop(self) -> "None":
        self._stop.set()
    
    def _run(self) -> "None":
        while not self._stop.wait(0.5):
            backend = self._backend
            if backend is None:
                continue
            try:
                self._poll_all(backend)
            except Exception:
                pass
    
    def _poll_all(self, backend) -> "None":
        try:
            import time as _time
            for name, units in self.VARS:
                val = _simvar_cache(name, units)
                if val is None:
                    val = backend.get_simvar(name, units, 0)
                if val is None:
                    continue
                with self._lock:
                    self._cache[f"{name}|{units}"] = float(val)
            now = _time.monotonic()
            lat = self._cache.get("PLANE LATITUDE|Degrees", 0.0)
            lon = self._cache.get("PLANE LONGITUDE|Degrees", 0.0)
            if abs(lat) < 0.01 and abs(lon) < 0.01:
                _probe_position_via_mf()
                from app.services.sim_backend.wasm_push import lvar_cache_get
                raw_lat = lvar_cache_get(SWR_PROBE_LAT_LVAR, max_age=5.0)
                raw_lon = lvar_cache_get(SWR_PROBE_LON_LVAR, max_age=5.0)
                if raw_lat is not None and raw_lon is not None:
                    lon = float(raw_lon)
                    lat = float(raw_lat)
            if abs(lat) >= 0.01 or abs(lon) >= 0.01:
                if now - (self._airport_detect_at) >= 5.0 or not self._airport_icao:
                    self._airport_detect_at = now
                    icao = self._detect_airport_bg(lat, lon)
                    with self._lock:
                        self._airport_icao = icao
                    return None
                return None
            elif not self._airport_icao:
                gsx_icao = _airport_icao_from_gsx_profile_hint()
                if gsx_icao:
                    with self._lock:
                        self._airport_icao = gsx_icao
                    return None
                return None
        except Exception:
            pass
    
    def _detect_airport_bg(self, lat: "float", lon: "float") -> "str":
        icao = _resolve_airport_icao(lat, lon)
        if icao:
            return icao
        
        return self._airport_icao

_swr_simvar_poller: "_SimVarPoller | None" = None
_EXT_POWER_LVARS: "tuple[str, ...]" = ("L:B_ELEC_BUS_POWER_AC_1", "L:B_ELEC_BUS_POWER_AC_2", "L:B_ELEC_BUS_POWER_AC_ESS", "L:A32NX_ELEC_AC_1_BUS_IS_POWERED", "L:A32NX_ELEC_AC_ESS_BUS_IS_POWERED")

def _ext_power_active() -> "bool":
    from app.services.sim_backend.wasm_push import lvar_cache_get; saw_any = False
    for lvar in _EXT_POWER_LVARS:
        val = lvar_cache_get(lvar, max_age=30.0)
        if val is None:
            continue
        saw_any = True
        if not float(val) > 0.5:
            pass
    return True
    if saw_any:
        return False
    for key in ("(A:EXTERNAL POWER ON:1, Bool)", "(A:EXTERNAL POWER ON:1, BOOL)"):
        val = lvar_cache_get(key, max_age=30.0)
        if val is None:
            continue
        elif not float(val) > 0.5:
            pass
    return True; return False

def _sim_bool(simvars: "BackendSimVarClient", name: "str") -> "bool":
    if _swr_simvar_poller is not None:
        v = _swr_simvar_poller.get(name, "Bool")
        if v is None:
            v = _swr_simvar_poller.get(name, "Number")
        if v is not None:
            return bool(float(v) >= 0.5)
    value = _simvar_cache(name, "Bool")
    if value is None:
        value = _simvar_cache(name, "Number")
    if value:
        value
        match value:
            case 0.5:
                return bool(float(value) >= 0.5)

def _sim_float(simvars: "BackendSimVarClient", name: "str", units: "str"="Number") -> "float":
    if _swr_simvar_poller is not None:
        v = _swr_simvar_poller.get(name, units)
        if v is not None:
            return float(v)
    value = _simvar_cache(name, units)
    if value is not None:
        return float(value)
    
    return 0.0

def _simvar_cache(name: "str", units: "str") -> "float | None":
    for key in (f"(A:{name}, {units})", f"(A:{name}, {units.upper()})", f"(A:{name}, {units.title()})"):
        cached = lvar_cache_get(key, max_age=30.0)
        if cached is None:
            pass
    
    return cached

def _nearest_airport_icao(lat_deg: "float", lon_deg: "float") -> "str":
    return _resolve_airport_icao(lat_deg, lon_deg)

def _resolve_runway_designator(snap: "_SimSnapshot", *, library: "dict[str, Path]", override: "str") -> "str":
    from app.services.swr_library import normalize_runway; manual = normalize_runway(override)
    if manual and manual.lower() not in ("auto", "automatic"):
        return manual
    elif snap.atc_runway_number > 0:
        suffix_map = {1: "L", 2: "R", 3: "C", 0: ""}
        suffix = suffix_map.get(snap.atc_runway_designator, "")
        rwy = normalize_runway(f"{int(round(snap.atc_runway_number)):02d}{suffix}")
        if rwy:
            return rwy
    elif snap.heading_mag > 0 and snap.segment == "takeoff":
        rwy = _detect_runway_from_heading(snap.heading_mag)
        if rwy:
            return rwy
    return ""

class _SWRAudioWorker(QObject):
    """Besitzt QMediaPlayer + QAudioOutput — bewusst im Haupt-Thread (siehe SwrSoundService)."""; track_ended = Signal(); is_playing_changed = Signal(bool); tts_ready = Signal(str)
    def __init__(self, parent=None) -> "None":
        super().__init__(parent); self._player = None; self._audio = None; self._current_volume = 0.75
    
    @Slot()
    def init(self) -> "None":
        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer; self._player = QMediaPlayer(); self._audio = QAudioOutput(); self._player.setAudioOutput(self._audio); self._player.mediaStatusChanged.connect(self._on_status)
    
    @Slot(str, float)
    def play_file(self, path: "str", volume: "float") -> "None":
        if self._player is not None or self._audio is not None:
            return None
        self._current_volume = volume; self._audio.setVolume(volume); self._player.setSource(QUrl.fromLocalFile(path)); self._player.play(); self.is_playing_changed.emit(True)
    
    @Slot()
    def stop(self) -> "None":
        if self._player is not None:
            self._player.stop()
        self.is_playing_changed.emit(False)
    
    @Slot(float)
    def set_volume(self, volume: "float") -> "None":
        self._current_volume = max(0.0, min(1.0, float(volume)))
        if self._audio is not None:
            self._audio.setVolume(self._current_volume)
            return None
    
    @Slot(object)
    def _on_status(self, status: "object") -> "None":
        from PySide6.QtMultimedia import QMediaPlayer
        if status == QMediaPlayer.MediaStatus.EndOfMedia:
            if self._player is not None:
                self._player.stop()
            self.is_playing_changed.emit(False)
            self.track_ended.emit()
            return None

class _SWRTtsWorker(QObject):
    """Nur PowerShell-SAPI-Subprocess (bis zu 12s) — bewusst in eigenem QThread,
        da hier keine COM-gebundenen Multimedia-Objekte im Spiel sind."""; tts_ready = Signal(str)
    @Slot(str)
    def generate_tts(self, runway: "str") -> "None":
        path = generate_runway_tts(runway)
        if path is not None:
            self.tts_ready.emit(str(path))
            return None

class SwrSoundService(QObject):
    phase_changed = Signal(str); runway_changed = Signal(str); airport_changed = Signal(str); stand_changed = Signal(str); gsx_debug_changed = Signal(str); voice_packs_changed = Signal(list); status_changed = Signal(str); running_changed = Signal(bool); library_changed = Signal(dict); runway_options_changed = Signal(list); _sig_play_file = Signal(str, float); _sig_stop_audio = Signal(); _sig_set_volume = Signal(float); _sig_generate_tts = Signal(str)
    
    _sig_airport_ready = Signal(str)
    def __init__(self, settings: "SettingsManager | None"=None, parent=None) -> "None":
        global _airport_lookup_callback
        super().__init__(parent)
        if not settings:
            settings
        self._settings = SettingsManager(); self._running = False; self._monitoring = False; self._user_stopped = False; self._last_segment = ""; self._last_runway = ""; self._last_airport = ""; self._last_stand = ""; self._last_gsx_debug = ""; self._last_ext_power = False; self._last_parking_brake_state = None; self._await_pushback_brake_set = False; self._departed_gate_once = False; self._resume_state_checked = False
        
        self._last_progress_state_blob = ""; self._simvars_subscribed = False; self._voice_packs = []; self._engine = _FenixAnnouncementEngine(); self._library = {}; self._play_queue = deque()
        
        self._cab_volume = max(0.0, min(1.0, float(self._settings.swr_manual_volume))); self._cabin_use_gsx = bool(self._settings.swr_cabin_use_gsx); self._is_playing = False; self._boarding_music_active = False; self._resume_after_stop = False; self._prev_segment = ""
        
        self._tts_cache = {}
        
        self._runway_options = []
        
        self._audio_worker = _SWRAudioWorker(self); self._audio_worker.track_ended.connect(self._on_track_ended); self._audio_worker.is_playing_changed.connect(self._on_is_playing_changed)
        
        self._sig_play_file.connect(self._audio_worker.play_file); self._sig_stop_audio.connect(self._audio_worker.stop)
        
        self._sig_set_volume.connect(self._audio_worker.set_volume); self._sig_airport_ready.connect(self._on_airport_lookup_ready); self._audio_worker.init(); self._tts_worker = _SWRTtsWorker()
        
        self._tts_thread = QThread(self)
        
        self._tts_worker.moveToThread(self._tts_thread)
        
        self._tts_thread.finished.connect(self._tts_worker.deleteLater)
        
        self._tts_worker.tts_ready.connect(self._on_tts_ready)
        
        self._sig_generate_tts.connect(self._tts_worker.generate_tts); self._tts_thread.start(); _airport_lookup_callback = self._sig_airport_ready.emit; self._timer = QTimer(self); self._timer.setInterval(800)
        
        self._timer.timeout.connect(self._poll); self._on_lvar = self._handle_lvar_push; self._listeners_registered = False
    
    @property
    def current_phase_label(self) -> "str":
        return self._last_segment
    
    @property
    def current_runway(self) -> "str":
        return self._last_runway
    
    @property
    def current_airport(self) -> "str":
        return self._last_airport
    
    @property
    def current_stand(self) -> "str":
        return self._last_stand
    
    @property
    def current_gsx_debug(self) -> "str":
        return self._last_gsx_debug
    
    @property
    def voice_packs(self) -> "list[tuple[str, str]]":
        return list(self._voice_packs)
    
    def set_voice_pack(self, pack_id: "str") -> "None":
        self._settings.set_swr_voice_pack(pack_id); self.reload_library()
    
    def set_runway_override(self, runway: "str") -> "None":
        self._settings.set_swr_runway_override(runway); self._last_runway = ""
    
    def begin_monitor(self) -> "None":
        self._monitoring = True; _prewarm_airports_db(); _probe_position_via_mf(); self._ensure_runtime(); self._poll()
    
    def end_monitor(self) -> "None":
        self._monitoring = False
        if not self._running:
            self._shutdown_runtime()
            return None
    
    def _ensure_runtime(self) -> "None":
        global _swr_simvar_poller
        self._register_listeners()
        if _swr_simvar_poller is None:
            _swr_simvar_poller = _SimVarPoller()
        backend = self._resolve_backend()
        if backend is not None and _swr_simvar_poller is None:
            _swr_simvar_poller.set_backend(backend)
            if not _swr_simvar_poller._thread and _swr_simvar_poller._thread.is_alive():
                _swr_simvar_poller.start()
        if not self._timer.isActive():
            self._timer.start()
            return None
    
    def _shutdown_runtime(self) -> "None":
        self._timer.stop(); self._unregister_listeners()
        if _swr_simvar_poller is not None:
            _swr_simvar_poller.stop()
        self._simvars_subscribed = False; self._update_phase_display(None)
    
    def _runway_override_text(self) -> "str":
        value = self._settings.swr_runway_override
        if not callable(value) and isinstance(value, str):
            try:
                value = value()
                return str(value or "auto").strip() or "auto"
                return "auto"
            except:
                pass
    
    def _register_listeners(self) -> "None":
        if self._listeners_registered:
            return None
        add_lvar_listener(self._on_lvar); add_listener(self._on_wasm_live); self._listeners_registered = True
    
    def _unregister_listeners(self) -> "None":
        if not self._listeners_registered:
            return None
        remove_lvar_listener(self._on_lvar); remove_listener(self._on_wasm_live); self._listeners_registered = False
    
    def _on_wasm_live(self, live: "bool") -> "None":
        self._simvars_subscribed = False
        if live:
            _probe_position_via_mf()
        if not live:
            if self._last_segment:
                self._last_segment = ""
                self.phase_changed.emit("")
                return None
            return None
    
    @Slot(str)
    def _on_airport_lookup_ready(self, icao: "str") -> "None":
        if icao:
            if icao != self._last_airport:
                self._last_airport = icao
                self.airport_changed.emit(icao)
                airport_txt = f"{icao} | "
                stand_txt = ""
                rwy_txt = ""
                if not self._last_segment:
                    self._last_segment
                new_status = f"{airport_txt}{"Warte…"}{stand_txt}{rwy_txt}"
                if new_status != getattr(self, "_last_phase_status", ""):
                    self._last_phase_status = new_status
                    self.status_changed.emit(new_status)
                    return None
                return None
            return None
    
    @property
    def is_running(self) -> "bool":
        return self._running
    
    @property
    def folder(self) -> "Path":
        pack_id = self._settings.swr_voice_pack or "swr"
        return resolve_pack_path(pack_id)
    
    @property
    def library(self) -> "dict[str, list[str]]":
        grouped = {}
        for trigger_id, names in FENIX_ANNOUNCEMENT_SEQUENCE:
            paths = resolve_announcement_files(self._library, names, runway=self._last_runway)
            if not paths:
                continue
            path = None
            grouped[trigger_id] = [path.name for path in paths]
        
        return grouped
        
        path = None
    
    @property
    def file_library(self) -> "dict[str, Path]":
        return dict(self._library)
    
    @property
    def runway_options(self) -> "list[str]":
        return list(self._runway_options)
    
    def _emit_runway_options(self, runways: "list[str]") -> "None":
        if runways == self._runway_options:
            return None
        self._runway_options = list(runways); self.runway_options_changed.emit(list(runways))
    
    def _collect_runways_for_airport(self, airport: "str") -> "list[str]":
        airport_icao = (airport or "").strip().upper()
        if not airport_icao:
            return []
        found = set()
        try:
            db = _load_runway_db()
            for ident in db.get(airport_icao, set()):
                ident_norm = normalize_runway(ident)
                if not ident_norm:
                    continue
                found.add(ident_norm)
            root = Path.home() / "AppData" / "Roaming" / "Virtuali" / "GSX" / "MSFS"
            ini = root / f"{airport_icao.lower()}-fsdt.ini"
            if ini.is_file():
                parser = configparser.ConfigParser(interpolation=None)
                parser.optionxform = str
                parser.read(ini, encoding="utf-8")
                runway_re = re.compile("\\b(?:RWY|RUNWAY)\\s*([0-9]{2}[LRC]?)\\b", re.IGNORECASE)
                for section in parser.sections():
                    sec = str(section)
                    for match in runway_re.finditer(sec):
                        ident_norm = normalize_runway(match.group(1))
                        if not ident_norm:
                            continue
                        found.add(ident_norm)
                    for _, raw_val in parser.items(section):
                        text = str(raw_val)
                        for match in runway_re.finditer(text):
                            ident_norm = normalize_runway(match.group(1))
                            if not ident_norm:
                                continue
                            found.add(ident_norm)
        except Exception:
            pass
        return sorted([r for r in found if r], key=lambda value: (99, value[2:]) if len(value) > 2 else (0, ""))
    
    @staticmethod
    def _reciprocal_runway(runway: "str") -> "str":
        text = normalize_runway(runway)
        if len(text) < 2 or not text[:2].isdigit():
            return ""
        num = int(text[:2]); recip = (num + 18 - 1) % 36 + 1; side = ""
        if side == "L":
            side = "R"
        elif side == "R":
            side = "L"
        return normalize_runway(f"{recip:02d}{side}")
    
    def _refresh_runway_options(self, snap: "_SimSnapshot | None"=None) -> "None":
        airport_runways = self._collect_runways_for_airport(self._last_airport)
        if airport_runways:
            runways = set(airport_runways)
        else:
            runways = set(scan_runway_variants(self._library))
        if self._last_runway:
            runways.add(normalize_runway(self._last_runway))
        if snap is not None:
            tts_rwy = normalize_runway(self._get_runway_for_tts(snap))
            if tts_rwy:
                runways.add(tts_rwy)
        
        ordered = sorted([r for r in runways if r], key=lambda value: (99, value[2:]) if len(value) > 2 else (0, ""))
        
        self._emit_runway_options(ordered)
    
    def _handle_lvar_push(self, name: "str", value: "float") -> "None":
        upper = (name or "").upper()
        if "A_ASP_CAB_VOLUME" in upper or "A_ASP2_CAB_VOLUME" in upper:
            self._apply_cab_volume(float(value))
            return None
    
    def _apply_cab_volume(self, value: "float") -> "None":
        self._cab_volume = max(0.0, min(1.0, float(value))); self._sig_set_volume.emit(self._cab_volume)
    
    def adjust_volume_step(self, delta: "float") -> "tuple[bool, float]":
        new = max(0.0, min(1.0, (self._cab_volume) + float(delta))); self._apply_cab_volume(new)
        try:
            self._settings.set_swr_manual_volume(new)
            return (True, new)
        except:
            pass
    
    def set_cab_volume_level(self, level: "float") -> "tuple[bool, float]":
        new = max(0.0, min(1.0, float(level))); self._apply_cab_volume(new)
        try:
            self._settings.set_swr_manual_volume(new)
            return (True, new)
        except:
            pass
    
    def cab_volume(self) -> "float":
        return float(self._cab_volume)
    
    @property
    def cabin_use_gsx(self) -> "bool":
        return bool(self._cabin_use_gsx)
    
    def set_cabin_use_gsx(self, enabled: "bool") -> "None":
        self._cabin_use_gsx = bool(enabled)
        try:
            self._settings.set_swr_cabin_use_gsx(self._cabin_use_gsx)
        except Exception:
            pass
    
    def emit_cabin_ops_event(self, text: "str") -> "None":
        msg = str(text or "").strip()
        if not msg:
            return None
        mode = "manuell"
        if self._cabin_use_gsx:
            gsx_state = _lvar_cached("L:FSDT_GSX_PARKINGSTATE", max_age=4.0)
            if gsx_state is None:
                self.status_changed.emit(f"Cabin Ops ({mode}): {msg} — warte auf GSX-Daten")
                return None
        self.status_changed.emit(f"Cabin Ops ({mode}): {msg}")
    
    def _on_is_playing_changed(self, playing: "bool") -> "None":
        self._is_playing = playing
        if self._running and playing:
            return None
        elif self._resume_after_stop:
            self._resume_after_stop = False
            if self._play_next():
                return None
        elif self._play_next():
            return None
        elif not self._boarding_music_active:
            self._evaluate_and_play_announcements()
            return None
    
    def _on_tts_ready(self, path_str: "str") -> "None":
        path = Path(path_str)
        if path.exists():
            stem = path.stem
            runway = stem
            for prefix in ("swr_runway_v3_", "swr_runway_v2_", "swr_runway_"):
                if not runway.startswith(prefix):
                    pass
                runway = runway[len(prefix):]
            runway = runway.replace("_", "")
            self._tts_cache[runway.upper()] = path
            _log.debug("TTS bereit: %s", path)
            if self._running:
                self._evaluate_and_play_announcements()
                return None
            return None
    
    def _on_track_ended(self) -> "None":
        if self._boarding_music_active and self._running:
            self._play_airport_sound()
            return None
        elif self._play_next():
            return None
        elif self._running:
            self._evaluate_and_play_announcements()
            return None
    
    def _read_cab_volume(self, lvars: "BackendLvarClient | None") -> "None":
        cached = lvar_cache_get(CAB_VOLUME_LVAR, max_age=2.0)
        if cached is not None:
            self._apply_cab_volume(float(cached))
            return None
        elif lvars is not None:
            live = lvars.get_fast(CAB_VOLUME_LVAR, max_age=0.0)
            if live is not None:
                self._apply_cab_volume(float(live))
                return None
            return None
    
    def reload_library(self) -> "None":
        self._library.clear(); pack_id = self._settings.swr_voice_pack or "swr"; self._voice_packs = list_sound_pack_choices(); self.voice_packs_changed.emit(self._voice_packs)
        
        valid_ids = {entry[0] for entry in self._voice_packs}; entry = self
        if pack_id not in valid_ids:
            pack_id = "swr"
            self._settings.set_swr_voice_pack(pack_id)
        sync_desktop_pack_if_empty(pack_id); pack_root = resolve_pack_path(pack_id); pack = resolve_sound_pack(pack_id)
        
        pack_label = pack_id
        try:
            pack_root.mkdir(parents=True, exist_ok=True)
            while 1:
                self._library = {}
                self.library_changed.emit(self.library)
                self._refresh_runway_options()
                runways = scan_runway_variants(self._library)
                found = sum((1 for _, names in FENIX_ANNOUNCEMENT_SEQUENCE))
                runway_hint = ""
                has_sound = bool(self._resolve_airport_sound())
                music_hint = ""
                file_count = len(self._library)
                if file_count:
                    self.status_changed.emit(f"{pack_label} — {file_count} Dateien, {found}/{len(FENIX_ANNOUNCEMENT_SEQUENCE)} Trigger{runway_hint}{music_hint}")
                    return None
                self.status_changed.emit(f"{pack_label} — keine Audiodateien gefunden")
                return None
                entry = None
        except:
            pass
    
    def _embedded_library(self) -> "dict[str, Path]":
        pack_id = self._settings.swr_voice_pack or "swr"; root = resolve_pack_path(pack_id)
        if not root.is_dir():
            return {}
        
        return build_library(root)
    
    def _resolve_files(self, names: "tuple[str, ...]") -> "list[Path]":
        files = resolve_announcement_files(self._library, names, runway=self._last_runway)
        if not files:
            embedded_lib = self._embedded_library()
            files = resolve_announcement_files(embedded_lib, names, runway=self._last_runway)
        return files
    
    def _resolve_airport_sound(self) -> "Path | None":
        files = resolve_announcement_files(self._library, AIRPORT_SOUND_NAMES)
        if not files:
            embedded_lib = self._embedded_library()
            files = resolve_announcement_files(embedded_lib, AIRPORT_SOUND_NAMES)
        if files:
            return files[0]
    
    def _play_airport_sound(self) -> "None":
        sound = self._resolve_airport_sound()
        if sound is None:
            self._boarding_music_active = False
            return None
        playable = resolve_playable_path(sound)
        if playable is None:
            self._boarding_music_active = False
            return None
        self._sig_play_file.emit(str(playable.resolve()), self._cab_volume)
    
    def _stop_boarding_music_for_departure(self, reason: "str") -> "None":
        if not self._boarding_music_active:
            return None
        self._boarding_music_active = False; self.status_changed.emit(f"Airport-Sound gestoppt — {reason}")
        if self._is_playing:
            self._resume_after_stop = True
            self._sig_stop_audio.emit()
            return None
        self._evaluate_and_play_announcements()
    
    def _evaluate_and_play_announcements(self, simvars: "BackendSimVarClient | None"=None, snap: "_SimSnapshot | None"=None) -> "None":
        if not self._running:
            return None
        elif not self._is_playing and self._boarding_music_active and self._resume_after_stop:
            return None
        backend = self._resolve_backend()
        if backend is None:
            return None
        elif simvars is None:
            simvars = BackendSimVarClient(backend)
        if snap is None:
            snap = self._engine._read_snapshot(simvars)
        while 1:
            triggered = self._engine.observe(simvars, library=self._library, runway=self._last_runway)
            if triggered is None:
                return None
            queued = self._apply_trigger(triggered, snap, simvars)
            if queued:
                if not self._is_playing and self._resume_after_stop:
                    self._play_next()
                return None
            elif not self._is_playing and self._boarding_music_active:
                return None
    
    def _apply_trigger(self, triggered: "tuple[str, tuple[str, ...]]", snap: "_SimSnapshot", simvars: "BackendSimVarClient") -> "bool":
        trigger_id, names = triggered; files = self._resolve_files(names)
        if not files:
            self._engine.commit(trigger_id)
            self.status_changed.emit(f"Trigger «{trigger_id}» — Datei fehlt in swr/")
            return False
        elif self._boarding_music_active:
            self._boarding_music_active = False
            if self._is_playing:
                self._resume_after_stop = True
                self._sig_stop_audio.emit()
        repeat_count = 1
        for path in files:
            playable = resolve_playable_path(path)
            if playable is None:
                continue
            for _ in range(repeat_count):
                self._play_queue.append(playable)
        
        self._engine.commit(trigger_id); trigger_label = trigger_id
        
        self.status_changed.emit(f"Trigger «{trigger_label}» → {", ".join((p.name for p in files))}" + "")
        return bool(self._play_queue)
    
    def _get_runway_for_tts(self, snap: "_SimSnapshot") -> "str":
        manual = normalize_runway(self._runway_override_text())
        if manual and manual.lower() not in ("auto", "automatic"):
            return manual
        elif snap.atc_runway_number > 0:
            suffix_map = {1: "L", 2: "R", 3: "C", 0: ""}
            suffix = suffix_map.get(snap.atc_runway_designator, "")
            return f"{int(round(snap.atc_runway_number)):02d}{suffix}"
        elif snap.heading_mag > 0:
            return _detect_runway_from_heading(snap.heading_mag)
        return ""
    
    def start(self) -> "None":
        self._user_stopped = False; self._monitoring = True; self.reload_library(); self._running = True; self._engine.reset(); self._play_queue.clear(); self._sig_stop_audio.emit(); self._boarding_music_active = False; self._resume_after_stop = False; self._prev_segment = ""; self._last_parking_brake_state = None; self._await_pushback_brake_set = False; self._departed_gate_once = False; self._resume_state_checked = False
        
        self._tts_cache.clear()
        
        self._emit_runway_options([]); self._ensure_runtime(); self.running_changed.emit(True); self.status_changed.emit("SWR aktiv — SimVar-Poller gestartet"); self._poll()
    
    def stop(self) -> "None":
        self._user_stopped = True; self._running = False; self._persist_progress_state(); self.running_changed.emit(False); self._sig_stop_audio.emit(); self._play_queue.clear(); self._emit_runway_options([]); self._boarding_music_active = False; self._resume_after_stop = False
        if self._monitoring:
            self.status_changed.emit("Ansagen gestoppt — Live-Anzeige aktiv")
            return None
        
        self._shutdown_runtime()
        
        self.status_changed.emit("SWR gestoppt")
    
    def shutdown(self) -> "None":
        try:
            self.stop()
        except Exception:
            pass
        try:
            self.end_monitor()
        except Exception:
            pass
        try:
            self._sig_stop_audio.emit()
        except Exception:
            pass
        try:
            if self._tts_thread.isRunning():
                self._tts_thread.quit()
                self._tts_thread.wait(1500)
            if self._tts_thread.isRunning():
                self._tts_thread.terminate()
                self._tts_thread.wait(500)
        except Exception:
            pass
    
    def _resolve_backend(self):
        try_upgrade_shared_backend_to_wasm(self._settings)
        return peek_shared_sim_backend() or try_acquire_shared_sim_backend(self._settings)
    
    def _resume_should_restore(self, snap: "_SimSnapshot") -> "bool":
        if snap.segment == "gate" and snap.parking_brake and snap.gs < 0.8 and not snap.pushback and not snap.airborne_ever:
            return False
        if snap.airborne_ever or snap.pushback:
            return True
        if snap.segment in ("taxi", "climb", "cruise", "descent", "landing", "takeoff", "taxi_in", "approach", "pushback"):
            return True
        if snap.engine or snap.engine2:
            return True
        if snap.gs >= 0.5:
            return True
        return False
    
    def _restore_progress_state_if_needed(self, snap: "_SimSnapshot") -> "None":
        if self._resume_state_checked:
            return None
        self._resume_state_checked = True
        if not self._resume_should_restore(snap):
            self._clear_progress_state()
            return None
        payload = self._settings.swr_progress_state()
        if not payload:
            return None
        engine_state = payload.get("engine")
        if isinstance(engine_state, dict):
            self._engine.import_state(engine_state)
        
        self._departed_gate_once = bool(payload.get("departed_gate_once", self._departed_gate_once))
        
        self._await_pushback_brake_set = bool(payload.get("await_pushback_brake_set", self._await_pushback_brake_set)); self.status_changed.emit("Ansagen: letzter Stand nach Neustart wiederhergestellt.")
    
    def _clear_progress_state(self) -> "None":
        self._settings.set_swr_progress_state({}); self._last_progress_state_blob = ""
    
    def _persist_progress_state(self) -> "None":
        payload = {"engine": self._engine.export_state(), "departed_gate_once": bool(self._departed_gate_once), "await_pushback_brake_set": bool(self._await_pushback_brake_set)}; blob = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        if blob == self._last_progress_state_blob:
            return None
        self._last_progress_state_blob = blob; self._settings.set_swr_progress_state(payload)
    
    def _ensure_simvar_subscriptions(self) -> "None":
        if self._simvars_subscribed:
            return None
        from app.services.wasm_interface_service import WasmInterfaceService; iface = WasmInterfaceService.instance()
        if not iface.is_connected:
            self._simvars_subscribed = False
            return None
        live = set(SWR_SIMVAR_SUBSCRIPTIONS) | set(SWR_LVAR_SUBSCRIPTIONS); names = list(SWR_SIMVAR_SUBSCRIPTIONS) + list(SWR_LVAR_SUBSCRIPTIONS); ok = iface.subscribe_lvars(names, live_names=live)
        if ok:
            self._simvars_subscribed = True
            self.status_changed.emit(f"SWR: {len(SWR_SIMVAR_SUBSCRIPTIONS)} SimVars + {len(SWR_LVAR_SUBSCRIPTIONS)} LVars abonniert")
            return None
    
    def _update_phase_display(self, backend) -> "None":
        try:
            self._update_phase_display_impl(backend)
        except:
            pass
    
    def _update_phase_display_impl(self, backend) -> "None":
        if backend is None:
            if self._last_segment:
                self._last_segment = ""
                self.phase_changed.emit("")
            if self._last_runway:
                self._last_runway = ""
                self.runway_changed.emit("")
            if self._last_airport:
                self._last_airport = ""
                self.airport_changed.emit("")
            if self._last_stand:
                self._last_stand = ""
                self.stand_changed.emit("")
            if self._last_gsx_debug:
                self._last_gsx_debug = ""
                self.gsx_debug_changed.emit("")
            self._emit_runway_options([])
            return None
        simvars = BackendSimVarClient(backend); snap = self._engine._read_snapshot(simvars); segment = snap.segment
        
        runway_context = bool(snap.on_runway_hold or snap.atc_runway_selected or snap.atc_runway_number > 0 or snap.flight_phase >= 2)
        suppress_gate_context = bool(runway_context or self._departed_gate_once or segment in ("taxi", "takeoff", "pushback") or snap.gs >= 1.2 or bool(self._last_runway))
        if segment == "gate" and snap.on_ground and not snap.airborne_ever and suppress_gate_context:
            segment = "takeoff" if snap.on_runway_hold else "taxi"
        parked_gate_context = bool(snap.on_ground and not snap.airborne_ever and not runway_context and not self._departed_gate_once and snap.gs < 1.5 and segment in ("gate", "pushback"))
        if parked_gate_context:
            self._departed_gate_once = False
            self._await_pushback_brake_set = False
        if segment == "gate" and (not parked_gate_context or suppress_gate_context):
            segment = "taxi"
        gate_hint = _gate_from_gsx_cache()
        if suppress_gate_context or not parked_gate_context:
            gate_hint = ""
        label = _phase_display_label(segment, gate_hint=gate_hint, alt_ft=snap.alt)
        if gate_hint and not suppress_gate_context and snap.on_ground and not snap.airborne_ever and snap.gs < 2.0 and segment in ("gate", "pushback"):
            label = gate_hint
        if label != self._last_segment:
            self._last_segment = label
            self.phase_changed.emit(label)
        
        stand = _resolve_stand_label(segment, on_ground=snap.on_ground, airborne_ever=snap.airborne_ever, gs=snap.gs, gate_hint=gate_hint)
        if not stand and self._last_stand and snap.on_ground and snap.gs < 0.8 and self._last_stand.upper().startswith(("GATE ", "STAND ")) and segment in ("gate", "taxi_in") and not runway_context:
            stand = self._last_stand
        if stand != self._last_stand:
            self._last_stand = stand
            self.stand_changed.emit(stand)
        
        runway = detect_runway_designator(simvars, segment=segment, library=self._library, override=self._runway_override_text())
        if runway != self._last_runway:
            self._last_runway = runway
            self.runway_changed.emit(runway)
        self._refresh_runway_options(snap)
        
        airport = _airport_icao_for_sim(simvars)
        if not airport and _swr_simvar_poller is not None:
            airport = _swr_simvar_poller.airport_icao
        if not airport and gate_hint:
            airport = _airport_icao_from_gsx_profile_hint()
        if airport != self._last_airport:
            self._last_airport = airport
            self.airport_changed.emit(airport)
        
        airport_txt = f"{airport} | " if airport else ""
        stand_txt = f" | {stand}" if stand and stand != label else ""
        rwy_txt = f" | RWY {runway}" if runway else ""
        new_status = f"{airport_txt}{label or 'Warte…'}{stand_txt}{rwy_txt}"
        if new_status != getattr(self, "_last_phase_status", ""):
            self._last_phase_status = new_status
            self.status_changed.emit(new_status)
        gsx_debug = self._build_gsx_debug_line()
        if gsx_debug != self._last_gsx_debug:
            self._last_gsx_debug = gsx_debug
            self.gsx_debug_changed.emit(gsx_debug)
    
    def _build_gsx_debug_line(self) -> "str":
        name_keys = ("L:FSDT_GSX_SetGate_Name", "L:FSDT_GSX_PARKING_NAME", "L:FSDT_GSX_PARKINGNAME", "L:FSDT_GSX_GATE_NAME", "L:FSDT_GSX_SetParking_Name"); num_keys = ("L:FSDT_GSX_SetGate_Number", "L:FSDT_GSX_PARKING_NUMBER", "L:FSDT_GSX_GATE_NUMBER", "L:FSDT_GSX_SetParking_Number"); suffix_keys = ("L:FSDT_GSX_SetGate_Suffix", "L:FSDT_GSX_PARKING_SUFFIX", "L:FSDT_GSX_GATE_SUFFIX", "L:FSDT_GSX_SetParking_Suffix"); airport_keys = ("L:FSDT_GSX_AIRPORT", "L:FSDT_GSX_CURRENTAIRPORT")
        def _first_raw(keys: "tuple[str, ...]"):
            for key in keys:
                raw = _lvar_cached_raw(key, max_age=20.0)
                if raw is None:
                    pass
            
            return (key, raw)
            
            return ("", None)
        
        def _first_num(keys: "tuple[str, ...]") -> "tuple[str, float | None]":
            for key in keys:
                val = _lvar_cached(key, max_age=20.0)
                if val is None:
                    pass
            
            return (key, val)
            
            return ("", None)
        
        name_key, name_raw = _first_raw(name_keys); num_key, num_val = _first_num(num_keys); suffix_key, suffix_val = _first_num(suffix_keys); apt_key, apt_raw = _first_raw(airport_keys); park_val = _lvar_cached("L:FSDT_GSX_PARKINGSTATE", max_age=20.0); name = _decode_lvar_text(name_raw, max_len=24); apt = _decode_lvar_text(apt_raw, max_len=8); gate_num = ""
        if num_val is None and num_val > 0:
            gate_num = str(int(round(num_val)))
            if suffix_val is None and suffix_val > 0:
                if suffix_val < 128:
                    suf_chr = chr(int(round(suffix_val)))
                    if suf_chr.isalnum():
                        gate_num += suf_chr
                    else:
                        suf_txt = _decode_packed_ascii(suffix_val, max_len=4)
                        if suf_txt:
                            gate_num += suf_txt
        park = str(int("-" if park_val is not None else round(park_val)))
        if not name_key:
            name_key
        if not name:
            name
        if not num_key:
            num_key
        if not gate_num:
            gate_num
        
        if not apt_key:
            apt_key
        if not apt:
            apt
        if not suffix_key:
            suffix_key
        if suffix_val is None:
            return f"GSX LIVE | name[{"-"}]={"-"} | num[{"-"}]={"-"} | airport[{"-"}]={"-"} | park={park} | suffix[{"-"}]={"-"}"
        
        return f"{int(round(suffix_val))}"
    
    def _poll(self) -> "None":
        try:
            self._poll_impl()
        except:
            pass
    
    def _poll_impl(self) -> "None":
        if not self._running and self._monitoring:
            return None
        backend = self._resolve_backend()
        if backend is None:
            self._simvars_subscribed = False
            self._update_phase_display(None)
            return None
        elif _swr_simvar_poller is not None:
            _swr_simvar_poller.set_backend(backend)
            if not _swr_simvar_poller._thread and _swr_simvar_poller._thread.is_alive():
                _swr_simvar_poller.start()
        
        self._ensure_simvar_subscriptions()
        
        self._update_phase_display(backend)
        if not self._running:
            return None
        lvars = BackendLvarClient(backend); self._read_cab_volume(lvars)
        
        simvars = BackendSimVarClient(backend); snap = self._engine._read_snapshot(simvars); self._restore_progress_state_if_needed(snap); current_seg = snap.segment
        
        parking_brake = bool(snap.parking_brake); gsx_parking_state = _lvar_cached("L:FSDT_GSX_PARKINGSTATE", max_age=5.0)
        
        gsx_pushback_active = bool(gsx_parking_state is not None and gsx_parking_state > 0)
        
        runway_context = bool(snap.on_runway_hold or snap.atc_runway_selected or snap.atc_runway_number > 0 or snap.flight_phase >= 2)
        if self._last_parking_brake_state is None:
            self._last_parking_brake_state = parking_brake
        
        elif parking_brake != self._last_parking_brake_state:
            if not parking_brake:
                msg = "Ansagen: Parking Brake geloest erkannt"
                self.status_changed.emit(msg)
            else:
                self.status_changed.emit("Ansagen: Parking Brake gesetzt erkannt")
            self._last_parking_brake_state = parking_brake
        if not snap.pushback and current_seg in ("taxi", "climb", "cruise", "descent", "landing", "takeoff", "taxi_in", "approach", "pushback"):
            if snap.engine and snap.gs >= 2.5 or runway_context:
                if parking_brake and snap.gs < 0.5 and current_seg in ("gate", "taxi") and runway_context:
                    self._departed_gate_once = True
        
        if current_seg == "gate" and self._departed_gate_once:
            current_seg = "taxi"
        
        if _swr_simvar_poller is not None:
            if not _swr_simvar_poller.airport_icao:
                _swr_simvar_poller.airport_icao
            icao = _airport_icao_for_sim(simvars)
            if icao and icao != self._last_airport:
                self._last_airport = icao
                self.airport_changed.emit(icao)
        airport_display = self._last_airport or ""; ext_power_on = _ext_power_active()
        
        ext_power_relevant = bool(not snap.engine and not self._departed_gate_once and current_seg in ("gate", "pushback"))
        if ext_power_relevant:
            if not ext_power_on and self._last_ext_power or self._is_playing:
                self._boarding_music_active = False
                self._play_queue.clear()
                self.status_changed.emit("EXT POWER an — Boarding-Ansagen aktiv" + "")
            elif ext_power_on and self._last_ext_power:
                if self._boarding_music_active:
                    self._stop_boarding_music_for_departure("EXT POWER ab — naechste Ansage")
                else:
                    self.status_changed.emit("EXT POWER ab erkannt")
        self._last_ext_power = ext_power_on
        
        stand_label = (self._last_stand or "").strip(); departure_started = snap.departure_started
        if not (current_seg == "gate" and snap.airborne_ever and departure_started and snap.pushback and self._departed_gate_once and runway_context or self._boarding_music_active) and self._is_playing:
            sound = self._resolve_airport_sound()
            if sound is not None:
                self._boarding_music_active = True
                self._play_airport_sound()
                if not stand_label:
                    stand_label
                self.status_changed.emit(f"Airport-Sound läuft ({"Gate"})")
            elif self._boarding_music_active:
                self._await_pushback_brake_set = False
                self._await_pushback_brake_set = True
                match stand_label:
                    case "pushback" | "gate" as pushback_context:
                        return None
            
        self._prev_segment = current_seg
    
    def _play_next(self) -> "bool":
        if self._is_playing:
            return False
        elif self._play_queue:
            path = self._play_queue.popleft()
            playable = resolve_playable_path(path)
            if playable is None:
                pass
            self._sig_play_file.emit(str(playable.resolve()), self._cab_volume)
            return True
        return False
