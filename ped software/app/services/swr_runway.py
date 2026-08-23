"""Runway-Erkennung für SWR-Ansagen (Start-/Landebahn)."""
from __future__ import annotations
from app.services.backend_simvar_client import BackendSimVarClient
from app.services.swr_library import normalize_runway, scan_runway_variants

def _simvar_cache_fast(name: "'str'", units: "'str'"):
    from app.services.sim_backend.wasm_push import lvar_cache_get
    for key in (f"(A:{name}, {units})", f"(A:{name}, {units.upper()})", f"(A:{name}, {units.title()})"):
        val = lvar_cache_get(key, max_age=30.0)
        if val is not None:
            return val
    return None

def _sim_bool(simvars: "'BackendSimVarClient'", name: "'str'") -> "'bool'":
    value = _simvar_cache_fast(name, "Bool")
    if value is None:
        value = _simvar_cache_fast(name, "Number")
    if value is not None:
        return bool(float(value) >= 0.5)
    try:
        return bool(simvars.get(name, "Bool"))
    except Exception:
        return False

def _sim_float(simvars: "'BackendSimVarClient'", name: "'str'", units: "'str'"="Number") -> "'float'":
    value = _simvar_cache_fast(name, units)
    if value is not None:
        return float(value)
    try:
        value = simvars.get(name, units)
        if value is not None:
            return float(value)
    except Exception:
        pass
    return 0.0

def pick_runway_from_library(library: "'dict'", *, nav_number: "'float'", segment: "'str'") -> "'str'":
    variants = scan_runway_variants(library)
    if not variants:
        return ""
    elif nav_number > 0:
        base = f"{int(round(nav_number)):02d}"
        for suffix in ("L", "R", "C", ""):
            candidate = normalize_runway(base + suffix)
            if candidate in variants:
                return candidate
        return ""
    elif len(variants) == 1 and segment in ("taxi", "landing", "takeoff", "approach"):
        return variants[0]
    return ""

def _runway_from_atc(simvars: "'BackendSimVarClient'") -> "'str'":
    atc_number = _sim_float(simvars, "ATC RUNWAY NUMBER", "Number")
    if atc_number <= 0:
        return ""
    suffix_map = {1: "L", 2: "R", 3: "C", 0: ""}; designator = int(_sim_float(simvars, "ATC RUNWAY DESIGNATOR", "Enum")); suffix = suffix_map.get(designator, "")
    return normalize_runway(f"{int(round(atc_number)):02d}{suffix}")

def _runway_from_heading(heading_deg: "'float'") -> "'str'":
    if heading_deg < 0:
        return ""
    number = int(round(heading_deg / 10.0)) % 36
    if number == 0:
        number = 36
    return normalize_runway(f"{number:02d}")

def _heading_to_runway_number(heading_deg: "'float'") -> "'int'":
    number = int(round(float(heading_deg) / 10.0)) % 36
    if number == 0:
        return 36
    return number

def _variant_heading_error(variant: "'str'", heading_deg: "'float'") -> "'float'":
    text = str(variant or "").strip().upper()
    if len(text) < 2 or not text[:2].isdigit():
        return 999.0
    target = (int(text[:2]) * 10) % 360
    delta = abs(((heading_deg - target + 180) % 360) - 180)
    return delta

def _runway_from_heading_and_library(heading_deg: "'float'", library: "'dict'") -> "'str'":
    variants = scan_runway_variants(library)
    if not variants:
        return _runway_from_heading(heading_deg)
    number = _heading_to_runway_number(heading_deg); base = f"{number:02d}"; exact = [v for v in variants if str(v).upper().startswith(base)]
    if exact:
        return normalize_runway(sorted(exact)[0])
    best = min(variants, key=(lambda v: _variant_heading_error(v, heading_deg)))
    return normalize_runway(best)

def detect_runway_designator(simvars: "'BackendSimVarClient'", *, segment: "'str'", library: "'dict'", override: "'str'") -> "'str'":
    manual = normalize_runway(override)
    if manual and manual.lower() not in ("auto", "automatic"):
        return manual
    heading = _sim_float(simvars, "PLANE HEADING DEGREES MAGNETIC", "Degrees"); nav_number = _sim_float(simvars, "NAV LOC RUNWAY NUMBER", "Number")
    if nav_number <= 0:
        nav_number = _sim_float(simvars, "NAV LOC RUNWAY NUMBER")
    if segment in ("taxi", "takeoff") and heading > 0:
        by_heading = _runway_from_heading_and_library(heading, library)
        if by_heading:
            return by_heading
    atc = _runway_from_atc(simvars)
    if atc:
        return atc
    picked = pick_runway_from_library(library, nav_number=nav_number, segment=segment)
    if picked:
        return picked
    elif _sim_bool(simvars, "ATC RUNWAY SELECTED") and nav_number > 0:
        return normalize_runway(f"{int(round(nav_number)):02d}")
    elif segment in ("taxi", "landing", "takeoff", "approach"):
        from_heading = ""
        if from_heading:
            return from_heading
    return ""
