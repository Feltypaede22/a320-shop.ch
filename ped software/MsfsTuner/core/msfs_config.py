"""Locate and patch MSFS UserCfg.opt (MSFS 2024 nested + legacy flat)."""

from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from core.profiles import MsfsProfile


@dataclass(frozen=True)
class MsfsInstall:
    label: str
    config_path: Path


def discover_usercfg_paths() -> list[MsfsInstall]:
    """Find known MSFS 2020/2024 UserCfg.opt locations."""
    local = os.environ.get("LOCALAPPDATA", "")
    roaming = os.environ.get("APPDATA", "")
    candidates: list[tuple[str, Path]] = []

    if local:
        candidates.extend(
            [
                (
                    "MSFS 2020 (Microsoft Store)",
                    Path(local)
                    / "Packages"
                    / "Microsoft.FlightSimulator_8wekyb3d8bbwe"
                    / "LocalCache"
                    / "UserCfg.opt",
                ),
                (
                    "MSFS 2024 (Microsoft Store)",
                    Path(local)
                    / "Packages"
                    / "Microsoft.Limitless_8wekyb3d8bbwe"
                    / "LocalCache"
                    / "UserCfg.opt",
                ),
            ]
        )
    if roaming:
        candidates.extend(
            [
                ("MSFS 2020 (Steam/Store Roaming)", Path(roaming) / "Microsoft Flight Simulator" / "UserCfg.opt"),
                ("MSFS 2024 (Steam/Store Roaming)", Path(roaming) / "Microsoft Flight Simulator 2024" / "UserCfg.opt"),
            ]
        )

    found: list[MsfsInstall] = []
    seen: set[Path] = set()
    for label, path in candidates:
        resolved = path.resolve() if path.exists() else path
        if path.exists() and resolved not in seen:
            found.append(MsfsInstall(label=label, config_path=path))
            seen.add(resolved)
    return found


def backup_config(path: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = path.with_suffix(path.suffix + f".bak-{stamp}")
    shutil.copy2(path, backup)
    return backup


def is_nested_usercfg(text: str) -> bool:
    return "{Graphics" in text or "{Video" in text


_SECTION_OPEN = re.compile(r"^(\s*)\{([A-Za-z0-9_]+)\s*$")
_SECTION_CLOSE = re.compile(r"^(\s*)\}\s*$")
_KEY_LINE = re.compile(r"^(\s*)([A-Za-z0-9_]+)(\s+)(.+?)(\s*)$")


def apply_profile(
    path: Path,
    profile: MsfsProfile,
    *,
    make_backup: bool = True,
) -> tuple[Path | None, list[str], list[str]]:
    """
    Patch UserCfg.opt using dotted paths for nested MSFS 2024 configs,
    e.g. Graphics.Traffic.RoadQuality.

    Only the non-VR {Graphics} / {Video} trees are patched (not GraphicsVR).

    Returns: (backup_path, updated_paths, missing_paths)
    """
    if not path.exists():
        raise FileNotFoundError(f"Config nicht gefunden: {path}")

    backup_path = backup_config(path) if make_backup else None
    text = path.read_text(encoding="utf-8", errors="replace")

    if is_nested_usercfg(text):
        new_text, updated, missing = _apply_nested(text, profile.settings)
    else:
        new_text, updated, missing = _apply_flat(text, profile.settings)

    path.write_text(new_text, encoding="utf-8")
    return backup_path, updated, missing


def _line_ending(line: str) -> str:
    if line.endswith("\r\n"):
        return "\r\n"
    if line.endswith("\n"):
        return "\n"
    return "\n"


def _apply_nested(text: str, settings: dict[str, str]) -> tuple[str, list[str], list[str]]:
    wanted = dict(settings)
    updated: list[str] = []
    present: set[str] = set()
    stack: list[str] = []
    out: list[str] = []

    for line in text.splitlines(keepends=True):
        raw = line.rstrip("\r\n")
        open_m = _SECTION_OPEN.match(raw)
        if open_m:
            stack.append(open_m.group(2))
            out.append(line)
            continue

        if _SECTION_CLOSE.match(raw):
            if stack:
                stack.pop()
            out.append(line)
            continue

        key_m = _KEY_LINE.match(raw)
        if not key_m:
            out.append(line)
            continue

        indent, key, spaces, _value, _trail = key_m.groups()
        # Skip VR graphics tree entirely
        if stack and stack[0] == "GraphicsVR":
            out.append(line)
            continue

        path_key = ".".join([*stack, key])
        present.add(path_key)
        if path_key in wanted:
            ending = _line_ending(line)
            out.append(f"{indent}{key}{spaces}{wanted[path_key]}{ending}")
            updated.append(path_key)
        else:
            out.append(line)

    missing = [k for k in wanted if k not in present]
    return "".join(out), updated, missing


def _apply_flat(text: str, settings: dict[str, str]) -> tuple[str, list[str], list[str]]:
    """Legacy fallback: match either full path leaf or bare key."""
    wanted = dict(settings)
    # Also accept bare keys for older flat configs
    bare_map: dict[str, str] = {}
    for path_key, value in settings.items():
        bare_map[path_key.split(".")[-1]] = value

    updated: list[str] = []
    present: set[str] = set()
    out: list[str] = []

    for line in text.splitlines(keepends=True):
        raw = line.rstrip("\r\n")
        m = _KEY_LINE.match(raw)
        if not m:
            out.append(line)
            continue
        indent, key, spaces, _value, _trail = m.groups()
        present.add(key)
        if key in bare_map:
            ending = _line_ending(line)
            out.append(f"{indent}{key}{spaces}{bare_map[key]}{ending}")
            # Record matching profile path(s)
            for path_key, value in wanted.items():
                if path_key.endswith(f".{key}") or path_key == key:
                    if path_key not in updated:
                        updated.append(path_key)
            continue
        out.append(line)

    missing = [k for k in wanted if k.split(".")[-1] not in present]
    return "".join(out), updated, missing
