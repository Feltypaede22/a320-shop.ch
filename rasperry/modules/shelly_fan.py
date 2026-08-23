"""Shelly Smart Plug fuer Wind-Simulator / USB-Luefter (Packs ON/OFF)."""

from __future__ import annotations

import logging
import threading
from typing import Optional

import requests

logger = logging.getLogger(__name__)

_last_state: Optional[bool] = None
TIMEOUT_S = 2.0


def control_fan(turn_on: bool, ip: str | None = None) -> None:
    """
    Non-blocking HTTP an Shelly Gen1 Relais:
      GET http://IP/relay/0?turn=on|off
    Fallback Gen2 RPC. Timeout 2s, GUI blockiert nicht.
    """
    global _last_state
    try:
        import config as _cfg

        if not getattr(_cfg, "SHELLY_FAN_FOLLOW_PACKS", True):
            return
        host = (ip or getattr(_cfg, "SHELLY_FAN_IP", "") or "").strip()
        relay = int(getattr(_cfg, "SHELLY_FAN_RELAY", 0))
    except Exception:  # noqa: BLE001
        host = (ip or "").strip()
        relay = 0

    if not host or "x.x" in host.lower():
        print(
            f"[WIND] Shelly Fan IP nicht gesetzt "
            f"(packs={'ON' if turn_on else 'OFF'})",
            flush=True,
        )
        return

    if _last_state is not None and _last_state == bool(turn_on):
        return
    _last_state = bool(turn_on)

    action = "on" if turn_on else "off"
    url_gen1 = f"http://{host}/relay/{relay}?turn={action}"
    url_gen2 = (
        f"http://{host}/rpc/Switch.Set?id={relay}"
        f"&on={'true' if turn_on else 'false'}"
    )

    if turn_on:
        print("[WIND] Packs AN -> Shelly Fan ON", flush=True)
    else:
        print("[WIND] Packs AUS -> Shelly Fan OFF", flush=True)

    def _run() -> None:
        for url in (url_gen1, url_gen2):
            try:
                r = requests.get(url, timeout=TIMEOUT_S)
                if r.status_code < 500:
                    logger.info("Shelly Fan OK %s status=%s", url, r.status_code)
                    return
            except Exception as exc:  # noqa: BLE001
                logger.warning("Shelly Fan Request %s: %s", url, exc)
                print(f"[WIND] Shelly Fan Fehler: {exc}", flush=True)
        print("[WIND] Shelly Fan nicht erreichbar", flush=True)

    threading.Thread(target=_run, name="ShellyFan", daemon=True).start()
