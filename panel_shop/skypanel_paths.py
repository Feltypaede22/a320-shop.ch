"""Gemeinsame Pfade für SkyPanel-Bridges (Windows + Linux/Raspi)."""
from __future__ import annotations

import sys
from pathlib import Path


def skypanel_cfg_dir() -> Path:
    if sys.platform == "win32":
        return Path.home() / "AppData" / "Roaming" / "SkyPanelLager"
    return Path.home() / ".config" / "SkyPanelLager"
