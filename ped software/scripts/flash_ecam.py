#!/usr/bin/env python3
"""PED-ECAM-SW offline flashen — ohne PowerShell-Skripte."""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _find_port_info() -> tuple[str, int | None]:
    try:
        from serial.tools import list_ports
    except ImportError:
        return "", None
    from app.services.serial_devices import pro_micro_port_mode

    bootloader_pids = {0x0037, 0x8037, 0x9206}
    app_pids = {0x9205, 0x8036, 0x0036}
    for entry in list_ports.comports():
        vid = getattr(entry, "vid", None)
        pid = getattr(entry, "pid", None)
        port = entry.device or ""
        if not port or vid is None or pid is None:
            continue
        if vid == 0x1B4F and pid in bootloader_pids | app_pids:
            return port, pid
        if vid == 0x2341 and pid in bootloader_pids | app_pids:
            return port, pid
        if pro_micro_port_mode(port, fast=True) == "bootloader":
            return port, pid
    return "", None


def _find_port() -> str:
    port, _pid = _find_port_info()
    return port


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


def _wait_for_replug(timeout: float = 60.0) -> str:
    """Wartet auf USB-Abziehen und sofortiges Wiedererscheinen."""
    print("Schritt 1: USB am ECAM-Panel jetzt ABZIEHEN (10 s warten).", flush=True)
    deadline = time.monotonic() + timeout
    saw_missing = False
    while time.monotonic() < deadline:
        port, _pid = _find_port_info()
        if not port:
            saw_missing = True
            print("Geraet weg - jetzt USB wieder EINSTECKEN!", flush=True)
            break
        time.sleep(0.3)

    if not saw_missing:
        print("HINWEIS: Geraet noch sichtbar - trotzdem auf Einstecken warten.", flush=True)

    plug_deadline = time.monotonic() + 30.0
    from app.services.serial_devices import pro_micro_port_mode

    while time.monotonic() < plug_deadline:
        port, pid = _find_port_info()
        if port:
            mode = pro_micro_port_mode(port, fast=True)
            if mode == "missing":
                mode = "bootloader" if pid in (0x0037, 0x8037, 0x9206) else "application"
            print(f"Geraet da: {port} ({mode}) - starte SOFORT Flash!", flush=True)
            return port
        time.sleep(0.12)
    return ""


def _wait_for_port(preferred: str = "", timeout: float = 20.0) -> str:
    """Wartet auf Pro Micro nach USB-Neustart."""
    deadline = time.monotonic() + max(3.0, timeout)
    preferred = preferred.strip().upper()
    while time.monotonic() < deadline:
        found = _find_port()
        if found:
            return found
        time.sleep(0.4)
    if preferred:
        return preferred
    return ""


def _resolve_port(requested: str) -> tuple[str, str]:
    """Port ermitteln: auto-find, warten oder Fehler."""
    from app.services.pro_micro_flasher import ProMicroFlasher

    flasher = ProMicroFlasher(ROOT)
    requested = requested.strip()

    if requested:
        port, mode = flasher.find_pro_micro_port(requested)
        if mode != "missing":
            return port or requested, mode

        alt = _find_port()
        if alt and alt.upper() != requested.upper():
            port, mode = flasher.find_pro_micro_port(alt)
            print(
                f"HINWEIS: {requested} nicht sichtbar — nutze {port} (Modus: {mode}).",
                flush=True,
            )
            return port or alt, mode

        print(
            f"Warte auf Pro Micro (zuerst {requested}, max. 20 s)...",
            flush=True,
        )
        print("USB einstecken, falls noch abgezogen.", flush=True)
        found = _wait_for_port(requested)
        if found:
            port, mode = flasher.find_pro_micro_port(found)
            if mode != "missing":
                return port or found, mode

        return requested, "missing"

    print("Suche Pro Micro (max. 30 s) — USB einstecken falls abgezogen...", flush=True)
    found = _wait_for_port(timeout=30.0)
    if not found:
        print("Kein Pro Micro gefunden (30 s gewartet).", flush=True)
        print("Pruefen:", flush=True)
        print("  - USB-Kabel am ECAM-Panel eingesteckt?", flush=True)
        print("  - Direkt am PC (nicht Hub)?", flush=True)
        print("  - Fenix Control Panel App geschlossen?", flush=True)
        print("Dann USB 10 s abziehen, einstecken, sofort:", flush=True)
        print("  python scripts\\flash_ecam.py --yes", flush=True)
        return "", "missing"

    port, mode = flasher.find_pro_micro_port(found)
    return port or found, mode


def main() -> int:
    replug = "--replug" in sys.argv
    requested = ""
    for arg in sys.argv[1:]:
        if arg in ("--yes", "-y", "--replug"):
            continue
        requested = arg.strip()
        break

    if _fenix_app_running():
        print(
            "WARNUNG: Fenix Control Panel App laeuft noch - COM-Port blockiert!",
            flush=True,
        )
        print("Bitte App schliessen, dann erneut starten.", flush=True)
        return 1

    if replug:
        from app.services.pro_micro_flasher import ProMicroFlasher

        flasher = ProMicroFlasher(ROOT)
        hex_path = flasher.resolve_firmware_path("ecam")
        if not hex_path or not hex_path.exists():
            print("FEHLER: PED-ECAM-SW.hex nicht gefunden.", flush=True)
            return 1

        port = _wait_for_replug()
        if not port:
            print("Kein Pro Micro nach USB-Neustart gefunden.", flush=True)
            return 1
        _port, mode = flasher.find_pro_micro_port(port)
        port = _port or port

        ok_target, target_msg = flasher.check_flash_target("ecam", port)
        if not ok_target:
            print(f"FEHLER: {target_msg}", flush=True)
            return 1

        fw = flasher.firmware_version_for_profile("ecam")
        ver = f" v{fw}" if fw else ""
        print(f"Flashe PED-ECAM-SW{ver} auf {port} (Modus: {mode})...", flush=True)
        print(f"HEX: {hex_path}", flush=True)
        print("\n=== PlatformIO Upload (Schnellmodus) ===", flush=True)
        ok, message = flasher.flash_profile("ecam", port)
        print("\n=== Ergebnis ===", flush=True)
        print(message, flush=True)
        if ok:
            print(
                "\nFERTIG - USB-Kabel 5 Sekunden abziehen und wieder einstecken.",
                flush=True,
            )
        return 0 if ok else 1

    port, mode = _resolve_port(requested)
    if not port:
        return 1
    if mode == "missing":
        print(
            f"\nFEHLER: Pro Micro auf {port} nicht erreichbar.\n"
            "1) App schliessen\n"
            "2) USB 10 s abziehen\n"
            "3) Wieder einstecken\n"
            "4) Sofort erneut: python scripts\\flash_ecam.py --yes",
            flush=True,
        )
        return 1

    from app.services.pro_micro_flasher import ProMicroFlasher

    flasher = ProMicroFlasher(ROOT)
    ok_target, target_msg = flasher.check_flash_target("ecam", port)
    if not ok_target:
        print(f"FEHLER: {target_msg}", flush=True)
        return 1

    fw = flasher.firmware_version_for_profile("ecam")
    ver = f" v{fw}" if fw else ""

    print(f"Flashe PED-ECAM-SW{ver} auf {port} (Modus: {mode})...", flush=True)
    print("Hinweis: Fenix Control Panel App muss geschlossen sein!", flush=True)

    if mode == "bootloader" and not replug:
        print(
            "\nBootloader erkannt - PlatformIO macht 1200bps-Reset automatisch.",
            flush=True,
        )

    if "--yes" not in sys.argv and "-y" not in sys.argv:
        input("Enter zum Start...")

    print("\n=== PlatformIO Upload ===", flush=True)
    ok, message = flasher.flash_profile("ecam", port)
    print("\n=== Ergebnis ===", flush=True)
    print(message, flush=True)
    if ok:
        print(
            "\nFERTIG - USB-Kabel 5 Sekunden abziehen und wieder einstecken.",
            flush=True,
        )
        print("Dann App starten und „Aktualisieren“ im Flash-Tab.", flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
