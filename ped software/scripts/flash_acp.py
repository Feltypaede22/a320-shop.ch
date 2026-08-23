"""Captain ACP offline flashen — mit harter Zielpruefung."""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.services.pro_micro_flasher import ProMicroFlasher


def _parse_args(argv: list[str]) -> tuple[str, bool, bool, float, bool]:
    requested = ""
    auto_yes = False
    force = False
    wait_seconds = 0.0
    for arg in argv[1:]:
        if arg in ("--yes", "-y"):
            auto_yes = True
        elif arg in ("--force", "-f"):
            force = True
        elif arg in ("--wait", "-w"):
            wait_seconds = 60.0
        elif arg.startswith("--wait="):
            try:
                wait_seconds = float(arg.split("=", 1)[1])
            except ValueError:
                wait_seconds = 60.0
        elif arg.upper().startswith("COM"):
            requested = arg.strip()
    return requested, auto_yes, wait_seconds > 0, wait_seconds, force


def _wait_for_acp_port(flasher: ProMicroFlasher, wait_seconds: float) -> tuple[str | None, str]:
    deadline = time.time() + max(5.0, wait_seconds)
    attempt = 0
    while time.time() < deadline:
        attempt += 1
        found, mode = flasher.find_port_for_profile("acp")
        if found:
            return found, mode
        if attempt == 1:
            print(
                "Warte auf ACP (Bootloader oder App) — nur ACP per USB einstecken...",
                flush=True,
            )
        time.sleep(1.0)
    return None, "missing"


def main() -> int:
    requested, auto_yes, do_wait, wait_seconds, force = _parse_args(sys.argv)
    if force:
        import os

        os.environ["FCP_ALLOW_FOREIGN_FIRMWARE"] = "1"
    flasher = ProMicroFlasher(ROOT)
    port = requested
    mode = "unknown"

    if not port:
        found, mode = flasher.find_port_for_profile("acp")
        if not found and do_wait:
            found, mode = _wait_for_acp_port(flasher, wait_seconds)
        if not found:
            board = flasher._board_record_for_module("ACP")
            usb_id = board.get("usb_serial") or "?"
            last = board.get("last_serial_port") or "?"
            print(
                "Kein ACP am USB gefunden.\n"
                f"  Erwartete USB-ID: {usb_id}\n"
                f"  Zuletzt: {last}\n"
                "Nur ACP einstecken und erneut starten.\n"
                "Dann z. B.: python scripts/flash_acp.py --wait --yes",
                flush=True,
            )
            return 1
        port = found
        print(f"Nutze {port} (Modus: {mode})", flush=True)
    else:
        _found, mode = flasher.find_pro_micro_port(port)
        if mode == "missing":
            print(f"FEHLER: {port} nicht am USB sichtbar.", flush=True)
            return 1

    if not force:
        ok_target, target_msg = flasher.check_flash_target("acp", port)
        if not ok_target:
            print(f"FEHLER: {target_msg}", flush=True)
            return 1
        board = flasher._board_record_for_module("ACP")
        want_usb = str(board.get("usb_serial") or "").strip().upper()
        if want_usb:
            from app.services.serial_devices import resolve_usb_identity
            from serial.tools import list_ports

            got = ""
            for entry in list_ports.comports():
                if (entry.device or "").strip().upper() == port.strip().upper():
                    got = resolve_usb_identity(
                        entry.hwid or "",
                        (getattr(entry, "serial_number", None) or ""),
                    ).upper()
                    break
            if got != want_usb:
                print(
                    f"FEHLER: Port {port} ist nicht Captain-ACP.\n"
                    f"  erwartet USB {want_usb}, gefunden {got or '?'}\n"
                    "Linkes ACP USB prüfen / neu einstecken.\n"
                    "(FO-ACP nicht flashen — mit --force nur bewusst umgehen)",
                    flush=True,
                )
                return 1

    fw = flasher.firmware_version_for_profile("acp")
    ver = f" v{fw}" if fw else ""
    print(f"Flashe ACP{ver} auf {port}...", flush=True)

    if not auto_yes:
        input("Enter zum Start...")

    ok, msg = flasher.flash_from_source(port, "acp")
    print(msg, flush=True)
    if ok:
        print("\nFERTIG — USB 5 Sekunden abziehen und wieder einstecken.", flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
