#!/usr/bin/env python3
"""
Home Cockpit Dashboard – responsiver Einstieg (PC-Monitor & Pi-Touch).

Start (ein Befehl):
    python main.py

Tabs u. a.:
  7 ADDON – ZIP-URL Download in QThread → ~/flusi_downloads
            (PC: python pc_sync.py → MSFS Community)

Bridge-UDP :5005
  - dome_lt
  - packs_on / pack1_on / pack2_on -> Shelly Fan + GUI PACK1/PACK2
  - pack_flow      -> GUI PACK FLOW LO / NORM / HI
  - air_cond_*     -> Log [AIR COND] Cockpit/FWD/AFT Temp Regler %
  - com1 / com1_stby -> FUNK Active/STBY (Grün=exakt, Rot=nah)

Debug:
    Esc      – Vollbild verlassen
    Ctrl+Q  – Beenden
"""

from __future__ import annotations

import logging
import sys
import traceback
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

import config

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
if hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
from gui.main_window import MainWindow
from modules.fenix_control_link import probe_fenix_control
from modules.freq_match import collect_ofp_frequency_list
from modules.lvar_bridge_launcher import (
    should_autostart_bridge,
    start_lvar_bridge,
    stop_lvar_bridge,
)
from modules.msfs_passenger_window import (
    SetupResult,
    setup_passenger_window as _setup_passenger_window_impl,
)
from modules.simbrief import fetch_simbrief_ofp

logger = logging.getLogger(__name__)


def setup_passenger_window() -> SetupResult:
    """
    MSFS Pop-out (Passagier/Wing) finden, auf 2. Display legen, borderless.
    Koordinaten aus config.PASSENGER_WINDOW_*.
    """
    return _setup_passenger_window_impl(
        target_x=int(getattr(config, "PASSENGER_WINDOW_TARGET_X", 1920)),
        target_y=int(getattr(config, "PASSENGER_WINDOW_TARGET_Y", 0)),
        width=int(getattr(config, "PASSENGER_WINDOW_WIDTH", 1920)),
        height=int(getattr(config, "PASSENGER_WINDOW_HEIGHT", 1080)),
        borderless=bool(getattr(config, "PASSENGER_WINDOW_BORDERLESS", True)),
    )


def fetch_simbrief_frequencies(username: str) -> list[str]:
    """
    SimBrief OFP laden und relevante Frequenzen extrahieren
    (Origin/Dest TWR/APP etc. + Enroute/FIR-Lookup).

    API: https://www.simbrief.com/api/xml.fetcher.php?username=...&json=1
    """
    ofp = fetch_simbrief_ofp(username)
    if not ofp.raw_ok:
        print(f"[SIMBRIEF] OFP Fehler: {ofp.message}", flush=True)
        return []
    freqs = collect_ofp_frequency_list(ofp)
    print(
        f"[SIMBRIEF] {ofp.origin}->{ofp.destination}: "
        f"{len(freqs)} Frequenzen fuer COM1-Match",
        flush=True,
    )
    return freqs


def _excepthook(exc_type, exc_value, exc_tb) -> None:
    logger.error(
        "Unbehandelter Fehler:\n%s",
        "".join(traceback.format_exception(exc_type, exc_value, exc_tb)),
    )


def _center_on_screen(window) -> None:
    screen = QGuiApplication.primaryScreen()
    if screen is None:
        return
    geo = screen.availableGeometry()
    frame = window.frameGeometry()
    frame.moveCenter(geo.center())
    window.move(frame.topLeft())


def _print_role_banner() -> None:
    role = str(getattr(config, "ROLE", "pc")).upper()
    hosts = getattr(config, "DOOR_DISPLAY_HOSTS", ("127.0.0.1",))
    if not isinstance(hosts, (list, tuple)):
        hosts = (str(hosts),)
    print("=" * 56, flush=True)
    print(f"[ROLE] {role}  |  Offline-Test={getattr(config, 'OFFLINE_TEST_MODE', False)}", flush=True)
    print(f"[LAN ] Flusi-PC={getattr(config, 'FLUSI_PC_IP', '?')}  Pi={getattr(config, 'PI_DASHBOARD_IP', '?')}", flush=True)
    print(f"[UDP ] Display-Ziele :{getattr(config, 'DOOR_DISPLAY_PORT', 5005)} -> {', '.join(hosts)}", flush=True)
    print(
        f"[CMD ] EINFUNK/Bridge -> {getattr(config, 'BRIDGE_CMD_HOST', '127.0.0.1')}:"
        f"{getattr(config, 'BRIDGE_CMD_PORT', 5006)}",
        flush=True,
    )
    if getattr(config, "IS_RASPBERRY_PI", False):
        print("[HINT] Pi-Modus: Bridge läuft auf dem Flusi-PC, Shelly aktiv", flush=True)
    else:
        print("[HINT] PC-Modus: Bridge optional lokal, GUI auch parallel zum Pi", flush=True)
    print("=" * 56, flush=True)


def _acquire_single_instance() -> object | None:
    """Zweite Instanz sofort beenden — verhindert Restart-Kampf systemd vs Desktop."""
    try:
        from PySide6.QtCore import QLockFile, QDir

        lock_path = QDir.temp().absoluteFilePath("home-cockpit-display.lock")
        lock = QLockFile(lock_path)
        lock.setStaleLockTime(30_000)
        if not lock.tryLock(100):
            print("[LOCK] Home Cockpit laeuft bereits — zweite Instanz beendet.", flush=True)
            return None
        return lock
    except Exception as exc:
        print(f"[LOCK] warn: {exc}", flush=True)
        return True  # weiter ohne Lock


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    sys.excepthook = _excepthook

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    QApplication.setAttribute(Qt.AA_SynthesizeMouseForUnhandledTouchEvents, True)

    app = QApplication(sys.argv)
    app.setApplicationName(config.WINDOW_TITLE)
    app.setQuitOnLastWindowClosed(True)
    app.aboutToQuit.connect(stop_lvar_bridge)

    instance_lock = _acquire_single_instance()
    if instance_lock is None:
        return 0
    # Lock-Objekt am App-Objekt halten (sonst GC → Lock weg)
    app._home_cockpit_lock = instance_lock  # type: ignore[attr-defined]

    _print_role_banner()
    print(
        "[FENIX UDP] Lauscht auf :5005 "
        "(dome_lt / packs_on / air_cond_* / com1)",
        flush=True,
    )

    fenix = probe_fenix_control()
    if fenix.running:
        print(f"[FENIX CONTROL] OFFEN ({fenix.detail})", flush=True)
    else:
        print("[FENIX CONTROL] GESCHLOSSEN", flush=True)

    if getattr(config, "OFFLINE_TEST_MODE", False):
        print(
            "[TEST MODE] Shelly-Requests deaktiviert. UDP :5005 aktiv.",
            flush=True,
        )

    # Optional: Frequenzen schon beim Start cachen (Username aus Config)
    user = str(getattr(config, "SIMBRIEF_USERNAME", "") or "").strip()
    if user and user.lower() not in {"deinusername", "yourusername"}:
        route_freqs: Optional[list[str]] = fetch_simbrief_frequencies(user)
    else:
        route_freqs = None
        print("[SIMBRIEF] Kein Username — OFP spaeter ueber Tab ROUTE laden", flush=True)

    if should_autostart_bridge():
        print("[BRIDGE] Starte WASM-Bridge (DOME/PACKS/COM1)...", flush=True)
        start_lvar_bridge()
    else:
        print("[BRIDGE] Autostart uebersprungen", flush=True)

    screen = QGuiApplication.primaryScreen()
    if screen is not None:
        g = screen.size()
        print(
            f"[DISPLAY] {g.width()}x{g.height()}  compact="
            f"{bool(getattr(config, 'COMPACT_UI', False))}",
            flush=True,
        )

    window = MainWindow()
    if route_freqs is not None:
        window.radio.set_ofp_frequencies(route_freqs)

    fullscreen = bool(
        getattr(config, "FULLSCREEN_MODE", getattr(config, "FULLSCREEN", False))
    )
    if fullscreen:
        QApplication.setOverrideCursor(Qt.BlankCursor)
        window.setCursor(Qt.BlankCursor)
        window.showFullScreen()
    else:
        if screen is not None and getattr(window, "_compact", False):
            window.resize(screen.availableGeometry().size())
        else:
            window.resize(config.WINDOW_WIDTH, config.WINDOW_HEIGHT)
        window.show()
        _center_on_screen(window)

    # MSFS Passagier-Fenster: Retry nach Start (MSFS ggf. noch nicht geladen)
    if getattr(config, "PASSENGER_WINDOW_ENABLED", False):
        print(
            "[PASSENGER VIEW] Auto-Setup aktiv "
            f"→ {config.PASSENGER_WINDOW_TARGET_X},{config.PASSENGER_WINDOW_TARGET_Y} "
            f"{config.PASSENGER_WINDOW_WIDTH}×{config.PASSENGER_WINDOW_HEIGHT}",
            flush=True,
        )
        window.start_passenger_window_watch()

    code = app.exec()
    stop_lvar_bridge()
    return code


if __name__ == "__main__":
    raise SystemExit(main())
