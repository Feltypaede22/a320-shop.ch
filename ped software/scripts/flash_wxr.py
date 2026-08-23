#!/usr/bin/env python3
"""PED-WXR offline flashen — erkennt auch Bootloader (VID 1B4F:9206)."""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _fenix_app_running() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import subprocess

        result = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "(Get-CimInstance Win32_Process | "
                "Where-Object { $_.CommandLine -match 'Neuer Ordner\\\\main\\.py' }).Count",
            ],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
        return result.stdout.strip().isdigit() and int(result.stdout.strip()) > 0
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return False


def _parse_args(argv: list[str]) -> tuple[str, bool, bool, float]:
    requested = ""
    auto_yes = False
    wait_seconds = 0.0
    for arg in argv[1:]:
        if arg in ("--yes", "-y"):
            auto_yes = True
        elif arg in ("--wait", "-w"):
            wait_seconds = 60.0
        elif arg.startswith("--wait="):
            try:
                wait_seconds = float(arg.split("=", 1)[1])
            except ValueError:
                wait_seconds = 60.0
        elif arg.startswith("COM") or arg.startswith("com"):
            requested = arg.strip()
    return requested, auto_yes, wait_seconds > 0, wait_seconds


def _wait_for_wxr_port(flasher, wait_seconds: float) -> tuple[str | None, str]:
    deadline = time.time() + max(5.0, wait_seconds)
    attempt = 0
    while time.time() < deadline:
        attempt += 1
        found, mode = flasher.find_port_for_profile("wxr")
        if found:
            return found, mode
        if attempt == 1:
            print(
                "Warte auf PED-WXR (Bootloader oder App) — "
                "nur WXR per USB einstecken…",
                flush=True,
            )
        time.sleep(1.0)
    return None, "missing"


def main() -> int:
    requested, auto_yes, do_wait, wait_seconds = _parse_args(sys.argv)

    if _fenix_app_running():
        print(
            "WARNUNG: Fenix Control Panel laeuft noch — COM-Port blockiert!",
            flush=True,
        )
        print("Bitte App schliessen, dann erneut starten.", flush=True)
        return 1

    from app.services.pro_micro_flasher import ProMicroFlasher

    flasher = ProMicroFlasher(ROOT)
    port = requested
    mode = "unknown"

    if not port:
        found, mode = flasher.find_port_for_profile("wxr")
        if not found and do_wait:
            found, mode = _wait_for_wxr_port(flasher, wait_seconds)
        if not found:
            board = flasher._board_record_for_module("PED-WXR")
            usb_id = board.get("usb_serial") or "?"
            last = board.get("last_serial_port") or "?"
            print(
                "Kein PED-WXR am USB gefunden.\n"
                f"  Erwartete USB-ID: {usb_id}\n"
                f"  Zuletzt: {last}\n"
                "Im Bootloader: nur WXR einstecken (RMP/ACP abziehen), "
                "5 s warten.\n"
                "Dann: python scripts/flash_wxr.py --wait --yes\n"
                "Oder direkt: python scripts/flash_wxr.py COM24 --yes",
                flush=True,
            )
            return 1
        port = found
        print(f"Nutze {port} (Modus: {mode})", flush=True)
    else:
        _found, mode = flasher.find_pro_micro_port(port)
        if mode == "missing":
            try:
                from serial.tools import list_ports

                for entry in list_ports.comports():
                    if (entry.device or "").strip().upper() != port.strip().upper():
                        continue
                    pid = getattr(entry, "pid", None)
                    if pid == 0x9206:
                        mode = "bootloader"
                    elif getattr(entry, "vid", None) in (0x2341, 0x1B4F):
                        mode = "application"
                    break
                else:
                    alt, alt_mode = flasher.find_port_for_profile("wxr")
                    if alt:
                        port = alt
                        mode = alt_mode
                        print(
                            f"{requested} nicht sichtbar — nutze {port} (Modus: {mode})",
                            flush=True,
                        )
                    else:
                        print(f"FEHLER: {port} nicht am USB sichtbar.", flush=True)
                        return 1
            except ImportError:
                print(f"FEHLER: {port} nicht am USB sichtbar.", flush=True)
                return 1

    if mode == "bootloader":
        print(
            "Bootloader erkannt — flashe direkt (kein Reset noetig).",
            flush=True,
        )

    ok_target, target_msg = flasher.check_flash_target("wxr", port)
    if not ok_target:
        print(f"FEHLER: {target_msg}", flush=True)
        return 1

    fw = flasher.firmware_version_for_profile("wxr")
    ver = f" v{fw}" if fw else ""
    print(f"Flashe PED-WXR{ver} auf {port}...", flush=True)

    if not auto_yes:
        input("Enter zum Start...")

    ok, message = flasher.flash_profile("wxr", port)
    print(message, flush=True)
    if ok:
        print(
            "\nFERTIG — USB 5 Sekunden abziehen und wieder einstecken.",
            flush=True,
        )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
