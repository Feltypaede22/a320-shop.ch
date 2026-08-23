# -*- coding: utf-8 -*-
"""Flash ein Panel: python _flash_one.py <profile> <COMx> [--wait-usb]

--wait-usb: wenn 1200-Baud-Reset nicht greift, auf USB-ab/an warten und
sofort im Bootloader-Fenster flashen.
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


def _ports() -> dict[str, tuple[int | None, str]]:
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
        out[port] = (pid, (getattr(entry, "serial_number", None) or "").strip())
    return out


def wait_usb_bootloader(hint_port: str, usb_serial: str, timeout: float = 90.0) -> str | None:
    """Wartet auf USB-ab/an: Port weg, dann Bootloader-Port (oder neuer App-Port)."""
    preferred = hint_port.strip().upper()
    print(
        f"\n>>> USB von {preferred} jetzt 5 s ABZIEHEN, dann wieder einstecken.\n"
        f"    Ich flashe automatisch im Bootloader-Fenster (~8 s).\n",
        flush=True,
    )
    before = _ports()
    gone = False
    deadline = time.time() + timeout
    while time.time() < deadline:
        now = _ports()
        if preferred not in now:
            gone = True
            print(f"  … {preferred} weg", flush=True)
            break
        time.sleep(0.2)
    if not gone:
        print("Timeout: Port wurde nicht getrennt.", flush=True)
        return None

    # Auf Re-Enumerate warten (Bootloader zuerst)
    deadline = time.time() + 20.0
    while time.time() < deadline:
        now = _ports()
        for port, (pid, sn) in now.items():
            if port in before and before[port][0] == pid and port != preferred:
                continue
            if pid in {0x9203, 0x9207, 0x0037, 0x8037}:
                if not usb_serial or not sn or sn.upper() == usb_serial.upper():
                    print(f"  … Bootloader auf {port} (PID {pid:#06x})", flush=True)
                    return port
            if usb_serial and sn and sn.upper() == usb_serial.upper():
                print(f"  … gleiches USB wieder da: {port}", flush=True)
                return port
            if port not in before:
                print(f"  … neuer Port {port} (PID {pid:#06x})", flush=True)
                return port
        time.sleep(0.1)
    print("Timeout: kein Port nach dem Einstecken.", flush=True)
    return None


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    wait_usb = "--wait-usb" in sys.argv[1:]
    if len(args) < 2:
        print("Usage: python _flash_one.py <profile> <COMx> [--wait-usb]")
        return 1
    profile = args[0]
    port = args[1].upper()
    print(f"Flash {profile} -> {port}", flush=True)
    flasher = ProMicroFlasher(project_root=ROOT)
    hex_path = flasher.resolve_firmware_path(profile)
    if hex_path is None or not hex_path.exists():
        # Build anstoßen über flash_profile
        begin_flash_session(port)
        try:
            ok, msg = flasher.flash_profile(profile, port)
        finally:
            end_flash_session(port)
        print(msg, flush=True)
        print("RESULT:", "OK" if ok else "FAIL", flush=True)
        return 0 if ok else 2

    begin_flash_session(port)
    try:
        usb_serial = flasher._port_usb_serial(port)
        bl = flasher._enter_bootloader(port)
        ports_now = _ports()
        bl_pid = ports_now.get(bl.upper(), (None, ""))[0] if bl else None
        need_wait = bl.upper() == port.upper() and bl_pid not in {
            0x9203,
            0x9207,
            0x0037,
            0x8037,
        }
        if need_wait and wait_usb:
            bl2 = wait_usb_bootloader(port, usb_serial)
            if not bl2:
                print("RESULT: FAIL", flush=True)
                return 2
            bl = bl2
        elif need_wait:
            print(
                "1200-Baud-Reset hat nicht gegriffen.\n"
                "Nochmal mit: python _flash_one.py "
                f"{profile} {port} --wait-usb\n"
                "und USB kurz ab/an stecken.",
                flush=True,
            )
            print("RESULT: FAIL", flush=True)
            return 2

        print(f"avrdude → {bl}  hex={hex_path.name}", flush=True)
        ok, msg = flasher._flash_with_avrdude(
            Path(hex_path), bl, live_output=True, timeout=30
        )
        if not ok:
            # Ein Kick + Retry
            flasher._kick_stuck_bootloader(bl)
            time.sleep(0.4)
            ok, msg = flasher._flash_with_avrdude(
                Path(hex_path), bl, live_output=True, timeout=30
            )
    finally:
        end_flash_session(port)

    print(msg[-2000:] if len(msg) > 2000 else msg, flush=True)
    print("RESULT:", "OK" if ok else "FAIL", flush=True)
    if ok:
        invalidate_comports_cache()
        time.sleep(3)
        # Port kann wechseln — alle Pro Micros proben
        for attempt in range(8):
            for p in sorted(_ports()):
                try:
                    ident = probe_panel_identity(p, timeout=1.2)
                except Exception:
                    ident = None
                if ident and ident.panel:
                    print(
                        f"IDENT {p}: {ident.panel} SN={ident.hardware_sn} "
                        f"FW={ident.firmware_version}",
                        flush=True,
                    )
                    return 0
            time.sleep(1.0)
        print("IDENT: (keine Antwort — USB kurz ab/an stecken)", flush=True)
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
