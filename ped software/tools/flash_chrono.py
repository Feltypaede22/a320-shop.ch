"""
flash_chrono.py — Chrono Pro Micro flashen (Feltypaede + MAX7219 Display).

Wichtig: Panel Hub / Suite vorher BEENDEN — sonst ist COM belegt und PIO
nimmt oft den falschen Port (z.B. COM57 = RMP-FO).

Aufruf:
  python tools/flash_chrono.py
  python tools/flash_chrono.py --port COM29
"""

from __future__ import annotations

import argparse
import pathlib
import subprocess
import sys
import time

sys.stdout.reconfigure(line_buffering=True)

ROOT = pathlib.Path(__file__).resolve().parents[1]
FW_DIR = ROOT / "firmware-ecam"
ENV = "promicro16_chrono"
DEFAULT_HEX = FW_DIR / ".pio" / "build" / ENV / "firmware.hex"

AVRDUDE = pathlib.Path.home() / ".platformio" / "packages" / "tool-avrdude" / "avrdude.exe"
AVRDUDE_CONF = AVRDUDE.with_name("avrdude.conf")


def list_ports() -> list[str]:
    import serial.tools.list_ports

    return [p.device for p in serial.tools.list_ports.comports() if p.device]


def probe_chrono_port(timeout: float = 1.6) -> str | None:
    """Sucht Chrono per IDENT / Feltypaede auf bekannten Ports."""
    import serial

    candidates: list[str] = []
    try:
        import json

        pcbs = ROOT / "data" / "pcbs.json"
        if pcbs.is_file():
            data = json.loads(pcbs.read_text(encoding="utf-8"))
            for board in data.get("boards", []):
                if str(board.get("module_name", "")).strip() != "Chrono":
                    continue
                for key in ("serial_port", "last_serial_port"):
                    port = str(board.get(key) or "").strip()
                    if port:
                        candidates.append(port.upper())
    except Exception:
        pass

    live = list_ports()
    ordered = []
    for p in candidates:
        if p in {x.upper() for x in live}:
            ordered.append(next(x for x in live if x.upper() == p))
    for p in live:
        if p not in ordered:
            ordered.append(p)

    for port in ordered:
        try:
            with serial.Serial(port, 115200, timeout=timeout) as ser:
                ser.reset_input_buffer()
                ser.write(b"VER;\nREQ;\n")
                ser.flush()
                deadline = time.time() + timeout
                buf = ""
                while time.time() < deadline:
                    chunk = ser.read(256).decode("ascii", errors="ignore")
                    if chunk:
                        buf += chunk
                    upper = buf.upper()
                    if "IDENT:" in upper and (
                        "CHRONO" in upper or "CHR-" in upper
                    ):
                        print(f"[flash] Chrono gefunden auf {port}")
                        return port
                    # Feltypaede ohne Chrono-Name: COM aus pcbs bevorzugen
                    if (
                        port.upper() in {c.upper() for c in candidates}
                        and "IDENT:" in upper
                        and "FELTYPAEDE" in upper
                    ):
                        print(
                            f"[flash] Feltypaede auf {port} "
                            f"(pcbs Chrono) — nutze diesen Port"
                        )
                        return port
        except Exception as exc:
            print(f"[flash] {port}: {exc}")
    return None


def touch_1200(port: str) -> None:
    import serial

    print(f"[flash] 1200-baud-touch auf {port} …")
    try:
        ser = serial.Serial(port, 1200)
        ser.dtr = False
        time.sleep(0.3)
        ser.close()
    except Exception as exc:
        print(f"[flash] Touch: {exc}")


def wait_bootloader(old: set[str], timeout: float = 14.0) -> str | None:
    print("[flash] Warte auf Bootloader-COM …")
    deadline = time.time() + timeout
    while time.time() < deadline:
        time.sleep(0.25)
        now = set(list_ports())
        added = now - old
        for port in sorted(added):
            print(f"[flash] Neuer Port: {port}")
            return port
        # Manchmal bleibt die Nummer gleich (nur Bootloader-Modus)
        for port in sorted(now):
            if port not in old:
                continue
        if len(now) == len(old) and old:
            # gleicher Port nach Touch — oft Bootloader auf gleichem COM
            pass
    # Fallback: zuletzt bekannter Port erneut versuchen
    return None


def build_hex() -> pathlib.Path:
    print(f"[flash] Baue {ENV} …")
    subprocess.run(
        [sys.executable, "-m", "platformio", "run", "-e", ENV],
        cwd=str(FW_DIR),
        check=True,
    )
    if not DEFAULT_HEX.is_file():
        raise SystemExit(f"HEX fehlt: {DEFAULT_HEX}")
    return DEFAULT_HEX


def run_avrdude(port: str, hex_path: pathlib.Path) -> int:
    if not AVRDUDE.is_file():
        print("[flash] avrdude nicht gefunden — fallback PIO upload")
        return subprocess.call(
            [
                sys.executable,
                "-m",
                "platformio",
                "run",
                "-e",
                ENV,
                "-t",
                "upload",
                "--upload-port",
                port,
            ],
            cwd=str(FW_DIR),
        )
    cmd = [
        str(AVRDUDE),
        "-C",
        str(AVRDUDE_CONF),
        "-v",
        "-patmega32u4",
        "-cavr109",
        f"-P{port}",
        "-b57600",
        "-D",
        f"-Uflash:w:{hex_path}:i",
    ]
    print("[flash]", " ".join(cmd))
    return subprocess.call(cmd)


def main() -> int:
    ap = argparse.ArgumentParser(description="Chrono Pro Micro flashen")
    ap.add_argument("--port", help="App-COM (z.B. COM29), nicht raten lassen")
    ap.add_argument("--hex", type=pathlib.Path, default=None)
    args = ap.parse_args()

    print(
        "[flash] Panel Hub / Suite / Serial Monitor MUSS zu sein "
        "(sonst falscher Port oder Zugriff verweigert).",
        flush=True,
    )

    hex_path = args.hex or build_hex()
    port = (args.port or "").strip()
    if not port:
        port = probe_chrono_port() or ""
    if not port:
        print(
            "[flash] FEHLER: Chrono-Port nicht gefunden.\n"
            "  1) Panel Hub beenden\n"
            "  2) Nur Chrono-USB stecken oder: python tools/flash_chrono.py --port COM29",
            flush=True,
        )
        return 2

    print(f"[flash] App-Port: {port}")
    old = set(list_ports())
    touch_1200(port)
    time.sleep(0.8)
    boot = wait_bootloader(old)
    if not boot:
        # oft gleicher COM nach 1200-Touch
        boot = port
        print(f"[flash] Kein neuer COM — versuche erneut {boot}")
    time.sleep(0.4)
    rc = run_avrdude(boot, hex_path)
    if rc == 0:
        print("[flash] OK — Chrono FW 1.9 (GPIO-Tasten + MAX7219 DP). Panel Hub neu starten.")
    else:
        print(
            f"[flash] FEHLER rc={rc}. RST am Pro Micro 2× kurz tippen "
            f"und sofort erneut mit --port {port}",
            flush=True,
        )
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
