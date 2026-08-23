#!/usr/bin/env python3
"""
MSFS → Raspberry Pi Telemetrie-Bridge (Hintergrunddienst).

- Wartet leise, bis Microsoft Flight Simulator läuft
- Verbindet/trennt SimConnect automatisch (Smart Reconnect)
- Sendet UDP an PI_DASHBOARD_IP:FLIGHT_UDP_PORT
- Kein Absturz bei Offline / Sim-Neustart

Lautlos starten (kein CMD-Fenster):
    wscript.exe start_hidden.vbs
oder:
    pythonw.exe pc_msfs_telemetry.py
"""

from __future__ import annotations

import logging
import signal
import sys
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

import config
from modules.flight_udp import send_flight_udp
from modules.msfs_simconnect import MsfsSimConnectReader, is_msfs_running

ROOT = Path(__file__).resolve().parent
LOG_DIR = ROOT / "logs"
LOG_FILE = LOG_DIR / "msfs_telemetry.log"

# Wartezeiten
WAIT_FOR_MSFS_S = float(getattr(config, "MSFS_WAIT_INTERVAL_S", 3.0))
PUBLISH_INTERVAL_S = float(getattr(config, "FLIGHT_PUBLISH_INTERVAL_S", 0.2))
RECONNECT_PAUSE_S = float(getattr(config, "MSFS_RECONNECT_PAUSE_S", 2.0))


def _setup_logging() -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = [
        RotatingFileHandler(
            LOG_FILE,
            maxBytes=1_000_000,
            backupCount=3,
            encoding="utf-8",
        )
    ]
    # Nur loggen auf Konsole, wenn wirklich ein Terminal hängt (nicht pythonw)
    if sys.stdout is not None and sys.stdout.isatty():
        handlers.append(logging.StreamHandler(sys.stdout))

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=handlers,
        force=True,
    )


logger = logging.getLogger("msfs_telemetry")


def main() -> int:
    _setup_logging()

    hosts = tuple(
        getattr(config, "FLIGHT_UDP_HOSTS", None)
        or (getattr(config, "PI_DASHBOARD_IP", "192.168.1.118"),)
    )
    port = int(getattr(config, "FLIGHT_UDP_PORT", 37202))
    reader = MsfsSimConnectReader()
    stop = False
    idle_announced = False

    def _stop(_signum=None, _frame=None) -> None:
        nonlocal stop
        stop = True

    try:
        signal.signal(signal.SIGINT, _stop)
        signal.signal(signal.SIGTERM, _stop)
    except (ValueError, OSError):
        pass  # pythonw / nicht-Hauptthread

    logger.info(
        "MSFS-Telemetrie gestartet → %s:%s (Log: %s)",
        ",".join(hosts),
        port,
        LOG_FILE,
    )

    while not stop:
        try:
            if not is_msfs_running():
                if reader.connected:
                    reader.close()
                if not idle_announced:
                    logger.info("MSFS nicht aktiv – warte im Hintergrund…")
                    idle_announced = True
                time.sleep(WAIT_FOR_MSFS_S)
                continue

            idle_announced = False
            data = reader.read()
            if data is not None and data.connected:
                for host in hosts:
                    send_flight_udp(host, port, data)
                time.sleep(PUBLISH_INTERVAL_S)
            else:
                # MSFS läuft, SimConnect noch nicht bereit
                time.sleep(RECONNECT_PAUSE_S)

        except Exception:  # noqa: BLE001 – Dienst darf nie sterben
            logger.exception("Unerwarteter Fehler – Reconnect in %.1fs", RECONNECT_PAUSE_S)
            try:
                reader.close()
            except Exception:  # noqa: BLE001
                pass
            time.sleep(RECONNECT_PAUSE_S)

    try:
        reader.close()
    except Exception:  # noqa: BLE001
        pass
    logger.info("MSFS-Telemetrie beendet")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
