#!/usr/bin/env python3
"""
PC-Testumgebung: Tür-Display lokal (ohne Netzwerk-Scan).

Start:
  1) optional: python test_full_system_coupling.py   # Mock-Shelly
  2) python run_pc_test_environment.py               # Tür-GUI :5005
  3) python direct_msfs_bridge.py                    # MSFS/WASM → UDP
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

# =============================================================================
# Lokaler PC-Test: KEIN mDNS/HTTP Discovery
# =============================================================================
SKIP_NETWORK_SCAN = True

# --- Env vor Config-/Modul-Imports ---
os.environ["DOOR_DISPLAY_HOST"] = "127.0.0.1"
os.environ["DOOR_DISPLAY_PORT"] = "5005"
os.environ.setdefault("DOOR_DISPLAY_UDP", "1")
if SKIP_NETWORK_SCAN:
    os.environ["COCKPIT_SKIP_NETWORK_SCAN"] = "1"

import config
import modules.fenix_udp as fenix_udp
from gui.main_window import MainWindow

logger = logging.getLogger(__name__)

_DEFAULT_PED = Path(r"C:\Users\skytycoon\Desktop\ped software")
PED_SOFTWARE = Path(os.environ.get("PED_SOFTWARE", str(_DEFAULT_PED)))


def _apply_pc_test_config() -> None:
    config.FULLSCREEN_MODE = False
    config.FULLSCREEN = False
    config.HIDE_CURSOR = False

    # Lokal fest verdrahten
    config.SHELLY_IP = "127.0.0.1:8080"
    os.environ["DOOR_DISPLAY_HOST"] = "127.0.0.1"

    config.FENIX_UDP_ENABLED = True
    config.FENIX_UDP_BIND = "0.0.0.0"
    config.FENIX_UDP_PORT = 5005
    config.FENIX_INT_LT_CONTROLS_SHELLY = False

    # Discovery komplett aus
    if SKIP_NETWORK_SCAN:
        config.DISCOVERY_ENABLED = False
        config.DISCOVERY_ON_STARTUP = False
        config.DISCOVERY_HTTP_SCAN = False
        print(
            "[PC-TEST] SKIP_NETWORK_SCAN=True → mDNS/HTTP-Scan deaktiviert",
            flush=True,
        )
    else:
        config.DISCOVERY_ON_STARTUP = False
        config.DISCOVERY_HTTP_SCAN = False

    config.TTS_ENABLED = False
    config.DOOR_SAVER_ENABLED = False

    fenix_udp.SHELLY_IP = "127.0.0.1:8080"
    fenix_udp.SHELLY_ENABLED = True


def _print_guide() -> None:
    print(
        f"""
================================================================
 PC TEST ENVIRONMENT — Tür-Display (lokal)
================================================================
 SKIP_NETWORK_SCAN = {SKIP_NETWORK_SCAN}
 DOOR_DISPLAY_HOST = 127.0.0.1
 FENIX_UDP_PORT    = 5005  (sofort lauschen)
 SHELLY_IP         = 127.0.0.1:8080

 Nächste Schritte:
   Terminal A:  python direct_msfs_bridge.py
                (oder Tasten 0 / 1 / 2 für manuellen UDP-Test)
   Optional:    python test_full_system_coupling.py  (Mock-Shelly)
================================================================
""",
        flush=True,
    )


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    _apply_pc_test_config()
    _print_guide()

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    QApplication.setAttribute(Qt.AA_SynthesizeMouseForUnhandledTouchEvents, True)

    app = QApplication(sys.argv)
    app.setApplicationName("Home Cockpit — PC Coupling Test")
    app.setQuitOnLastWindowClosed(True)

    window = MainWindow()
    window.setWindowTitle("Home Cockpit — PC Local Test (no scan)")
    window.resize(config.WINDOW_WIDTH, config.WINDOW_HEIGHT)
    window.show()

    screen = QGuiApplication.primaryScreen()
    if screen is not None:
        geo = screen.availableGeometry()
        frame = window.frameGeometry()
        frame.moveCenter(geo.center())
        window.move(frame.topLeft())

    QTimer.singleShot(
        200,
        lambda: window.system.append_log(
            "PC-Test: Discovery AUS · UDP :5005 aktiv · warte auf Bridge"
        ),
    )

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
