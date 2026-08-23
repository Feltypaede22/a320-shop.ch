"""
MSFS-Watcher: Startet Fenix Connect automatisch wenn FlightSimulator.exe läuft.
Starte dieses Script beim Windows-Login (Autostart) anstatt main.py direkt.

Verwendung:
    python start_with_msfs.py

Oder als .bat Datei im Autostart-Ordner:
    %APPDATA%\\Microsoft\\Windows\\Start Menu\\Programs\\Startup\\fenix_connect_watcher.bat
    Inhalt: pythonw "C:\\\\Pfad\\\\zum\\\\start_with_msfs.py"
"""
from __future__ import annotations

import subprocess
import sys
import time
import os
from pathlib import Path

MSFS_EXE_NAMES = (
    "FlightSimulator.exe",
    "FlightSimulator2024.exe",
    "FlightSimulator2020.exe",
    "fs2020.exe",
)
POLL_INTERVAL_S = 3.0
APP_DIR = Path(__file__).parent
MAIN_PY = APP_DIR / "skypanel.py"
PYTHON = sys.executable

_app_proc: subprocess.Popen | None = None


def _msfs_running() -> bool:
    try:
        import psutil
        for proc in psutil.process_iter(["name"]):
            if proc.info["name"] in MSFS_EXE_NAMES:
                return True
        return False
    except ImportError:
        pass
    try:
        out = subprocess.check_output(
            ["tasklist", "/FI", "IMAGENAME eq FlightSimulator.exe", "/NH"],
            text=True, creationflags=subprocess.CREATE_NO_WINDOW,
        )
        return "FlightSimulator.exe" in out
    except Exception:
        return False


def _app_alive() -> bool:
    global _app_proc
    if _app_proc is None:
        return False
    return _app_proc.poll() is None


def main() -> None:
    global _app_proc
    print("MSFS-Watcher gestartet — warte auf FlightSimulator.exe …")
    was_running = False

    while True:
        running = _msfs_running()

        if running and not was_running:
            # MSFS gerade gestartet → Fenix Connect starten
            if not _app_alive():
                print("MSFS erkannt → starte Fenix Connect …")
                _app_proc = subprocess.Popen(
                    [PYTHON, str(MAIN_PY)],
                    cwd=str(APP_DIR),
                )
            was_running = True

        elif not running and was_running:
            # MSFS beendet → Fenix Connect beenden (falls noch läuft)
            if _app_alive() and _app_proc is not None:
                print("MSFS beendet → schließe Fenix Connect …")
                _app_proc.terminate()
                try:
                    _app_proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    _app_proc.kill()
            was_running = False

        time.sleep(POLL_INTERVAL_S)


if __name__ == "__main__":
    main()
