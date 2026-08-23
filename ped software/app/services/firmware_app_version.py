"""Version des SkyPanel Firmware Updater (eigenes version.json)."""
from __future__ import annotations

import json

from app.services.app_paths import bundle_root, runtime_root

_DEFAULT = {
    "version": "1.0.0",
    "build_date": "2026-08-23",
    "channel": "stable",
    "notes": "",
}


def load_firmware_updater_version_info() -> dict:
    candidates = [
        runtime_root() / "firmware_updater_version.json",
        runtime_root() / "_internal" / "firmware_updater_version.json",
        bundle_root() / "firmware_updater_version.json",
    ]
    for path in candidates:
        try:
            if not path.is_file():
                continue
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            if isinstance(data, dict) and data.get("version"):
                out = dict(_DEFAULT)
                out["version"] = str(data.get("version") or "1.0.0").strip() or "1.0.0"
                out["build_date"] = str(data.get("build_date") or out["build_date"])
                out["channel"] = str(data.get("channel") or out["channel"])
                out["notes"] = str(data.get("notes") or "")
                return out
        except Exception:
            continue
    return dict(_DEFAULT)


def firmware_app_version() -> str:
    return str(load_firmware_updater_version_info().get("version") or "1.0.0")


def firmware_build_date() -> str:
    return str(load_firmware_updater_version_info().get("build_date") or "")


def firmware_version_text() -> str:
    info = load_firmware_updater_version_info()
    parts = [f"SkyPanel Firmware Updater {info.get('version', '1.0.0')}"]
    build = str(info.get("build_date") or "").strip()
    if build:
        parts.append(f"({build})")
    return " ".join(parts)
