"""SWR — Stimmen-Ordner, Fenix-Dateinamen, Runway-Varianten."""
from __future__ import annotations
import re
from pathlib import Path
from app.services.swr_sound_packs import resolve_pack_path; SWR_SUFFIXES = {".mp3", ".occ", ".ogg", ".wav"}
SWR_ANNOUNCEMENT_NAMES: "'tuple[str, ...]'" = ("BoardingWelcome", "BoardingWelcome[Refueling]", "ArmDoors", "PreSafetyBriefing", "SafetyBriefing", "CabinDimTakeoff", "CrewSeatsTakeoff", "CallCabinSecureTakeoff", "AfterTakeoff", "FastenSeatbelts", "DescentSeatbelts", "CrewSeatsLanding", "CallCabinSecureLanding", "AfterLanding", "DisarmDoors", "DisembarkStarted", "BoardingComplete")
RUNWAY_IN_NAME = re.compile("\\[([0-9]{2}[LRC]?)\\]", re.IGNORECASE); RUNWAY_TOKEN = re.compile("^([0-9]{2}[LRC]?)$", re.IGNORECASE)
def voice_pack_root(_root: "'Path'", pack_id: "'str'") -> "'Path'":
    return resolve_pack_path(pack_id)

def _normalize_stem(name: "'str'") -> "'str'":
    stem = name.lower()
    if "[" in stem:
        stem = stem.split("[", 1)[0]
    return stem.strip()

def scan_runway_variants(library: "'dict[str, object]'") -> "'list[str]'":
    found = set()
    for key, path in library.items():
        match = RUNWAY_IN_NAME.search(str(key))
        if match:
            found.add(match.group(1).upper())
            continue
        elif not hasattr(path, "parent"):
            continue
        parent_name = getattr(path.parent, "name", "")
        if parent_name not in SWR_ANNOUNCEMENT_NAMES:
            continue
        token = str(getattr(path, "stem", "")).upper()
        if not RUNWAY_TOKEN.match(token):
            continue
        found.add(token)
    return sorted(found, key=_runway_sort_key)

def _runway_sort_key(value: "'str'") -> "'tuple[int, str]'":
    number = int(value[:2]) if len(value) >= 2 and value[:2].isdigit() else 99
    suffix = value[2:].upper() if len(value) > 2 else ""
    return (number, suffix)

def normalize_runway(value: "'str | object'") -> "'str'":
    if callable(value) and not isinstance(value, str):
        return ""
    elif not isinstance(value, str):
        value = str(value or "")
    text = value.strip().upper().replace("RWY", "").replace("RUNWAY", "").strip()
    if not text:
        return ""
    match = RUNWAY_TOKEN.match(text)
    if match:
        return match.group(1).upper()
    match = re.search("([0-9]{2}[LRC]?)", text)
    if match:
        return match.group(1).upper()
    return ""

def format_runway_from_number(number: "'float'", suffix: "'str'"="") -> "'str'":
    if number <= 0:
        return ""
    base = f"{int(round(number)):02d}"
    return normalize_runway(base + (suffix or ""))

def build_library(root: "'Path'") -> "'dict[str, Path]'":
    library = {}
    if not root.is_dir():
        return library
    manifest = root / "manifest.json"
    if manifest.is_file():
        _load_manifest(manifest, root, library)
    for path in root.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in SWR_SUFFIXES:
            continue
        library[path.stem] = path
        library.setdefault(_normalize_stem(path.stem), path)
        parent = path.parent
        if not parent != root:
            continue
        elif parent.name not in SWR_ANNOUNCEMENT_NAMES:
            continue
        folder_key = f"{parent.name}/{path.stem}"
        library[folder_key] = path
        library.setdefault(f"{parent.name}[{path.stem.upper()}]", path)
    return library

def _load_manifest(manifest: "'Path'", root: "'Path'", library: "'dict[str, Path]'") -> "'None'":
    import json
    try:
        payload = json.loads(manifest.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            return None
        for name, rel in payload.items():
            if not isinstance(rel, str):
                continue
            path = root / rel
            if not path.is_file():
                continue
            library[str(name)] = path
    except (OSError, json.JSONDecodeError):
        pass

def resolve_announcement_files(library: "'dict[str, Path]'", names: "'tuple[str, ...]'", *, runway: "'str'"="") -> "'list[Path]'":
    resolved = []; runway = normalize_runway(runway)
    for name in names:
        path = _resolve_single_name(library, name, runway=runway)
        if path is not None:
            resolved.append(path)
    return resolved

def _resolve_single_name(library: "'dict[str, Path]'", name: "'str'", *, runway: "'str'") -> "'Path | None'":
    if runway:
        for key in (f"{name}[{runway}]", f"{name}/{runway}", f"{name}[{runway.lower()}]", f"{name}/{runway.lower()}"):
            path = library.get(key)
            if path is not None:
                return path
    for key in (name, _normalize_stem(name)):
        path = library.get(key)
        if path is not None:
            return path
    if runway:
        for lib_key, path in library.items():
            if not lib_key.lower().startswith(name.lower()):
                continue
            match = RUNWAY_IN_NAME.search(lib_key)
            if match and match.group(1).upper() == runway:
                return path
    return None
