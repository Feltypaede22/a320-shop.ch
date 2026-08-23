#!/usr/bin/env python3
"""
Test: INT LT UDP → Pi-GUI Banner + Shelly-Lampen.

Voraussetzung: main.py auf dem Pi läuft (FenixUDPListener :5005).

    python test_fenix_shelly.py 192.168.1.20
"""

from __future__ import annotations

import json
import socket
import sys
import time


def send(host: str, payload: dict, port: int = 5005) -> None:
    raw = json.dumps(payload).encode("utf-8")
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.sendto(raw, (host, port))
        print(f"→ {host}:{port}  {payload}")
    finally:
        sock.close()


def main() -> int:
    host = sys.argv[1] if len(sys.argv) > 1 else "127.0.0.1"
    steps = [
        ({"int_lt": 0}, "Cold & Dark → Shelly AUS"),
        ({"int_lt": 1}, "Boarding → Shelly AN"),
        ({"int_lt": 2}, "Flight → Shelly AN"),
        ({"beacon": True, "int_lt": 1}, "Beacon override DND"),
        ({"seatbelts": True, "int_lt": 1}, "Seatbelts DND"),
        (
            {"lvar": "L:A320_Neo_Interior_INT_LT", "value": 0},
            "L-Var Form → OFF",
        ),
    ]
    for payload, note in steps:
        print(f"--- {note} ---")
        send(host, payload)
        time.sleep(3.0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
