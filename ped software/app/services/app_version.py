"""App-Version aus version.json (Fallback: 0.5.0)."""
from __future__ import annotations

import json

from app.services.app_paths import bundle_root, runtime_root

_DEFAULT = {
    "version": "0.5.0",
    "build_date": "2026-08-22",
    "channel": "stable",
    "notes": "",
}


def load_version_info() -> dict:
    candidates = [
        runtime_root() / "version.json",
        runtime_root() / "_internal" / "version.json",
        bundle_root() / "version.json",
    ]
    for path in candidates:
        try:
            if not path.is_file():
                continue
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            if isinstance(data, dict) and data.get("version"):
                out = dict(_DEFAULT)
                out["version"] = str(data.get("version") or "0.5.0").strip() or "0.5.0"
                out["build_date"] = str(data.get("build_date") or out["build_date"])
                out["channel"] = str(data.get("channel") or out["channel"])
                out["notes"] = str(data.get("notes") or "")
                return out
        except Exception:
            continue
    return dict(_DEFAULT)


def app_version() -> str:
    return str(load_version_info().get("version") or "0.5.0")


def build_date() -> str:
    return str(load_version_info().get("build_date") or "")
