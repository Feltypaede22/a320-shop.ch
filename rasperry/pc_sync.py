#!/usr/bin/env python3
"""
MSFS Add-on Sync (Windows): Pi Samba → Community-Ordner.

Produktiv:
    python pc_sync.py
    pc_sync.bat

Lokal ohne Pi (gleiche Logik, lokaler Ordner):
    python pc_sync.py --local
    pc_sync_local.bat

1  Quelle: Samba oder lokal ~/flusi_downloads
2  Netzprüfung (nur ohne --local)
3  Entpackte Add-ons suchen (manifest.json / layout.json)
4  Nach Community verschieben
5  Vorhandene sauber überschreiben
6  Nach 3 s schließen (--local: 5 s, Fenster lesbar)
"""

from __future__ import annotations

import argparse
import os
import shutil
import socket
import sys
import time
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

# =============================================================================
# KONFIGURATION
# =============================================================================
PI_HOST = "192.168.1.50"
PI_SHARE = r"\\192.168.1.50\flusi_downloads"

# Lokaler Test ohne Pi (simuliert die Samba-Freigabe)
LOCAL_SOURCE = Path.home() / "flusi_downloads"
# Sicher: nicht echte MSFS-Community beschreiben. True = echte Community.
LOCAL_USE_REAL_COMMUNITY = False
LOCAL_TEST_COMMUNITY = Path(__file__).resolve().parent / "_test_community"

_LOCAL = Path(os.environ.get("LOCALAPPDATA", ""))
COMMUNITY_PRIMARY = (
    _LOCAL
    / "Packages"
    / "Microsoft.FlightSimulator_8wekyb3d8bbwe"
    / "LocalCache"
    / "Packages"
    / "Community"
)
COMMUNITY_FALLBACK = (
    _LOCAL
    / "Packages"
    / "Microsoft.Limitless_8wekyb3d8bbwe"
    / "LocalCache"
    / "Packages"
    / "Community"
)

CLOSE_AFTER_S = 3.0
CLOSE_AFTER_LOCAL_S = 5.0
PING_TIMEOUT_S = 2.0
# =============================================================================


def log(msg: str = "") -> None:
    print(msg, flush=True)


def resolve_community(local_test: bool, use_real_community: bool = False) -> Path | None:
    if local_test and not use_real_community:
        LOCAL_TEST_COMMUNITY.mkdir(parents=True, exist_ok=True)
        return LOCAL_TEST_COMMUNITY
    if COMMUNITY_PRIMARY.is_dir():
        return COMMUNITY_PRIMARY
    if COMMUNITY_FALLBACK.is_dir():
        return COMMUNITY_FALLBACK
    return None


def pi_reachable(host: str) -> bool:
    for port in (445, 139):
        try:
            with socket.create_connection((host, port), timeout=PING_TIMEOUT_S):
                return True
        except OSError:
            continue
    return False


def share_reachable(share: Path) -> bool:
    try:
        if not share.is_dir():
            return False
        next(share.iterdir(), None)
        return True
    except OSError:
        return False


def is_msfs_addon(folder: Path) -> bool:
    return (folder / "manifest.json").is_file() or (folder / "layout.json").is_file()


def find_addons(root: Path) -> list[Path]:
    found: list[Path] = []
    if not root.is_dir():
        return found
    if is_msfs_addon(root):
        return [root]

    try:
        children = sorted(p for p in root.iterdir() if p.is_dir())
    except OSError as exc:
        log(f"[FEHLER] Ordner nicht lesbar: {exc}")
        return found

    for child in children:
        if is_msfs_addon(child):
            found.append(child)
            continue
        try:
            nested = [p for p in child.iterdir() if p.is_dir() and is_msfs_addon(p)]
        except OSError:
            nested = []
        found.extend(nested if len(nested) != 1 else [nested[0]])

    uniq: dict[str, Path] = {}
    for p in found:
        try:
            uniq[str(p.resolve())] = p
        except OSError:
            uniq[str(p)] = p
    return list(uniq.values())


def move_addon(src: Path, community: Path) -> Path:
    dest = community / src.name
    if dest.exists():
        log(f"  Überschreibe: {dest.name}")
        shutil.rmtree(dest)
    try:
        src.rename(dest)
    except OSError:
        shutil.copytree(src, dest)
        shutil.rmtree(src)
    return dest


def ensure_demo_addon(source: Path) -> Path:
    """Legt ein Mini-Test-Addon an, falls Quelle leer ist."""
    demo = source / "test-addon-local"
    demo.mkdir(parents=True, exist_ok=True)
    manifest = demo / "manifest.json"
    if not manifest.exists():
        manifest.write_text(
            '{\n  "title": "Local Test Addon",\n  "content_type": "SCENERY",\n'
            '  "package_version": "0.0.1"\n}\n',
            encoding="utf-8",
        )
    layout = demo / "layout.json"
    if not layout.exists():
        layout.write_text('{\n  "content": []\n}\n', encoding="utf-8")
    return demo


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="MSFS Add-on Sync Pi → Community")
    p.add_argument(
        "--local",
        action="store_true",
        help="Ohne Pi: Quelle = ~/flusi_downloads, Ziel = _test_community",
    )
    p.add_argument(
        "--demo",
        action="store_true",
        help="Mit --local: falls leer, Demo-Addon anlegen",
    )
    p.add_argument(
        "--real-community",
        action="store_true",
        help="Mit --local: echte MSFS-Community als Ziel (Vorsicht)",
    )
    return p.parse_args()


def main() -> int:
    args = parse_args()
    local_test = bool(args.local) or os.environ.get("PC_SYNC_LOCAL", "").strip() in {
        "1",
        "true",
        "yes",
    }
    use_real = bool(args.real_community) or LOCAL_USE_REAL_COMMUNITY

    if local_test:
        source = LOCAL_SOURCE
        source.mkdir(parents=True, exist_ok=True)
        log("=== PC Sync LOCAL (ohne Pi) ===")
        log(f"Quelle   : {source}")
    else:
        source = Path(PI_SHARE)
        log("=== PC Sync: Pi → MSFS Community ===")
        log(f"Share    : {PI_SHARE}")

    community = resolve_community(local_test, use_real_community=use_real)
    log(f"Community: {community or '(nicht gefunden)'}")
    if local_test and community == LOCAL_TEST_COMMUNITY:
        log("         (Testordner — echte MSFS-Community unberührt)")
    log()

    if local_test:
        log("[1/3] Pi-Check übersprungen (--local)")
        if not share_reachable(source):
            log(f"[FEHLER] Lokaler Ordner nicht nutzbar: {source}")
            return 1
        log("       Lokale Quelle OK")
        if not find_addons(source):
            # Ohne Pi: leere Quelle → Demo anlegen, damit der Flow testbar ist
            demo = ensure_demo_addon(source)
            log(f"       Demo-Addon angelegt: {demo.name}")
    else:
        log(f"[1/3] Prüfe Pi {PI_HOST} …")
        if not pi_reachable(PI_HOST):
            log(f"[FEHLER] Pi nicht erreichbar ({PI_HOST}).")
            log("         Tipp: lokal testen mit  python pc_sync.py --local --demo")
            return 1
        log("       OK")
        if not share_reachable(source):
            log(f"[FEHLER] Samba-Freigabe nicht erreichbar: {PI_SHARE}")
            return 1
        log("       Freigabe OK")

    if community is None:
        log("[FEHLER] Community-Ordner nicht gefunden.")
        return 1

    log("[2/3] Suche Add-ons …")
    addons = find_addons(source)
    if not addons:
        log("Keine Add-ons gefunden.")
        if local_test:
            log(f"Tipp: ZIP im Tab 7 ADDON laden, oder: python pc_sync.py --local --demo")
        return 0

    log(f"       {len(addons)} gefunden.")
    log("[3/3] Verschiebe …")

    moved = 0
    for addon in addons:
        try:
            dest = move_addon(addon, community)
            log(f"  OK  {addon.name}")
            log(f"      -> {dest}")
            moved += 1
        except OSError as exc:
            log(f"  FEHLER {addon.name}: {exc}")

    log()
    log(f"Fertig: {moved}/{len(addons)} verschoben.")
    return 0 if moved == len(addons) else 2


if __name__ == "__main__":
    code = 1
    local = "--local" in sys.argv or os.environ.get("PC_SYNC_LOCAL", "").strip() in {
        "1",
        "true",
        "yes",
    }
    wait = CLOSE_AFTER_LOCAL_S if local else CLOSE_AFTER_S
    try:
        code = main()
    except KeyboardInterrupt:
        log("\nAbgebrochen.")
        code = 130
    except Exception as exc:  # noqa: BLE001
        log(f"[FEHLER] {exc}")
        code = 1
    finally:
        log(f"\nSchließe in {wait:.0f} s …")
        time.sleep(wait)
    sys.exit(code)
