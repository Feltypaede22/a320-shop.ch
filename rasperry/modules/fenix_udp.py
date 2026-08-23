"""
UDP-Empfang von Fenix/MSFS-Status (PC → Tür-Display) + Shelly-Lampen.

=============================================================================
Fenix A320 DOME Light Kippschalter (3-Wege: 0=OFF, 1=DIM, 2=BRT)
=============================================================================
Primär:     L:S_OH_INSP_DOME
Sekundär:   L:S_OH_INT_LT_DOME
Fallback:   L:A324_DOME_LIGHT

UDP :5005
  {"dome_lt": 0|1|2}
  {"int_lt": 0|1|2}          # Abwärtskompatibilität
  {"lvar": "L:S_OH_INSP_DOME", "value": 1}
=============================================================================
"""

from __future__ import annotations

import json
import logging
import socket
import threading
from typing import Any, Optional

import requests
from PySide6.QtCore import QObject, QThread, Signal

logger = logging.getLogger(__name__)

# --- Shelly -----------------------------------------------------------------
SHELLY_IP = "192.168.1.100"
SHELLY_ENABLED = True
SHELLY_RELAY_ID = 0
SHELLY_TIMEOUT_S = 1.0

# Fenix DOME Light — Reihenfolge = Priorität
FENIX_DOME_LVAR_PRIMARY = "L:S_OH_INSP_DOME"
FENIX_DOME_LVAR_ALIASES = (
    "L:S_OH_INSP_DOME",
    "L:S_OH_INT_LT_DOME",
    "L:A324_DOME_LIGHT",
)
# Alias für älteren Code
FENIX_INT_LT_LVAR_PRIMARY = FENIX_DOME_LVAR_PRIMARY
FENIX_INT_LT_LVAR_ALIASES = FENIX_DOME_LVAR_ALIASES

DOME_OFF = 0
DOME_DIM = 1
DOME_BRT = 2
INT_LT_OFF = DOME_OFF
INT_LT_DIM = DOME_DIM
INT_LT_BRT = DOME_BRT


def send_shelly_command(turn_on: bool, ip: str | None = None) -> None:
    if not SHELLY_ENABLED:
        return
    relay = SHELLY_RELAY_ID
    try:
        import config as _cfg

        if getattr(_cfg, "OFFLINE_TEST_MODE", False):
            return
        relay = int(getattr(_cfg, "SHELLY_RELAY", relay))
    except Exception:  # noqa: BLE001
        pass

    host = (ip or SHELLY_IP or "").strip()
    if not host:
        return
    if "://" in host:
        base = host.rstrip("/")
    else:
        base = f"http://{host}"
    on_txt = "true" if turn_on else "false"
    url = f"{base}/rpc/Switch.Set?id={relay}&on={on_txt}"
    print(
        f"[SHELLY] Deckenlampe {'AN' if turn_on else 'AUS'} -> {url}",
        flush=True,
    )

    def _run() -> None:
        try:
            requests.get(url, timeout=SHELLY_TIMEOUT_S)
        except Exception as exc:  # noqa: BLE001
            print(f"[SHELLY] Fehler: {exc}", flush=True)

    threading.Thread(target=_run, name="ShellyUDP", daemon=True).start()


def _clamp_switch(val: Any) -> Optional[int]:
    try:
        return max(0, min(2, int(round(float(val)))))
    except (TypeError, ValueError):
        return None


def extract_dome_lt(payload: dict) -> Optional[int]:
    """Akzeptiert dome_lt, int_lt (Kompat.), value+lvar (DOME im Namen)."""
    if "dome_lt" in payload:
        return _clamp_switch(payload["dome_lt"])
    if "int_lt" in payload:
        return _clamp_switch(payload["int_lt"])

    lvar = str(payload.get("lvar") or payload.get("LVar") or payload.get("source") or "")
    lvar_u = lvar.upper()
    name_u = str(payload.get("name") or "").upper()

    # DOME-L-Vars (nicht der INT-LT-Drehregler)
    has_dome = (
        "DOME" in lvar_u
        or "DOME" in name_u
        or "INSP_DOME" in lvar_u
        or "INSP_DOME" in name_u
    )
    if "value" in payload and has_dome:
        return _clamp_switch(payload["value"])

    if "value" in payload and any(
        a.upper().replace("L:", "") in lvar_u.replace("L:", "")
        for a in FENIX_DOME_LVAR_ALIASES
    ):
        return _clamp_switch(payload["value"])

    return None


# Alias für älteren Import-Namen
extract_int_lt = extract_dome_lt


def derive_door_status(payload: dict) -> tuple[str, str, str, Optional[int]]:
    beacon = bool(payload.get("beacon"))
    seatbelts = bool(payload.get("seatbelts"))
    engines = bool(payload.get("engines"))
    dome_lt = extract_dome_lt(payload)
    reason = str(payload.get("reason") or "").strip()

    if beacon or engines:
        return (
            "dnd",
            "DO NOT ENTER — ENGINES RUNNING",
            reason or "BEACON / ENGINES ACTIVE",
            dome_lt,
        )
    if seatbelts:
        return (
            "dnd",
            "DO NOT DISTURB — SEATBELTS ON",
            reason or "SEATBELTS ON",
            dome_lt,
        )

    # Fenix DOME Kippschalter:
    #   0 OFF  = Licht aus (NICHT automatisch Cold&Dark!)
    #   1 DIM  = Cruise / Night
    #   2 BRT  = Boarding / Preparation
    if dome_lt is not None:
        if dome_lt <= DOME_OFF:
            return (
                "open",
                "DOME OFF / STANDBY",
                reason or "DOME OFF (Licht aus)",
                DOME_OFF,
            )
        if dome_lt == DOME_DIM:
            return (
                "flight",
                "COCKPIT DIM / FLIGHT",
                reason or "DOME DIM (Cockpit Dimmed)",
                DOME_DIM,
            )
        return (
            "board",
            "BOARDING / PREPARATION",
            reason or "DOME BRT (Boarding / Preparation)",
            DOME_BRT,
        )

    status = str(payload.get("status") or "").upper().replace("-", "_")
    if status in ("DO_NOT_DISTURB", "DND", "ENGINES"):
        return ("dnd", "DO NOT ENTER — ENGINES RUNNING", reason or status, dome_lt)
    if status in ("FLIGHT", "FLIGHT_IN_PROGRESS", "IN_FLIGHT", "DIM", "COCKPIT_DIM"):
        return (
            "flight",
            "COCKPIT DIM / FLIGHT",
            reason or status,
            dome_lt,
        )
    if status in ("BOARDING", "PREPARATION", "BRT"):
        return ("board", "BOARDING / PREPARATION", reason or status, dome_lt)
    if status in ("OPEN", "DOME_OFF", "OFF", "STANDBY"):
        return ("open", "DOME OFF / STANDBY", reason or status, dome_lt)
    if status in ("COLD_DARK", "COLD_AND_DARK"):
        return ("open", "DOME OFF / STANDBY", reason or status, dome_lt)

    return ("open", "DOME OFF / STANDBY", reason or "DOOR CLEAR", dome_lt)


def shelly_should_be_on(payload: dict) -> bool:
    """
    Deckenlampe an Shelly:
      DOME 0 OFF  -> AUS
      DOME 1 DIM  -> AN
      DOME 2 BRT  -> AN
    Beacon/Engines duerfen zusaetzlich AN erzwingen.
    """
    try:
        import config as _cfg

        if not getattr(_cfg, "SHELLY_FOLLOW_DOME", True):
            return False
    except Exception:  # noqa: BLE001
        pass

    dome_lt = extract_dome_lt(payload)
    if dome_lt is not None:
        return dome_lt >= 1
    if bool(payload.get("beacon")) or bool(payload.get("engines")):
        return True
    mode, _t, _s, _d = derive_door_status(payload)
    return mode in ("dnd", "flight", "board")


class FenixUDPListener(QThread):
    fenix_status_changed = Signal(dict)
    packet = Signal(dict)
    status_text = Signal(str)

    def __init__(
        self,
        bind_host: str = "0.0.0.0",
        port: int = 5005,
        shelly_ip: str | None = None,
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self.bind_host = bind_host
        self.port = int(port)
        self.shelly_ip = (shelly_ip or SHELLY_IP).strip()
        self._active = True
        self._sock: Optional[socket.socket] = None
        self.last_shelly_state: Optional[bool] = None

    def _apply_shelly_from_payload(self, payload: dict) -> None:
        if not SHELLY_ENABLED:
            return
        want_on = shelly_should_be_on(payload)
        if self.last_shelly_state is not None and self.last_shelly_state == want_on:
            return
        self.last_shelly_state = want_on
        send_shelly_command(want_on, ip=self.shelly_ip)
        self.status_text.emit(
            f"Shelly Deckenlampe {'AN' if want_on else 'AUS'} (DOME UDP)"
        )

    def run(self) -> None:
        sock: Optional[socket.socket] = None
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((self.bind_host, self.port))
            sock.settimeout(0.5)
            self._sock = sock
            msg = (
                "[FENIX UDP] Lauscht auf Dome Light UDP :5005 "
                "(dome_lt / native SimVars)"
            )
            self.status_text.emit(msg)
            print(msg, flush=True)
            logger.info("FenixUDPListener on %s:%s", self.bind_host, self.port)
        except OSError as exc:
            self.status_text.emit(f"Fenix-UDP Bind-Fehler: {exc}")
            logger.warning("FenixUDPListener bind failed: %s", exc)
            return

        while self._active:
            try:
                assert sock is not None
                data, addr = sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                break

            try:
                text = data.decode("utf-8", errors="replace").strip()
                print(f"[RAW UDP RECEIVED] Paket auf {self.port}: {text}  from={addr}", flush=True)
                if not text:
                    continue
                payload: Any = json.loads(text)
            except (UnicodeError, json.JSONDecodeError, ValueError) as exc:
                print(f"[RAW UDP RECEIVED] (kein JSON) {data!r} err={exc}", flush=True)
                continue
            except Exception as exc:  # noqa: BLE001
                logger.debug("Fenix-UDP Decode: %s", exc)
                continue

            if not isinstance(payload, dict):
                continue

            # Heartbeat nur loggen — kein Banner/Shelly
            if payload.get("heartbeat") is True:
                try:
                    self.status_text.emit(
                        "[HEARTBEAT] Bridge UDP OK (heartbeat=true)"
                    )
                    self.packet.emit(payload)
                except Exception as exc:  # noqa: BLE001
                    logger.debug("Fenix-UDP Heartbeat: %s", exc)
                continue

            has_dome = (
                "dome_lt" in payload
                or "int_lt" in payload
                or "status" in payload
                or "beacon" in payload
            )
            is_aux = (
                "packs_on" in payload
                or "pack1_on" in payload
                or "pack2_on" in payload
                or "pack_flow" in payload
                or "pack_flow_label" in payload
                or "xbleed" in payload
                or "xbleed_label" in payload
                or "air_cond_panel" in payload
                or "com1" in payload
                or "air_cond_ckpt" in payload
                or "air_cond_fwd" in payload
                or "air_cond_aft" in payload
            )

            if is_aux and not has_dome:
                try:
                    self.fenix_status_changed.emit(payload)
                    self.packet.emit(payload)
                except Exception as exc:  # noqa: BLE001
                    logger.debug("Fenix-UDP packs/com1/air_cond: %s", exc)
                continue

            try:
                self._apply_shelly_from_payload(payload)
            except Exception as exc:  # noqa: BLE001
                logger.debug("Shelly-Dispatch: %s", exc)

            try:
                self.fenix_status_changed.emit(payload)
                self.packet.emit(payload)
            except Exception as exc:  # noqa: BLE001
                logger.debug("Fenix-UDP Signal: %s", exc)

        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
        self._sock = None

    def stop(self) -> None:
        self._active = False
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
