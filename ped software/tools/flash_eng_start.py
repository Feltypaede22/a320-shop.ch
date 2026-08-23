"""
flash_eng_start.py — ENG-START Pro Micro flashen (1200-baud-touch → avrdude)

Ablauf:
  1. Scannt alle COM-Ports nach einem Feltypaede-Panel (REQ; → IDENT enthält ENG-START).
  2. Führt 1200-baud-touch aus → Pro Micro bootet in den Bootloader.
  3. Wartet auf den neuen Bootloader-COM-Port.
  4. Startet avrdude und flasht firmware-eng-start/.pio/build/promicro16/firmware.hex.

Aufruf:
  python tools\flash_eng_start.py
  python tools\flash_eng_start.py --port COM5        # COM-Port fest vorgeben
  python tools\flash_eng_start.py --hex pfad\file.hex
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
DEFAULT_HEX = ROOT / "firmware-eng-start" / ".pio" / "build" / "promicro16" / "firmware.hex"

AVRDUDE = r"C:\Users\skytycoon\.platformio\packages\tool-avrdude\avrdude.exe"
AVRDUDE_CONF = r"C:\Users\skytycoon\.platformio\packages\tool-avrdude\avrdude.conf"


def list_ports():
    return [p.device for p in serial.tools.list_ports.comports()]


def probe_eng_start_port(timeout=2.0):
    """Sucht den COM-Port des ENG-START-Panels via REQ;"""
    for port in list_ports():
        try:
            with serial.Serial(port, 115200, timeout=timeout) as s:
                s.dtr = False
                s.write(b"REQ;\n")
                s.flush()
                deadline = time.time() + timeout
                while time.time() < deadline:
                    line = s.readline().decode("ascii", errors="ignore").strip()
                    if "IDENT:" in line.upper() and "ENG-START" in line.upper():
                        print(f"[flash] ENG-START gefunden auf {port}")
                        return port
        except Exception:
            pass
    return None


def touch_1200(port):
    print(f"[flash] 1200-baud-touch auf {port} …")
    try:
        s = serial.Serial(port, 1200)
        s.dtr = False
        time.sleep(0.25)
        s.close()
    except Exception as exc:
        print(f"[flash] Touch-Fehler (ignoriert): {exc}")


def wait_for_bootloader(old_ports, timeout=12.0):
    print("[flash] Warte auf Bootloader-COM-Port …")
    deadline = time.time() + timeout
    while time.time() < deadline:
        time.sleep(0.3)
        new_ports = set(list_ports())
        added = new_ports - old_ports
        for p in added:
            print(f"[flash] Bootloader auf {p}")
            return p
    return None


def run_avrdude(bootloader_port, hex_path):
    cmd = [
        AVRDUDE,
        "-C", AVRDUDE_CONF,
        "-v",
        "-p", "atmega32u4",
        "-c", "avr109",
        "-P", bootloader_port,
        "-b", "57600",
        "-D",
        "-U", f"flash:w:{hex_path}:i",
    ]
    print(f"[flash] avrdude: {' '.join(cmd)}")
    result = subprocess.run(cmd)
    return result.returncode == 0


def main():
    parser = argparse.ArgumentParser(description="ENG-START Pro Micro flashen")
    parser.add_argument("--port", default=None, help="COM-Port (auto-detect wenn leer)")
    parser.add_argument("--hex", default=str(DEFAULT_HEX), help="HEX-Datei")
    args = parser.parse_args()

    hex_path = pathlib.Path(args.hex)
    if not hex_path.exists():
        print(f"[flash] HEX nicht gefunden: {hex_path}")
        print("[flash] Zuerst kompilieren: cd firmware-eng-start && pio run")
        sys.exit(1)

    if args.port:
        fw_port = args.port
        print(f"[flash] COM-Port: {fw_port} (manuell)")
    else:
        fw_port = probe_eng_start_port()
        if not fw_port:
            print("[flash] ENG-START-Panel nicht gefunden — USB prüfen oder --port angeben")
            sys.exit(1)

    old_ports = set(list_ports())
    touch_1200(fw_port)
    time.sleep(0.5)

    boot_port = wait_for_bootloader(old_ports)
    if not boot_port:
        print("[flash] Bootloader-Port nicht gefunden. USB abziehen/einstecken, erneut versuchen.")
        sys.exit(1)

    time.sleep(0.2)
    ok = run_avrdude(boot_port, hex_path)
    if ok:
        print("[flash] ✓ Flash erfolgreich! Panel neu einstecken wenn nötig.")
    else:
        print("[flash] ✗ avrdude Fehler — Log oben prüfen.")
        sys.exit(1)


if __name__ == "__main__":
    main()
