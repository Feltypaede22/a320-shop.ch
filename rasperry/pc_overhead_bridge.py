#!/usr/bin/env python3
"""
PC Overhead Bridge (Windows)

  1) USB-Overhead-Panel lesen → Shelly schalten → Status an Pi (UDP)
  2) Optional: Shutdown-Befehle vom Pi empfangen (PC_COMMAND_PORT)
"""

from __future__ import annotations

import logging
import signal
import subprocess
import time

import config
from modules.pc_commands import PcCommandListener
from modules.shelly import ShellyController
from modules.status_sync import send_light_status, send_panel_status
from modules.usb_panel import UsbPanelListener

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("pc_bridge")


def _windows_shutdown() -> None:
    delay = int(getattr(config, "PC_SHUTDOWN_DELAY_S", 30))
    logger.warning("Shutdown angefordert – Windows fährt in %ss herunter", delay)
    try:
        subprocess.Popen(
            ["shutdown", "/s", "/t", str(delay), "/c", "Home Cockpit: COCKPIT OFF"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError as exc:
        logger.error("shutdown fehlgeschlagen: %s", exc)


class OverheadBridge:
    def __init__(self) -> None:
        self.shelly = ShellyController(
            ip=config.SHELLY_IP,
            relay=config.SHELLY_RELAY,
            timeout=config.SHELLY_TIMEOUT_S,
        )
        self.pi_host = getattr(config, "PI_DASHBOARD_IP", "192.168.1.20")
        self.sync_port = int(getattr(config, "STATUS_SYNC_PORT", 37201))
        self._last_light: bool | None = None
        self._cmd_listener: PcCommandListener | None = None

        self.listener = UsbPanelListener(
            on_light_change=self._on_light,
            on_connection_change=self._on_panel,
            backend=getattr(config, "USB_BACKEND", "serial"),
        )

    def start(self) -> None:
        logger.info(
            "Bridge startet | USB=%s | Shelly=%s | Pi-UDP=%s:%s",
            config.USB_SERIAL_PORT,
            config.SHELLY_IP,
            self.pi_host,
            self.sync_port,
        )
        self.listener.start()

        if getattr(config, "PC_SHUTDOWN_ENABLED", False):
            port = int(getattr(config, "PC_COMMAND_PORT", 37203))
            self._cmd_listener = PcCommandListener(
                "0.0.0.0",
                port,
                on_shutdown=_windows_shutdown,
            )
            self._cmd_listener.start()
            logger.info("Shutdown-Listener aktiv auf UDP :%s", port)

    def stop(self) -> None:
        self.listener.stop()
        if self._cmd_listener is not None:
            self._cmd_listener.stop()
            self._cmd_listener.join(timeout=1.0)
        logger.info("Bridge gestoppt")

    def _on_panel(self, connected: bool) -> None:
        logger.info("Overhead Panel: %s", "verbunden" if connected else "getrennt")
        send_panel_status(self.pi_host, self.sync_port, connected, source="bridge")

    def _on_light(self, on: bool) -> None:
        if self._last_light is not None and self._last_light == on:
            return
        self._last_light = on
        action = "ON" if on else "OFF"
        logger.info("Schalter → Licht %s", action)
        ok = self.shelly.turn(on)
        if not ok:
            logger.warning("Shelly-Schaltung fehlgeschlagen")
        send_light_status(self.pi_host, self.sync_port, on, source="panel")


def main() -> int:
    bridge = OverheadBridge()
    bridge.start()
    stop = False

    def _handle_sig(_signum, _frame) -> None:
        nonlocal stop
        stop = True

    signal.signal(signal.SIGINT, _handle_sig)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_sig)

    logger.info("Läuft… (Strg+C zum Beenden)")
    try:
        while not stop:
            time.sleep(0.25)
    finally:
        bridge.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
