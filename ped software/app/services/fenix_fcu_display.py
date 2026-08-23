"""Fenix EFB GraphQL — FCU / EFIS Hardware-Readouts (B2+)."""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from app.services.fcu_display_sync import FcuDisplayValues, FcuLampValues, parse_indicator_value
from app.services.fenix_mcdu_display import FENIX_GRAPHQL_WS, SUBSCRIPTION_QUERY

log = logging.getLogger(__name__)

# Kandidaten — Fenix B2 Hardware-Readouts + FenixQuartz FNX2PLD_
FCU_DISPLAY_REFS: dict[str, tuple[str, ...]] = {
    "speed": (
        "aircraft.fcu.speed",
        "aircraft.fcu.spd",
        "aircraft.autopilot.speed",
        "H_FCU_SPD",
        "N_FCU_SPD",
        "FNX2PLD_FCU_SPD",
        "FNX2PLD_SPD",
    ),
    "heading": (
        "aircraft.fcu.heading",
        "aircraft.fcu.hdg",
        "aircraft.autopilot.heading",
        "H_FCU_HDG",
        "N_FCU_HDG",
        "FNX2PLD_FCU_HDG",
        "FNX2PLD_HDG",
    ),
    "altitude": (
        "aircraft.fcu.altitude",
        "aircraft.fcu.alt",
        "aircraft.autopilot.altitude",
        "H_FCU_ALT",
        "N_FCU_ALT",
        "FNX2PLD_FCU_ALT",
        "FNX2PLD_ALT",
    ),
    "vertical_speed": (
        "aircraft.fcu.vs",
        "aircraft.fcu.vertical_speed",
        "aircraft.autopilot.vs",
        "aircraft.autopilot.verticalSpeed",
        "H_FCU_VS",
        "N_FCU_VS",
        "FNX2PLD_FCU_VS",
        "FNX2PLD_VS",
    ),
    "efis_l": (
        "aircraft.efis1.baroValue",
        "aircraft.efis1.baro",
        "aircraft.efis.left.baro",
        "H_FCU_EFIS1_BARO",
        "N_FCU_EFIS1_BARO",
        "N_FCU_BARO1",
        "FNX2PLD_EFIS1_BARO",
        "FNX2PLD_BARO_L",
    ),
    "efis_r": (
        "aircraft.efis2.baroValue",
        "aircraft.efis2.baro",
        "aircraft.efis.right.baro",
        "H_FCU_EFIS2_BARO",
        "N_FCU_EFIS2_BARO",
        "N_FCU_BARO2",
        "FNX2PLD_EFIS2_BARO",
        "FNX2PLD_BARO_R",
    ),
}

FCU_LAMP_REFS: dict[str, str] = {
    "loc": "system.indicators.I_FCU_LOC",
    "ap1": "system.indicators.I_FCU_AP1",
    "ap2": "system.indicators.I_FCU_AP2",
    "athr": "system.indicators.I_FCU_ATHR",
    "exped": "system.indicators.I_FCU_EXPED",
    "appr": "system.indicators.I_FCU_APPR",
    "efis_l_fd": "system.indicators.I_FCU_EFIS1_FD",
    "efis_l_ls": "system.indicators.I_FCU_EFIS1_LS",
    "efis_l_cstr": "system.indicators.I_FCU_EFIS1_CSTR",
    "efis_l_wpt": "system.indicators.I_FCU_EFIS1_WPT",
    "efis_l_vord": "system.indicators.I_FCU_EFIS1_VORD",
    "efis_l_ndb": "system.indicators.I_FCU_EFIS1_NDB",
    "efis_l_arpt": "system.indicators.I_FCU_EFIS1_ARPT",
    "efis_r_fd": "system.indicators.I_FCU_EFIS2_FD",
    "efis_r_ls": "system.indicators.I_FCU_EFIS2_LS",
    "efis_r_cstr": "system.indicators.I_FCU_EFIS2_CSTR",
    "efis_r_wpt": "system.indicators.I_FCU_EFIS2_WPT",
    "efis_r_vord": "system.indicators.I_FCU_EFIS2_VORD",
    "efis_r_ndb": "system.indicators.I_FCU_EFIS2_NDB",
    "efis_r_arpt": "system.indicators.I_FCU_EFIS2_ARPT",
}


EFIS_STD_REFS: dict[str, str] = {}


def _subscription_names() -> list[str]:
    names: list[str] = []
    for refs in FCU_DISPLAY_REFS.values():
        names.extend(refs)
    names.extend(FCU_LAMP_REFS.values())
    return list(dict.fromkeys(names))


def _format_field(field: str, raw: str) -> str:
    text = str(raw).strip()
    # Leer, null oder Striche → Managed-Modus anzeigen
    if not text or text in {"----", "---", "null"}:
        return {
            "speed": "---",
            "heading": "---",
            "altitude": "-----",
            "vertical_speed": "----",
            "efis_l": "----",
            "efis_r": "----",
        }.get(field, "----")

    if field == "speed":
        cleaned = "".join(ch for ch in text if ch.isdigit() or ch == ".")
        if not cleaned:
            return "---"
        try:
            value = float(cleaned)
            if value <= 0:
                return "---"
            return f"{int(round(value)):03d}"
        except ValueError:
            return text[:3].rjust(3)
    if field == "heading":
        cleaned = "".join(ch for ch in text if ch.isdigit())
        if cleaned:
            val = int(cleaned) % 360
            if val == 0:
                return "---"
            return f"{val:03d}"
        return "---"
    if field == "altitude":
        cleaned = "".join(ch for ch in text if ch.isdigit())
        if cleaned:
            val = int(cleaned)
            if val <= 0:
                return "-----"
            # Führende Nullen: Airbus-Standard "01000", "10000"
            return f"{val:05d}"[-5:]
        return "-----"
    if field == "vertical_speed":
        cleaned = "".join(ch for ch in text if ch.isdigit() or ch == "-")
        digits = cleaned.lstrip("-")
        if digits and int(digits) > 0:
            # Absolutwert zero-padded (Vorzeichen-LED ist separat)
            return f"{int(digits):04d}"[-4:]
        return "----"
    if field in ("efis_l", "efis_r"):
        upper = text.upper()
        if "STD" in upper:
            return "STD "
        cleaned = "".join(ch for ch in text if ch.isdigit() or ch == ".")
        if not cleaned:
            return "----"
        try:
            value = float(cleaned)
        except ValueError:
            return text[:4].ljust(4)[:4]
        if value <= 0:
            return "----"
        if value >= 100:
            return f"{int(round(value)):04d}"[-4:]
        if value < 50:
            return f"{int(round(value * 100)):04d}"[-4:]
        return f"{int(round(value)):04d}"[-4:]
    return text[:4].ljust(4)[:4]


class FenixFcuDisplayClient:
    """GraphQL subscription für FCU-Anzeigen + LED-Indikatoren."""

    def __init__(self) -> None:
        self._subscription_id = "fenix-fcu-display"
        self._ref_to_field = {
            ref: field for field, refs in FCU_DISPLAY_REFS.items() for ref in refs
        }
        self._display = FcuDisplayValues()
        self._lamps = FcuLampValues()
        self._lamp_key_by_ref = {ref: key for key, ref in FCU_LAMP_REFS.items()}

    def listen(
        self,
        on_display: Callable[[FcuDisplayValues], None],
        stop_event: threading.Event,
        *,
        on_lamps: Callable[[FcuLampValues], None] | None = None,
        on_status: Callable[[str], None] | None = None,
    ) -> None:
        try:
            from websockets.sync.client import connect
        except ImportError:
            if on_status:
                on_status("websockets fehlt — pip install websockets")
            return

        reconnect_count = 0
        while not stop_event.is_set():
            try:
                self._run_session(connect, on_display, stop_event, on_lamps, on_status)
            except Exception as exc:
                reconnect_count += 1
                if reconnect_count >= 3:
                    log.warning(
                        "Fenix FCU display: Verbindung zu Fenix EFB bricht "
                        "wiederholt ab (Versuch #%d): %r",
                        reconnect_count,
                        exc,
                    )
                else:
                    log.debug("Fenix FCU display reconnect: %s", exc)
                if on_status:
                    on_status("Fenix EFB nicht erreichbar — Fenix A320 laden…")
            else:
                reconnect_count = 0
            if stop_event.wait(5.0):
                break

    def _run_session(
        self,
        connect,
        on_display: Callable[[FcuDisplayValues], None],
        stop_event: threading.Event,
        on_lamps: Callable[[FcuLampValues], None] | None,
        on_status: Callable[[str], None] | None,
    ) -> None:
        with connect(
            FENIX_GRAPHQL_WS,
            subprotocols=["graphql-transport-ws"],
            open_timeout=5,
        ) as websocket:
            websocket.send(json.dumps({"type": "connection_init"}))
            if not self._wait_for_ack(websocket, stop_event):
                return

            websocket.send(
                json.dumps(
                    {
                        "id": self._subscription_id,
                        "type": "subscribe",
                        "payload": {
                            "query": SUBSCRIPTION_QUERY,
                            "variables": {"names": _subscription_names()},
                            "operationName": "OnDataRefChanged",
                        },
                    }
                )
            )

            self._bootstrap_snapshot(
                websocket,
                stop_event,
                on_display,
                on_lamps,
            )

            if on_status:
                on_status("Fenix FCU Display verbunden")

            while not stop_event.is_set():
                try:
                    raw = websocket.recv(timeout=0.5)
                except TimeoutError:
                    continue

                message = self._parse_message(raw)
                if message is None:
                    continue
                if message.get("type") == "ping":
                    websocket.send(json.dumps({"type": "pong"}))
                    continue
                if message.get("type") != "next":
                    continue

                payload = message.get("payload") or {}
                data_ref = (payload.get("data") or {}).get("dataRefs")
                if not data_ref:
                    continue

                name = data_ref.get("name")
                value = data_ref.get("value")
                if not isinstance(name, str):
                    continue

                changed = False
                field = self._ref_to_field.get(name)
                if field is not None:
                    formatted = _format_field(field, str(value) if value is not None else "")
                    current = getattr(self._display, field)
                    if formatted != current:
                        self._display = replace(self._display, **{field: formatted})
                        changed = True
                        if not getattr(self, "_logged_first_values", False):
                            self._logged_first_values = True
                            log.info("FCU DataRef → %s.%s = %r → '%s'", name, field, value, formatted)

                lamp_key = self._lamp_key_by_ref.get(name)
                if lamp_key is not None and on_lamps is not None:
                    on_val = parse_indicator_value(str(value) if value is not None else None)
                    if getattr(self._lamps, lamp_key) != on_val:
                        self._lamps = replace(self._lamps, **{lamp_key: on_val})
                        on_lamps(self._lamps)

                if changed:
                    on_display(self._display)

    def _bootstrap_snapshot(
        self,
        websocket,
        stop_event: threading.Event,
        on_display: Callable[[FcuDisplayValues], None],
        on_lamps: Callable[[FcuLampValues], None] | None,
    ) -> None:
        import time

        deadline = time.monotonic() + 2.5
        got_core = False
        while not stop_event.is_set() and time.monotonic() < deadline:
            if got_core:
                break
            try:
                raw = websocket.recv(timeout=0.15)
            except TimeoutError:
                continue
            message = self._parse_message(raw)
            if message is None:
                continue
            if message.get("type") == "ping":
                websocket.send(json.dumps({"type": "pong"}))
                continue
            if message.get("type") != "next":
                continue
            payload = message.get("payload") or {}
            data_ref = (payload.get("data") or {}).get("dataRefs")
            if not data_ref:
                continue
            name = data_ref.get("name")
            value = data_ref.get("value")
            if not isinstance(name, str):
                continue
            changed = False
            field = self._ref_to_field.get(name)
            if field is not None:
                formatted = _format_field(field, str(value) if value is not None else "")
                current = getattr(self._display, field)
                if formatted != current:
                    self._display = replace(self._display, **{field: formatted})
                    changed = True
                    if field in ("speed", "heading", "altitude", "vertical_speed"):
                        got_core = True
            lamp_key = self._lamp_key_by_ref.get(name)
            if lamp_key is not None and on_lamps is not None:
                on_val = parse_indicator_value(str(value) if value is not None else None)
                if getattr(self._lamps, lamp_key) != on_val:
                    self._lamps = replace(self._lamps, **{lamp_key: on_val})
                    on_lamps(self._lamps)
            if changed:
                on_display(self._display)

    @staticmethod
    def _wait_for_ack(websocket, stop_event: threading.Event) -> bool:
        import time

        deadline = time.monotonic() + 5.0
        while not stop_event.is_set() and time.monotonic() < deadline:
            try:
                raw = websocket.recv(timeout=0.5)
            except TimeoutError:
                continue
            message = FenixFcuDisplayClient._parse_message(raw)
            if message and message.get("type") == "connection_ack":
                return True
        return False

    @staticmethod
    def _parse_message(raw: Any) -> dict[str, Any] | None:
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", errors="replace")
        if not isinstance(raw, str) or not raw.strip():
            return None
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return None
        return parsed if isinstance(parsed, dict) else None
