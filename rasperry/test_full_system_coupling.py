#!/usr/bin/env python3
"""
Full-System Coupling Test (ohne / mit Flusi).

Komponenten in DIESEM Prozess:
  1) Mock-Shelly HTTP  →  http://127.0.0.1:8080/rpc/Switch.Set
  2) Fenix-Event-Generator (UDP → 127.0.0.1:5005) wie DoorDisplayUdpDispatcher
  3) Optional: UDP-Monitor (mitlesen der von uns gesendeten Pakete)

Das Tür-Display muss separat laufen (Port 5005 binden):
  python run_pc_test_environment.py

Usage:
  python test_full_system_coupling.py
"""

from __future__ import annotations

import json
import os
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

# ---------------------------------------------------------------------------
# Ziele (identisch zu DoorDisplayUdpDispatcher / fenix_udp)
# ---------------------------------------------------------------------------
DOOR_HOST = os.environ.get("DOOR_DISPLAY_HOST", "127.0.0.1")
DOOR_PORT = int(os.environ.get("DOOR_DISPLAY_PORT", "5005"))
SHELLY_HOST = "127.0.0.1"
SHELLY_PORT = 8080

LVAR_INT_LT = "L:A320_Neo_Interior_INT_LT"


# ========================= Mock Shelly =====================================
class ShellyMockHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args) -> None:
        return

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/")
        qs = parse_qs(parsed.query)

        if path.endswith("/rpc/Switch.Set"):
            on_raw = (qs.get("on") or ["false"])[0].lower()
            turn_on = on_raw in ("1", "true", "on", "yes")
            if turn_on:
                msg = "[MOCK SHELLY] LAMPEN EINGESCHALTET (ON)"
            else:
                msg = "[MOCK SHELLY] LAMPEN AUSGESCHALTET (OFF)"
            print(msg, flush=True)
            if hasattr(self.server, "ui_log"):
                self.server.ui_log(msg)  # type: ignore[attr-defined]
            body = b'{"was_on":false,"source":"mock-coupling"}'
            self._json(200, body)
            return

        if path.endswith("/rpc/Switch.GetStatus"):
            self._json(200, b'{"id":0,"output":false,"source":"mock"}')
            return

        self._json(404, b'{"error":"not found"}')

    def _json(self, code: int, body: bytes) -> None:
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def start_shelly_mock(ui_log) -> HTTPServer:
    server = HTTPServer((SHELLY_HOST, SHELLY_PORT), ShellyMockHandler)
    server.ui_log = ui_log  # type: ignore[attr-defined]
    thread = threading.Thread(target=server.serve_forever, name="MockShelly", daemon=True)
    thread.start()
    return server


# ========================= UDP Sender (Fenix Control Sim) ==================
def send_fenix_udp(payload: dict[str, Any], log) -> None:
    """Fire-and-Forget wie DoorDisplayUdpDispatcher."""
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setblocking(False)
    try:
        sock.sendto(raw, (DOOR_HOST, DOOR_PORT))
        line = f"[UDP → {DOOR_HOST}:{DOOR_PORT}] {payload}"
        print(line, flush=True)
        log(line)
    except OSError as exc:
        log(f"[UDP ERROR] {exc}")
    finally:
        try:
            sock.close()
        except OSError:
            pass


def payload_int_lt(value: int) -> dict[str, Any]:
    value = max(0, min(2, int(value)))
    status = {0: "OPEN", 1: "BOARDING", 2: "FLIGHT_IN_PROGRESS"}[value]
    reason = {0: "COLD_DARK", 1: "INT_LT_DIM", 2: "INT_LT_BRT"}[value]
    return {
        "lvar": LVAR_INT_LT,
        "value": value,
        "int_lt": value,
        "beacon": False,
        "engines": False,
        "seatbelts": False,
        "status": status,
        "reason": reason,
    }


# ========================= GUI =============================================
class CouplingWindow(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Full System Coupling — Fenix ↔ Door Display")
        self.resize(560, 520)

        root = QVBoxLayout(self)
        head = QLabel(
            f"Mock-Shelly: http://{SHELLY_HOST}:{SHELLY_PORT}\n"
            f"UDP Ziel (Tür-Display / FenixUDPListener): {DOOR_HOST}:{DOOR_PORT}\n"
            f"L-Var: {LVAR_INT_LT}"
        )
        head.setWordWrap(True)
        root.addWidget(head)

        self.log = QTextEdit()
        self.log.setReadOnly(True)
        root.addWidget(self.log, 1)

        row = QHBoxLayout()
        specs = [
            ("INT LT 0 OFF\nCold & Dark", payload_int_lt(0)),
            ("INT LT 1 DIM\nBoarding", payload_int_lt(1)),
            ("INT LT 2 BRT\nFlight", payload_int_lt(2)),
            (
                "BEACON + ENGINES\nDND Override",
                {
                    "beacon": True,
                    "engines": True,
                    "int_lt": 1,
                    "lvar": LVAR_INT_LT,
                    "value": 1,
                    "status": "DO_NOT_DISTURB",
                    "reason": "ENGINES RUNNING",
                },
            ),
        ]
        for label, payload in specs:
            btn = QPushButton(label)
            btn.setMinimumHeight(72)
            btn.clicked.connect(lambda _=False, p=payload: send_fenix_udp(p, self.append))
            row.addWidget(btn)
        root.addLayout(row)

        extras = QHBoxLayout()
        btn_seat = QPushButton("SEATBELTS ON")
        btn_seat.clicked.connect(
            lambda: send_fenix_udp(
                {
                    "seatbelts": True,
                    "beacon": False,
                    "engines": False,
                    "int_lt": 1,
                    "status": "DO_NOT_DISTURB",
                    "reason": "SEATBELTS ON",
                },
                self.append,
            )
        )
        btn_clear = QPushButton("RESET → OFF")
        btn_clear.clicked.connect(lambda: send_fenix_udp(payload_int_lt(0), self.append))
        extras.addWidget(btn_seat)
        extras.addWidget(btn_clear)
        root.addLayout(extras)

        self.append("=== Full System Coupling bereit ===")
        self.append("1) Dieses Fenster offen lassen (Mock-Shelly + Event-Generator).")
        self.append("2) Zweites Terminal:  python run_pc_test_environment.py")
        self.append("3) Hier INT LT / Beacon klicken → Banner + Shelly-Log beobachten.")
        self.append("")

        try:
            self._http = start_shelly_mock(self.append)
            self.append(f"Mock-Shelly gestartet auf :{SHELLY_PORT}")
        except OSError as exc:
            self._http = None
            self.append(f"Mock-Shelly Port belegt? ({exc}) — sim_shelly_server.py ggf. beenden")

    def append(self, text: str) -> None:
        self.log.append(text)

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._http is not None:
            try:
                self._http.shutdown()
            except Exception:  # noqa: BLE001
                pass
        event.accept()


def print_guide() -> None:
    print(
        """
================================================================
 FULL SYSTEM COUPLING — Startreihenfolge
================================================================
 Terminal A (dieses Skript):
   python test_full_system_coupling.py
   → Mock-Shelly :8080 + Event-Buttons (simuliert Fenix Control UDP)

 Terminal B (Tür-Display):
   python run_pc_test_environment.py
   → GUI-Fenster, FenixUDPListener :5005, Shelly → 127.0.0.1:8080

 Optional Terminal C (echtes Fenix Control / MIT Flusi):
   set DOOR_DISPLAY_HOST=127.0.0.1
   set DOOR_DISPLAY_UDP=1
   python panel_hub_main.py   (in C:\\Users\\skytycoon\\Desktop\\ped software)
   → DoorDisplayUdpDispatcher sendet echte L-Var-Änderungen

 Prüfpunkte:
   1. Tür-Display-Fenster öffnet sich (nicht Fullscreen).
   2. INT LT 0/1/2 → Banner Cold&Dark / Boarding / Flight.
   3. Mock-Shelly Konsole: LAMPEN AN/AUS.
================================================================
""",
        flush=True,
    )


def main() -> int:
    os.environ.setdefault("DOOR_DISPLAY_HOST", "127.0.0.1")
    print_guide()
    app = QApplication(sys.argv)
    app.setAttribute(Qt.AA_SynthesizeMouseForUnhandledTouchEvents, True)
    win = CouplingWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
