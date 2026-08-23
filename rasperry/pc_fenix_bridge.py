#!/usr/bin/env python3
"""
PC-Brücke: Fenix A320 INT LT L-Var → UDP Tür-Display (Raspberry Pi).

HubHop / Fenix L-Var (3-Wege 0=OFF, 1=DIM, 2=BRT):
    L:A320_Neo_Interior_INT_LT
    Alternativen: L:S_OH_INT_LT | L:A324_INT_LT

Paket an Pi:5005:
    {"int_lt": 0|1|2, "lvar": "L:A320_Neo_Interior_INT_LT", "value": N}

Dieses Skript zeigt zwei Wege:
  A) SimConnect + MobiFlight WASM (falls SimConnect-Python vorhanden)
  B) Fallback: manuelles Senden / Poll-Stub

Usage:
    set DOOR_DISPLAY_HOST=127.0.0.1
    python pc_fenix_bridge.py
"""

from __future__ import annotations

import json
import logging
import os
import socket
import threading
import time

logger = logging.getLogger(__name__)

# --- HubHop / Fenix ---------------------------------------------------------
FENIX_INT_LT_LVAR = "L:A320_Neo_Interior_INT_LT"
FENIX_INT_LT_ALIASES = (
    "L:A320_Neo_Interior_INT_LT",
    "L:S_OH_INT_LT",
    "L:A324_INT_LT",
)

DOOR_HOST = os.environ.get("DOOR_DISPLAY_HOST", "127.0.0.1")
DOOR_PORT = int(os.environ.get("DOOR_DISPLAY_PORT", "5005"))


def send_udp(payload: dict, host: str = DOOR_HOST, port: int = DOOR_PORT) -> None:
    """Fire-and-Forget UDP — blockiert den Sim nie."""
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")

    def _send() -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setblocking(False)
        try:
            sock.sendto(raw, (host, port))
        except OSError as exc:
            logger.debug("UDP send ignored: %s", exc)
        finally:
            try:
                sock.close()
            except OSError:
                pass

    threading.Thread(target=_send, name="DoorUdp", daemon=True).start()


def emit_int_lt(value: int) -> None:
    value = max(0, min(2, int(value)))
    send_udp(
        {
            "int_lt": value,
            "lvar": FENIX_INT_LT_LVAR,
            "value": value,
        }
    )
    logger.info("INT LT → UDP %s:%s  int_lt=%s", DOOR_HOST, DOOR_PORT, value)


def poll_simconnect_loop(interval_s: float = 0.25) -> None:
    """
    Minimaler SimConnect/MobiFlight-Poller.
    Erwartet: pip install SimConnect  + laufendes MSFS/Fenix + WASM.
    """
    try:
        from SimConnect import AircraftRequests, SimConnect  # type: ignore
    except ImportError:
        logger.error(
            "SimConnect-Paket fehlt. Fallback: python test_udp_sender.py %s",
            DOOR_HOST,
        )
        return

    sm = SimConnect()
    aq = AircraftRequests(sm, _time=0)
    last: int | None = None
    logger.info("SimConnect verbunden — lese %s", FENIX_INT_LT_LVAR)

    # Hinweis: Direktes L-Var-Lesen braucht oft MobiFlight WASM /
    # execute_calculator_code. Hier Platzhalter über AQ falls gemappt.
    while True:
        value = None
        try:
            # Je nach Setup: aq.get(...) oder WASM ClientData
            raw = aq.get(FENIX_INT_LT_LVAR.replace("L:", ""))
            if raw is not None:
                value = int(round(float(raw)))
        except Exception:  # noqa: BLE001
            value = None

        if value is not None and value != last:
            last = value
            emit_int_lt(value)
        time.sleep(interval_s)


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
    )
    logger.info(
        "Tür-Display Ziel %s:%s | L-Var %s",
        DOOR_HOST,
        DOOR_PORT,
        FENIX_INT_LT_LVAR,
    )
    # Demo ohne Sim: Zyklus OFF→DIM→BRT
    if os.environ.get("DOOR_UDP_DEMO", "0") == "1":
        for v in (0, 1, 2, 0):
            emit_int_lt(v)
            time.sleep(2.0)
        return 0

    poll_simconnect_loop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
