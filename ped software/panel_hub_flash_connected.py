# -*- coding: utf-8 -*-
"""Flasht alle aktuell angeschlossenen Panels nacheinander (IDENT → Profil → Flash → Verify)."""
from __future__ import annotations

import io
import sys
import time
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from app.services.pro_micro_flasher import (
    FIRMWARE_PROFILES,
    FirmwareProfile,
    ProMicroFlasher,
)
from app.services.serial_devices import (
    begin_flash_session,
    end_flash_session,
    invalidate_comports_cache,
    list_serial_ports,
    probe_panel_identity,
    release_ports_for_hotplug,
)

# FO-ACP Profil (Env promicro16_fo) — fehlt in FIRMWARE_PROFILES
if "acp_fo" not in FIRMWARE_PROFILES:
    FIRMWARE_PROFILES["acp_fo"] = FirmwareProfile(
        key="acp_fo",
        label="First Officer ACP",
        project_dir="firmware-acp",
    )

# SN aus pcbs.json / Live: CPT vs FO zuordnen wenn IDENT nur generisch ist
KNOWN_SN_PROFILE = {
    "RMP-AEF5F5F2": "rmp",
    "RMP-4D96C9CF": "rmp_fo",
    "ACP-C063046E": "acp",
    "ACP-57CBBDB4": "acp_fo",
    "DOOR-42003E52": "cpt_door",
}


def sep(msg: str) -> None:
    print(f"\n{'=' * 60}\n  {msg}\n{'=' * 60}", flush=True)


def resolve_profile(panel: str, sn: str) -> str | None:
    sn_u = (sn or "").strip().upper()
    if sn_u in KNOWN_SN_PROFILE:
        return KNOWN_SN_PROFILE[sn_u]
    p = (panel or "").strip().upper().replace(" ", "")
    if p in {"RMP", "RMPCPT", "RMP1"}:
        return "rmp"
    if p in {"RMP-FO", "RMPFO", "RMP2"}:
        return "rmp_fo"
    if "ACP" in p and "FO" in p:
        return "acp_fo"
    if "ACP" in p:
        return "acp"
    if "CPT" in p and "DOOR" in p:
        return "cpt_door"
    if "DOOR" in p:
        return "cpt_door"
    return None


def verify(port: str) -> str:
    invalidate_comports_cache()
    release_ports_for_hotplug([port])
    time.sleep(2.0)
    for _ in range(5):
        try:
            ident = probe_panel_identity(port, timeout=1.5)
        except Exception:
            ident = None
        if ident and ident.panel:
            return f"{ident.panel} SN={ident.hardware_sn or '-'} FW={ident.firmware_version or '-'}"
        time.sleep(1.0)
    return "(keine IDENT-Antwort)"


def main() -> int:
    flasher = ProMicroFlasher(project_root=ROOT)
    if not flasher.platformio_available:
        print("PlatformIO fehlt — pip install platformio")
        return 1

    # Zuerst ohne Flash-Lock scannen (sonst blockiert begin_flash_session die IDENT-Probe).
    try:
        devices = list(list_serial_ports())
        jobs: list[tuple[str, str, str, str]] = []
        for d in devices:
            if d.controller not in {"pro_micro", "generic"}:
                continue
            port = d.port
            try:
                ident = probe_panel_identity(port, timeout=1.5)
            except Exception:
                ident = None
            panel = ident.panel if ident else ""
            sn = (ident.hardware_sn if ident else "") or ""
            usb = (d.usb_serial or "").strip()
            profile = resolve_profile(panel, sn) or resolve_profile(panel, usb)
            # Fallback: bekannte USB-Pfad-Zuordnung (pcbs.json / Live)
            if not profile:
                usb_map = {
                    "7&2C0EF1EC&0&3": "rmp",       # COM25 Captain RMP
                    "7&19554147&0&2": "rmp_fo",    # COM5 FO RMP
                    "7&C1E2003&0&3": "acp",        # COM23 Captain ACP
                    "7&19554147&0&4": "acp_fo",    # COM16 FO ACP
                    "7&19554147&0&1": "cpt_door",  # COM17 CPT-DOOR
                }
                profile = usb_map.get(usb.upper()) or usb_map.get(usb)
            if not profile:
                # Letzter Fallback: Port aus aktuellem Scan
                port_map = {
                    "COM25": "rmp",
                    "COM5": "rmp_fo",
                    "COM23": "acp",
                    "COM16": "acp_fo",
                    "COM17": "cpt_door",
                }
                profile = port_map.get(port.upper())
            if not profile:
                print(f"Überspringe {port}: unbekanntes Panel ({panel!r} usb={usb})")
                continue
            jobs.append((port, profile, panel or profile, sn or usb))

        if not jobs:
            print("Keine flashbaren Panels gefunden.")
            return 1

        begin_flash_session()

        # Stabile Reihenfolge
        order = {"rmp": 0, "rmp_fo": 1, "acp": 2, "acp_fo": 3, "cpt_door": 4}
        jobs.sort(key=lambda j: (order.get(j[1], 50), j[0]))

        print(f"Flash-Plan ({len(jobs)} Panels):")
        for port, profile, panel, sn in jobs:
            label = FIRMWARE_PROFILES[profile].label
            print(f"  {port}: {label}  (jetzt: {panel}, SN {sn or '-'})")

        results: list[tuple[str, str, bool, str]] = []
        for i, (port, profile, panel, sn) in enumerate(jobs, 1):
            label = FIRMWARE_PROFILES[profile].label
            sep(f"{i}/{len(jobs)}  {label}  →  {port}")
            print(f"  Vorher: {panel} SN={sn or '-'}", flush=True)
            begin_flash_session(port)
            try:
                ok, msg = flasher.flash_profile(profile, port)
            finally:
                end_flash_session(port)
            print(msg[-2000:] if len(msg) > 2000 else msg, flush=True)
            if ok:
                info = verify(port)
                print(f"  Verify: {info}", flush=True)
                results.append((port, label, True, info))
            else:
                results.append((port, label, False, msg.splitlines()[-1] if msg else "fail"))
            time.sleep(1.5)

        sep("Ergebnis")
        for port, label, ok, info in results:
            print(f"  [{'OK' if ok else 'FAIL'}] {port} {label}: {info}")
        return 0 if all(r[2] for r in results) else 2
    finally:
        end_flash_session()


if __name__ == "__main__":
    raise SystemExit(main())
