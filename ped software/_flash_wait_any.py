# -*- coding: utf-8 -*-
"""Wartet auf USB-ab/an für mehrere Panels und flasht automatisch.

Usage:
  python _flash_wait_any.py
  python _flash_wait_any.py COM25:rmp COM5:rmp_fo COM17:cpt_door
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from app.services.pro_micro_flasher import (
    FIRMWARE_PROFILES,
    PRO_MICRO_BOOTLOADER_VID_PIDS,
    PRO_MICRO_VID_PIDS,
    FirmwareProfile,
    ProMicroFlasher,
)
from app.services.serial_devices import (
    begin_flash_session,
    end_flash_session,
    invalidate_comports_cache,
    probe_panel_identity,
)

if "acp_fo" not in FIRMWARE_PROFILES:
    FIRMWARE_PROFILES["acp_fo"] = FirmwareProfile(
        key="acp_fo", label="FO ACP", project_dir="firmware-acp"
    )

DEFAULT_JOBS = [
    ("COM25", "rmp"),
    ("COM5", "rmp_fo"),
    ("COM17", "cpt_door"),
]


def ports_snap() -> dict[str, tuple[int | None, str]]:
    from serial.tools import list_ports

    out: dict[str, tuple[int | None, str]] = {}
    for entry in list_ports.comports():
        vid = getattr(entry, "vid", None)
        pid = getattr(entry, "pid", None)
        port = (entry.device or "").strip().upper()
        if not port or vid is None:
            continue
        if (vid, pid) not in PRO_MICRO_VID_PIDS and (
            vid,
            pid,
        ) not in PRO_MICRO_BOOTLOADER_VID_PIDS:
            continue
        sn = (getattr(entry, "serial_number", None) or "").strip()
        out[port] = (pid, sn)
    return out


def main() -> int:
    jobs: list[tuple[str, str]] = []
    for arg in sys.argv[1:]:
        if ":" in arg:
            port, profile = arg.split(":", 1)
            jobs.append((port.upper(), profile.strip()))
    if not jobs:
        jobs = list(DEFAULT_JOBS)

    flasher = ProMicroFlasher(project_root=ROOT)
    pending: dict[str, dict] = {}
    for port, profile in jobs:
        hex_path = flasher.resolve_firmware_path(profile)
        if hex_path is None or not Path(hex_path).exists():
            print(f"SKIP {port}: keine HEX für {profile}", flush=True)
            continue
        snap = ports_snap()
        if port not in snap:
            print(f"SKIP {port}: Port nicht sichtbar", flush=True)
            continue
        pid, usb = snap[port]
        pending[port] = {
            "profile": profile,
            "hex": Path(hex_path),
            "usb": usb,
            "label": FIRMWARE_PROFILES[profile].label,
        }
        print(f"Warte: {port}  {pending[port]['label']}  usb={usb}", flush=True)

    if not pending:
        print("Nichts zu flashen.", flush=True)
        return 1

    print(
        "\n>>> Ziehe nacheinander USB ab (5 s), stecke ein — ich flashe automatisch.\n"
        "    Strg+C zum Abbrechen. Timeout 15 Minuten.\n",
        flush=True,
    )

    begin_flash_session()
    results: list[tuple[str, str, bool, str]] = []
    try:
        baseline = ports_snap()
        gone_usb: dict[str, tuple[str, dict]] = {}  # usb -> (port, job)
        deadline = time.time() + 900.0

        while pending and time.time() < deadline:
            now = ports_snap()
            # Port weg?
            for port, job in list(pending.items()):
                if port not in now:
                    usb = (job["usb"] or "").upper()
                    print(f"  … {port} getrennt — warte auf Wiedereinstecken…", flush=True)
                    gone_usb[usb or port] = (port, job)
                    del pending[port]

            # Neuer / zurückgekommener Port?
            for port, (pid, sn) in now.items():
                sn_u = (sn or "").upper()
                match_key = None
                if sn_u and sn_u in gone_usb:
                    match_key = sn_u
                elif port in gone_usb:
                    match_key = port
                else:
                    # neuer Port während wir auf etwas warten
                    for gk, (old_port, job) in list(gone_usb.items()):
                        if not job["usb"] and port not in baseline:
                            match_key = gk
                            break
                        if sn_u and job["usb"] and sn_u == job["usb"].upper():
                            match_key = gk
                            break
                if match_key is None:
                    continue
                old_port, job = gone_usb.pop(match_key)
                label = job["label"]
                print(
                    f"\n=== Flash {label} → {port} (war {old_port}) — "
                    f"USB-only: Bootloader ~8 s, Retries à 2.5 s ===",
                    flush=True,
                )
                ok = False
                msg = ""
                # Nur USB-Strom → Power-On = Caterina ~8 s. Windows braucht oft
                # 1–3 s bis COM da ist → kurze avrdude-Timeouts, viele Versuche.
                attempt_deadline = time.time() + 12.0
                attempt = 0
                while time.time() < attempt_deadline:
                    attempt += 1
                    again = ports_snap()
                    if not again:
                        time.sleep(0.05)
                        continue
                    bl = None
                    bl_pid = None
                    # 1) echter Bootloader-PID
                    for p, (pid2, sn2) in again.items():
                        if pid2 in {0x9203, 0x9207, 0x0037, 0x8037}:
                            if (
                                not job["usb"]
                                or not sn2
                                or sn2.upper() == job["usb"].upper()
                            ):
                                bl, bl_pid = p, pid2
                                break
                    # 2) gleiches USB-Serial (auch wenn schon 0x9206)
                    if bl is None:
                        for p, (pid2, sn2) in again.items():
                            if sn2 and job["usb"] and sn2.upper() == job["usb"].upper():
                                bl, bl_pid = p, pid2
                                break
                    if bl is None:
                        # 3) neuer Port der vorher nicht da war
                        for p, (pid2, sn2) in again.items():
                            if p not in baseline:
                                bl, bl_pid = p, pid2
                                break
                    if bl is None:
                        bl, bl_pid = port, again.get(port, (None, ""))[0]
                    print(
                        f"  Versuch {attempt} auf {bl} PID={bl_pid:#06x}"
                        if isinstance(bl_pid, int)
                        else f"  Versuch {attempt} auf {bl}",
                        flush=True,
                    )
                    ok, msg = flasher._flash_with_avrdude(
                        job["hex"],
                        bl,
                        live_output=True,
                        timeout=2.5,
                        skip_port_prep=True,
                    )
                    if ok:
                        break
                    time.sleep(0.05)
                print(msg[-1200:] if len(msg) > 1200 else msg, flush=True)
                info = ""
                if ok:
                    invalidate_comports_cache()
                    time.sleep(2.5)
                    for p in sorted(ports_snap()):
                        try:
                            ident = probe_panel_identity(p, timeout=1.2)
                        except Exception:
                            ident = None
                        if ident and ident.panel:
                            info = f"{p}: {ident.panel} SN={ident.hardware_sn} FW={ident.firmware_version}"
                            break
                results.append((old_port, label, ok, info or ("OK" if ok else "FAIL")))
                print(f"RESULT {old_port}: {'OK' if ok else 'FAIL'} {info}", flush=True)
                baseline = ports_snap()

            time.sleep(0.15)

        for port, job in pending.items():
            results.append((port, job["label"], False, "Timeout — USB nicht getrennt"))
            print(f"TIMEOUT {port} {job['label']}", flush=True)
    finally:
        end_flash_session()

    print("\n=== Ergebnis ===", flush=True)
    for port, label, ok, info in results:
        print(f"  [{'OK' if ok else 'FAIL'}] {port} {label}: {info}", flush=True)
    return 0 if results and all(r[2] for r in results) else 2


if __name__ == "__main__":
    raise SystemExit(main())
