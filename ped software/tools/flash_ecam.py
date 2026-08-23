"""
flash_ecam.py — PED-ECAM-SW Pro Micro flashen (1200-baud-touch oder direkt im Bootloader)

Ablauf:
  1. Sucht ECAM im App-Modus (REQ; → IDENT enthält ECAM).
     Falls gefunden: 1200-baud-touch → Bootloader.
  2. Falls ECAM bereits im Bootloader: direkt auf aktuellen COM-Port flashen.
  3. Startet avrdude mit firmware-ecam/.pio/build/promicro16/firmware.hex.

Aufruf:
  python tools\\flash_ecam.py
  python tools\\flash_ecam.py --port COM8         # Bootloader-Port direkt angeben
  python tools\\flash_ecam.py --hex pfad\\file.hex
"""

import sys
import time
import subprocess
import argparse
import pathlib
import serial
import serial.tools.list_ports

sys.stdout.reconfigure(line_buffering=True)

ROOT = pathlib.Path(__file__).parent.parent
DEFAULT_HEX = ROOT / "firmware-ecam" / ".pio" / "build" / "promicro16" / "firmware.hex"
FALLBACK_HEX = ROOT / "firmware-ecam" / "PED-ECAM-SW.hex"

AVRDUDE = r"C:\Users\skytycoon\.platformio\packages\tool-avrdude\avrdude.exe"
AVRDUDE_CONF = r"C:\Users\skytycoon\.platformio\packages\tool-avrdude\avrdude.conf"


def list_ports():
    return {p.device for p in serial.tools.list_ports.comports()}


def probe_ecam_port(timeout=2.0):
    """Sucht den COM-Port des ECAM-Panels via REQ; — gibt None zurück wenn im Bootloader."""
    for port in sorted(list_ports()):
        try:
            with serial.Serial(port, 115200, timeout=timeout) as s:
                s.dtr = False
                s.write(b"REQ;\n")
                s.flush()
                deadline = time.time() + timeout
                while time.time() < deadline:
                    line = s.readline().decode("ascii", errors="ignore").strip()
                    if "IDENT:" in line.upper() and ("ECAM" in line.upper() or "PED-ECAM" in line.upper()):
                        print(f"[flash] ECAM gefunden (App-Modus) auf {port}")
                        return port
        except Exception:
            pass
    return None


def touch_1200(port):
    """1200-baud-touch: Pro Micro springt in Bootloader."""
    print(f"[flash] 1200-baud-touch auf {port} …")
    try:
        s = serial.Serial(port, 1200)
        s.dtr = False
        time.sleep(0.25)
        s.close()
    except Exception as exc:
        print(f"[flash] Touch-Fehler (ignoriert): {exc}")


def wait_for_bootloader(old_ports, timeout=14.0):
    """Wartet bis ein neuer COM-Port auftaucht (= Bootloader)."""
    print("[flash] Warte auf Bootloader-COM-Port …")
    deadline = time.time() + timeout
    while time.time() < deadline:
        time.sleep(0.3)
        new_ports = list_ports()
        added = new_ports - old_ports
        for p in sorted(added):
            print(f"[flash] Bootloader-Port erkannt: {p}")
            return p
    return None


def run_avrdude(boot_port, hex_path):
    cmd = [
        AVRDUDE,
        "-C", AVRDUDE_CONF,
        "-v",
        "-p", "atmega32u4",
        "-c", "avr109",
        "-P", boot_port,
        "-b", "57600",
        "-D",
        "-U", f"flash:w:{hex_path}:i",
    ]
    print(f"[flash] avrdude: {' '.join(str(x) for x in cmd)}")
    result = subprocess.run(cmd)
    return result.returncode == 0


def main():
    parser = argparse.ArgumentParser(description="PED-ECAM-SW Pro Micro flashen")
    parser.add_argument("--port", default=None,
                        help="Bootloader-COM-Port direkt angeben (überspringt Auto-Erkennung)")
    parser.add_argument("--hex", default=None, help="HEX-Datei (Standard: pio build output)")
    args = parser.parse_args()

    # HEX-Datei bestimmen
    if args.hex:
        hex_path = pathlib.Path(args.hex)
    elif DEFAULT_HEX.exists():
        hex_path = DEFAULT_HEX
    elif FALLBACK_HEX.exists():
        hex_path = FALLBACK_HEX
        print(f"[flash] Verwende Fallback-HEX: {hex_path}")
    else:
        print(f"[flash] Keine HEX-Datei gefunden:")
        print(f"        {DEFAULT_HEX}")
        print(f"        {FALLBACK_HEX}")
        print("[flash] Kompilieren: cd firmware-ecam && pio run")
        sys.exit(1)

    if not hex_path.exists():
        print(f"[flash] HEX nicht gefunden: {hex_path}")
        sys.exit(1)

    print(f"[flash] HEX: {hex_path}")

    # --- Fall 1: Port direkt angegeben (ECAM bereits im Bootloader) ---
    if args.port:
        boot_port = args.port
        print(f"[flash] Bootloader-Port (manuell): {boot_port}")
        ok = run_avrdude(boot_port, hex_path)
        sys.exit(0 if ok else 1)

    # --- Fall 2: Auto-Erkennung ---
    old_ports = list_ports()

    # Zuerst: ECAM im App-Modus suchen
    app_port = probe_ecam_port()
    if app_port:
        old_ports = list_ports()
        touch_1200(app_port)
        time.sleep(0.5)
        boot_port = wait_for_bootloader(old_ports)
        if not boot_port:
            print("[flash] Kein Bootloader-Port erschienen.")
            print("[flash] USB abziehen/einstecken und --port COM? angeben.")
            sys.exit(1)
    else:
        # ECAM nicht im App-Modus → wahrscheinlich bereits im Bootloader
        print("[flash] ECAM nicht im App-Modus gefunden — suche Bootloader-Port …")
        print("[flash] (Falls ECAM neu einstecken: jetzt einstecken!)")
        boot_port = wait_for_bootloader(old_ports, timeout=16.0)
        if not boot_port:
            # Letzter Versuch: alle vorhandenen Ports probieren
            all_ports = sorted(list_ports())
            print(f"[flash] Kein neuer Port erkannt. Verfügbare Ports: {all_ports}")
            print("[flash] Starte mit --port COM? und dem richtigen Port erneut.")
            sys.exit(1)

    time.sleep(0.2)
    ok = run_avrdude(boot_port, hex_path)
    if ok:
        print("[flash] ✓ ECAM-Flash erfolgreich! Panel einstecken lassen.")
    else:
        print("[flash] ✗ avrdude fehlgeschlagen — Log oben prüfen.")
        sys.exit(1)


if __name__ == "__main__":
    main()
