"""RMP First Officer (rechts) offline flashen — gleiche Firmware wie Captain RMP."""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.services.pro_micro_flasher import ProMicroFlasher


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
        elif arg.upper().startswith("COM"):
            requested = arg.strip()
    return requested, auto_yes, wait_seconds > 0, wait_seconds


def _wait_for_rmp_fo_port(flasher: ProMicroFlasher, wait_seconds: float) -> tuple[str | None, str]:
    deadline = time.time() + max(5.0, wait_seconds)
    attempt = 0
    while time.time() < deadline:
        attempt += 1
        found, mode = flasher.find_port_for_profile("rmp_fo")
        if found:
            return found, mode
        boot_ports = flasher.list_bootloader_ports()
        if len(boot_ports) == 1:
            print(
                f"Bootloader gefunden: {boot_ports[0]} (noch nicht Fenix-zugeordnet)",
                flush=True,
            )
            return boot_ports[0], "bootloader"
        if attempt == 1:
            print(
                "Warte auf RMP First Officer (Bootloader oder App) — "
                "nur FO-RMP per USB einstecken, Fenix App schliessen...",
                flush=True,
            )
        elif attempt % 5 == 0 and boot_ports:
            print(f"  Bootloader sichtbar: {', '.join(boot_ports)}", flush=True)
        time.sleep(1.0)
    return None, "missing"


def _diagnose_usb() -> None:
    try:
        from serial.tools import list_ports
    except ImportError:
        return
    rows = []
    for entry in list_ports.comports():
        vid = getattr(entry, "vid", None)
        pid = getattr(entry, "pid", None)
        if vid in (0x2341, 0x1B4F) or pid in (0x9205, 0x9206, 0x8036, 0x8037):
            rows.append(
                f"  {entry.device}: {entry.description} "
                f"VID={hex(vid or 0)} PID={hex(pid or 0)}"
            )
    if rows:
        print("Sichtbare Arduino/Pro-Micro-Ports:", flush=True)
        print("\n".join(rows), flush=True)
    else:
        print(
            "Kein Arduino/Pro Micro am USB - Geraete-Manager pruefen:\n"
            "  - Pro Micro: doppel Reset = Bootloader (COM mit PID 9206/8037)\n"
            "  - Anderes USB-Kabel / direkt am PC (kein Hub)\n"
            "  - Arduino IDE / Fenix App schliessen",
            flush=True,
        )


def main() -> int:
    requested, auto_yes, do_wait, wait_seconds = _parse_args(sys.argv)
    flasher = ProMicroFlasher(ROOT)
    port = requested
    mode = "unknown"

    if not port:
        found, mode = flasher.find_port_for_profile("rmp_fo")
        if not found:
            boot_ports = flasher.list_bootloader_ports()
            if len(boot_ports) == 1:
                found, mode = boot_ports[0], "bootloader"
        if not found and do_wait:
            found, mode = _wait_for_rmp_fo_port(flasher, wait_seconds)
        if not found:
            board = flasher._board_record_for_module("RMP-FO")
            usb_id = board.get("usb_serial") or "?"
            last = board.get("last_serial_port") or "?"
            print(
                "Kein RMP First Officer am USB gefunden.\n"
                f"  Erwartete USB-ID: {usb_id}\n"
                f"  Zuletzt: {last}\n",
                flush=True,
            )
            _diagnose_usb()
            print(
                "\nNur FO-RMP einstecken, Fenix App schliessen, dann:\n"
                "  python scripts/flash_rmp_fo.py --wait --yes",
                flush=True,
            )
            return 1
        port = found
        print(f"Nutze {port} (Modus: {mode})", flush=True)
    else:
        _found, mode = flasher.find_pro_micro_port(port)
        if mode == "missing":
            print(f"FEHLER: {port} nicht am USB sichtbar.", flush=True)
            _diagnose_usb()
            return 1

    if mode == "bootloader":
        print("Bootloader erkannt — flashe direkt.", flush=True)

    ok_target, target_msg = flasher.check_flash_target("rmp_fo", port)
    if not ok_target:
        print(f"FEHLER: {target_msg}", flush=True)
        return 1

    fw = flasher.firmware_version_for_profile("rmp_fo")
    ver = f" v{fw}" if fw else ""
    print(f"Flashe RMP First Officer rechts{ver} auf {port}...", flush=True)

    if not auto_yes:
        input("Enter zum Start...")

    ok, msg = flasher.flash_from_source(port, "rmp_fo")
    print(msg, flush=True)
    if ok:
        print("\nFERTIG — USB 5 Sekunden abziehen und wieder einstecken.", flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
