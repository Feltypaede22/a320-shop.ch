#!/usr/bin/env python3
"""
Lokaler PC-Test: Tür-Display + Mock-Shelly + UDP :5005.

Vorher in einem anderen Terminal starten:
    python sim_shelly_server.py

Dann:
    python run_local_test.py
"""

from __future__ import annotations

import logging
import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

import config
import modules.fenix_udp as fenix_udp
from gui.main_window import MainWindow


def _apply_local_overrides() -> None:
    # Fenster-Modus, Maus sichtbar
    config.FULLSCREEN_MODE = False
    config.FULLSCREEN = False
    config.HIDE_CURSOR = False

    # Mock-Shelly
    config.SHELLY_IP = "127.0.0.1:8080"
    config.FENIX_INT_LT_CONTROLS_SHELLY = False  # Steuerung im UDP-Listener

    # Shelly-Modul im Listener
    fenix_udp.SHELLY_IP = "127.0.0.1:8080"
    fenix_udp.SHELLY_ENABLED = True

    # Discovery beim lokalen Test oft laut/langsam
    config.DISCOVERY_ON_STARTUP = False
    config.DISCOVERY_HTTP_SCAN = False

    # TTS optional stumm
    config.TTS_ENABLED = False


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    _apply_local_overrides()

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setApplicationName("Home Cockpit LOCAL TEST")
    app.setQuitOnLastWindowClosed(True)

    window = MainWindow()
    window.resize(config.WINDOW_WIDTH, config.WINDOW_HEIGHT)
    window.show()

    screen = QGuiApplication.primaryScreen()
    if screen is not None:
        geo = screen.availableGeometry()
        frame = window.frameGeometry()
        frame.moveCenter(geo.center())
        window.move(frame.topLeft())

    print("Tür-Display lokal gestartet.", flush=True)
    print("UDP: 127.0.0.1:5005  |  Shelly-Mock: http://127.0.0.1:8080", flush=True)
    print("Tester:  python test_int_lt_gui.py", flush=True)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
