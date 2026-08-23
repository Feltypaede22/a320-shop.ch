"""Persistente User-Einstellungen (JSON neben dem Projekt)."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

SETTINGS_PATH = Path(__file__).resolve().parent.parent / "data" / "user_settings.json"


def load_settings() -> dict[str, Any]:
    try:
        if SETTINGS_PATH.exists():
            return json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        logger.warning("Settings laden fehlgeschlagen: %s", exc)
    return {}


def save_settings(data: dict[str, Any]) -> bool:
    try:
        SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
        existing = load_settings()
        existing.update(data)
        SETTINGS_PATH.write_text(
            json.dumps(existing, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("Settings speichern fehlgeschlagen: %s", exc)
        return False


def get_simbrief_username(default: str = "") -> str:
    stored = str(load_settings().get("simbrief_username") or "").strip()
    return stored or (default or "").strip()


def set_simbrief_username(username: str) -> bool:
    return save_settings({"simbrief_username": (username or "").strip()})


def get_shelly_ip(default: str = "") -> str:
    stored = str(load_settings().get("shelly_ip") or "").strip()
    return stored or (default or "").strip()


def set_shelly_ip(ip: str) -> bool:
    return save_settings({"shelly_ip": (ip or "").strip()})


def get_pi_dashboard_ip(default: str = "") -> str:
    stored = str(load_settings().get("pi_dashboard_ip") or "").strip()
    return stored or (default or "").strip()


def set_pi_dashboard_ip(ip: str) -> bool:
    return save_settings({"pi_dashboard_ip": (ip or "").strip()})
