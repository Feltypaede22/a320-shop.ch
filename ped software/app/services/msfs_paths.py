"""MSFS Community-Ordner (2020 vs 2024)."""

from __future__ import annotations

from pathlib import Path


def community_roots() -> list[Path]:
    local = Path.home() / "AppData/Local/Packages"
    names = [
        "Microsoft.Limitless_8wekyb3d8bbwe",
        "Microsoft.FlightSimulator_8wekyb3d8bbwe",
    ]
    roots: list[Path] = []
    for name in names:
        base = local / name / "LocalCache/Packages"
        # Limitless/MSFS 2024 Store: Add-ons in Community (MobiFlight, Fenix, FSUIPC …).
        for sub in ("Community", "Community2024"):
            candidate = base / sub
            if candidate.is_dir():
                roots.append(candidate)
    return roots


def fenix_panel_bridge_wasm_paths() -> list[Path]:
    return [
        root / "fenix-panel-bridge/modules/FenixPanelBridge.wasm"
        for root in community_roots()
    ]


def find_fenix_panel_bridge_wasm() -> Path | None:
    for path in fenix_panel_bridge_wasm_paths():
        if path.is_file():
            return path
    return None
