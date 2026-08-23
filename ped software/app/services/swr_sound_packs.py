"""Sound-Pack-Katalog für Ansagen (SWR, Lufthansa, …)."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path

_log = logging.getLogger(__name__)

_CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "swr_sound_packs.json"
_RESOURCES_ROOT = Path(__file__).resolve().parent.parent / "resources"
_AUDIO_SUFFIXES = frozenset({".occ", ".ogg", ".wav", ".mp3"})

_DEFAULT_PACKS: tuple[dict[str, str], ...] = (
    {"id": "swr", "label": "SWR"},
    {"id": "lufthansa", "label": "Lufthansa"},
    {"id": "eurowings", "label": "Eurowings"},
    {"id": "edelweiss", "label": "Edelweiss"},
    {"id": "austrian", "label": "Austrian"},
)


@dataclass(frozen=True)
class SwrSoundPack:
    pack_id: str
    label: str


def resources_root() -> Path:
    return _RESOURCES_ROOT


def pack_resources_dir(pack_id: str) -> Path:
    """Eingebetteter Pfad: app/resources/{pack_id}/"""
    return _RESOURCES_ROOT / str(pack_id or "swr").strip()


def _desktop_candidates(pack_id: str) -> tuple[Path, ...]:
    names = {pack_id, pack_id.lower(), pack_id.capitalize(), pack_id.title()}
    bases = (
        Path.home() / "Desktop",
        Path.home() / "OneDrive" / "Desktop",
    )
    out: list[Path] = []
    seen: set[Path] = set()
    for base in bases:
        for name in names:
            path = base / name
            if path not in seen:
                seen.add(path)
                out.append(path)
    return tuple(out)


def _dir_has_audio(path: Path, *, deep: bool = False) -> bool:
    if not path.is_dir():
        return False
    try:
        for entry in path.iterdir():
            if entry.is_file() and entry.suffix.lower() in _AUDIO_SUFFIXES:
                return True
            if deep and entry.is_dir():
                for nested in entry.iterdir():
                    if nested.is_file() and nested.suffix.lower() in _AUDIO_SUFFIXES:
                        return True
    except OSError:
        return False
    return False


def sync_desktop_pack_if_empty(pack_id: str) -> None:
    """Desktop-{pack} einmalig nach app/resources/{pack} kopieren (nur wenn leer)."""
    embedded = pack_resources_dir(pack_id)
    if _dir_has_audio(embedded, deep=True):
        return
    for desktop in _desktop_candidates(pack_id):
        if not _dir_has_audio(desktop, deep=True):
            continue
        try:
            import shutil

            embedded.mkdir(parents=True, exist_ok=True)
            for path in desktop.rglob("*"):
                if not path.is_file() or path.suffix.lower() not in _AUDIO_SUFFIXES:
                    continue
                dest = embedded / path.relative_to(desktop)
                if dest.is_file():
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, dest)
        except OSError as exc:
            _log.debug("desktop pack sync (%s): %s", pack_id, exc)
        return


def resolve_pack_path(pack_id: str) -> Path:
    """Aktives Pack: zuerst app/resources/{id}, sonst Desktop/{id}."""
    pack_id = str(pack_id or "swr").strip() or "swr"
    embedded = pack_resources_dir(pack_id)
    if _dir_has_audio(embedded, deep=True):
        return embedded
    for desktop in _desktop_candidates(pack_id):
        if _dir_has_audio(desktop, deep=True):
            return desktop
    return embedded


def list_sound_pack_choices() -> list[tuple[str, str]]:
    """(id, Anzeige-Label) — nur Config, kein Dateiscan."""
    return [(pack.pack_id, pack.label) for pack in load_sound_packs()]


def load_sound_packs() -> tuple[SwrSoundPack, ...]:
    raw_packs = _load_config_packs()
    packs: list[SwrSoundPack] = []
    for entry in raw_packs:
        pack_id = str(entry.get("id", "")).strip()
        label = str(entry.get("label", "")).strip()
        if not pack_id or not label:
            continue
        packs.append(SwrSoundPack(pack_id=pack_id, label=label))
    if not packs:
        return tuple(
            SwrSoundPack(pack_id=item["id"], label=item["label"])
            for item in _DEFAULT_PACKS
        )
    return tuple(packs)


def resolve_sound_pack(pack_id: str) -> SwrSoundPack | None:
    for pack in load_sound_packs():
        if pack.pack_id == pack_id:
            return pack
    return None


def _load_config_packs() -> list[dict[str, str]]:
    if not _CONFIG_PATH.is_file():
        return [dict(item) for item in _DEFAULT_PACKS]
    try:
        payload = json.loads(_CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        _log.warning("swr_sound_packs.json: %s", exc)
        return [dict(item) for item in _DEFAULT_PACKS]
    packs = payload.get("packs") if isinstance(payload, dict) else payload
    if not isinstance(packs, list):
        return [dict(item) for item in _DEFAULT_PACKS]
    result: list[dict[str, str]] = []
    for entry in packs:
        if isinstance(entry, dict):
            result.append({str(k): str(v) for k, v in entry.items()})
    return result or [dict(item) for item in _DEFAULT_PACKS]
