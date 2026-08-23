"""Fenix EFB GraphQL MCDU display + annunciator LEDs (cduhub-compatible datarefs)."""

from __future__ import annotations

import json
import logging
import threading
import xml.etree.ElementTree as ET
from collections.abc import Callable
from typing import Any

from app.models.mcdu import (
    ATTR_SMALL,
    ATTR_STANDARD,
    COLOR_AMBER,
    COLOR_CYAN,
    COLOR_GREEN,
    COLOR_MAGENTA,
    COLOR_WHITE,
    MCDU_COLS,
    MCDU_ROWS,
    MCDUFrame,
)
from app.models.mcdu_lamps import McduLampState

log = logging.getLogger(__name__)

FENIX_GRAPHQL_WS = "ws://localhost:8083/graphql"

SUBSCRIPTION_QUERY = """
subscription OnDataRefChanged($names: [String!]!) {
  dataRefs(names: $names) {
    name
    value
  }
}
""".strip()

FORMAT_CHARS = frozenset("slacywgm")
REPLACE_CHARS = {
    "#": "\u2610",
    "\u00a4": "\u2191",
    "\u00a5": "\u2193",
    "\u00a2": "\u2192",
    "\u00a3": "\u2190",
    "&": "\u0394",
}

COLOR_MAP = {
    "w": COLOR_WHITE,
    "g": COLOR_GREEN,
    "c": COLOR_CYAN,
    "y": COLOR_AMBER,
    "a": COLOR_AMBER,
    "m": COLOR_MAGENTA,
}

LED_DATAREFS: dict[int, dict[str, str]] = {
    1: {
        "fail": "system.indicators.I_CDU1_FAIL",
        "fm": "system.indicators.I_CDU1_FM",
        "fm1": "system.indicators.I_CDU1_FM1",
        "fm2": "system.indicators.I_CDU1_FM2",
        "ind": "system.indicators.I_CDU1_IND",
        "mcdu_menu": "system.indicators.I_CDU1_MCDU_MENU",
        "rdy": "system.indicators.I_CDU1_RDY",
    },
    2: {
        "fail": "system.indicators.I_CDU2_FAIL",
        "fm": "system.indicators.I_CDU2_FM",
        "fm1": "system.indicators.I_CDU2_FM1",
        "fm2": "system.indicators.I_CDU2_FM2",
        "ind": "system.indicators.I_CDU2_IND",
        "mcdu_menu": "system.indicators.I_CDU2_MCDU_MENU",
        "rdy": "system.indicators.I_CDU2_RDY",
    },
}


def mcdu_dataref_name(cdu_index: int) -> str:
    return f"aircraft.mcdu{cdu_index}.display"


def mcdu_subscription_names(cdu_index: int) -> list[str]:
    names = [mcdu_dataref_name(cdu_index)]
    names.extend(LED_DATAREFS[cdu_index].values())
    return names


_LINE_TAGS = frozenset({"title", "line", "row", "scratchpad"})


def _line_elements(root: ET.Element) -> list[ET.Element]:
    tag = root.tag.lower()
    if tag in _LINE_TAGS:
        return [root]
    # Container element (<root> or any wrapper): return ALL direct children
    return list(root)


def _copy_line_to_frame(frame: MCDUFrame, row_index: int, text: str) -> None:
    col = 0
    small = False
    color_key = "w"
    for char in text:
        if char in FORMAT_CHARS:
            if char == "s":
                small = True
            elif char == "l":
                small = False
            else:
                color_key = char
            continue

        if col >= MCDU_COLS:
            break

        display_char = REPLACE_CHARS.get(char, char)
        frame.set_char(
            row_index,
            col,
            display_char,
            color=COLOR_MAP.get(color_key, COLOR_WHITE),
            attribute=ATTR_SMALL if small else ATTR_STANDARD,
        )
        col += 1


def parse_fenix_mcdu_xml(xml_string: str) -> MCDUFrame:
    """Convert Fenix EFB display XML into a Winwing MCDU frame."""
    frame = MCDUFrame.blank()
    if not xml_string or not xml_string.strip():
        return frame

    try:
        root = ET.fromstring(xml_string)
    except ET.ParseError:
        log.warning("Invalid Fenix MCDU display XML")
        return frame

    for row_index, child in enumerate(_line_elements(root)):
        if row_index >= MCDU_ROWS:
            break
        _copy_line_to_frame(frame, row_index, child.text or "")

    return frame


def parse_indicator_value(value: str | None) -> bool:
    if value is None:
        return False
    return str(value).strip() not in {"", "0", "0.0", "false", "False"}


class FenixMcduDisplayClient:
    """Blocking GraphQL-over-WebSocket client for Fenix MCDU display + LEDs."""

    def __init__(self, cdu_index: int = 1) -> None:
        self._cdu_index = cdu_index
        self._dataref = mcdu_dataref_name(cdu_index)
        self._led_refs = LED_DATAREFS[cdu_index]
        self._subscription_id = "fenix-mcdu-display"
        self._lamps = McduLampState()

    def listen(
        self,
        on_update: Callable[[MCDUFrame], None],
        stop_event: threading.Event,
        *,
        on_status: Callable[[str], None] | None = None,
        on_lamps: Callable[[McduLampState], None] | None = None,
        on_raw_xml: Callable[[str], None] | None = None,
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
                self._run_session(connect, on_update, stop_event, on_status, on_lamps, on_raw_xml)
            except Exception as exc:
                reconnect_count += 1
                # War vorher log.debug() -> unsichtbar im normalen INFO-Log
                # (bridge_run.log). Damit liess sich eine haeufige/dauerhafte
                # Reconnect-Schleife (WebSocket zu Fenix EFB bricht alle paar
                # Sekunden ab -> MCDU-Display wird nie stabil neu gezeichnet)
                # NICHT vom eigentlichen, normalen Erst-Connect-Timeout
                # unterscheiden. Ab dem 3. Reconnect in Folge (klares Zeichen
                # fuer eine instabile statt einer fehlenden Verbindung) wird
                # jetzt sichtbar (WARN) mit der echten Exception geloggt.
                if reconnect_count >= 3:
                    log.warning(
                        "Fenix MCDU display: Verbindung zu Fenix EFB bricht "
                        "wiederholt ab (Versuch #%d): %r",
                        reconnect_count,
                        exc,
                    )
                else:
                    log.debug("Fenix MCDU display reconnect: %s", exc)
                if on_status:
                    on_status(
                        "Fenix EFB nicht erreichbar — Fenix A320 laden, dann erneut…"
                    )
            else:
                reconnect_count = 0
            if stop_event.wait(5.0):
                break

    def _run_session(
        self,
        connect,
        on_update: Callable[[MCDUFrame], None],
        stop_event: threading.Event,
        on_status: Callable[[str], None] | None,
        on_lamps: Callable[[McduLampState], None] | None,
        on_raw_xml: Callable[[str], None] | None = None,
    ) -> None:
        self._logged_xml = False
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
                            "variables": {
                                "names": mcdu_subscription_names(self._cdu_index)
                            },
                            "operationName": "OnDataRefChanged",
                        },
                    }
                )
            )

            self._bootstrap_snapshot(
                websocket,
                stop_event,
                on_update,
                on_lamps,
                on_raw_xml,
            )

            if on_status:
                on_status("Fenix MCDU Display verbunden")

            while not stop_event.is_set():
                try:
                    raw = websocket.recv(timeout=0.5)
                except TimeoutError:
                    continue

                message = self._parse_message(raw)
                if message is None:
                    continue

                msg_type = message.get("type")
                if msg_type in {"ping"}:
                    websocket.send(json.dumps({"type": "pong"}))
                    continue
                if msg_type != "next":
                    continue

                payload = message.get("payload") or {}
                data = payload.get("data") or {}
                data_ref = data.get("dataRefs")
                if not data_ref:
                    continue

                name = data_ref.get("name")
                value = data_ref.get("value")
                if not isinstance(name, str):
                    continue

                if name == self._dataref:
                    if isinstance(value, str):
                        if not getattr(self, "_logged_xml", False):
                            self._logged_xml = True
                            snippet = value[:600].replace("\n", " ").replace("\r", "")
                            log.info("Fenix MCDU XML: %s", snippet)
                            if on_raw_xml:
                                on_raw_xml(snippet)
                        on_update(parse_fenix_mcdu_xml(value))
                    continue

                if on_lamps and self._apply_indicator(name, value):
                    on_lamps(self._lamps)

    def _bootstrap_snapshot(
        self,
        websocket,
        stop_event: threading.Event,
        on_update: Callable[[MCDUFrame], None],
        on_lamps: Callable[[McduLampState], None] | None,
        on_raw_xml: Callable[[str], None] | None,
    ) -> None:
        """Nach Reconnect: Fenix liefert aktuelle Werte oft nur beim ersten Subscribe-Burst."""
        import time

        deadline = time.monotonic() + 2.5
        got_display = False
        while not stop_event.is_set() and time.monotonic() < deadline:
            if got_display:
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
            if name == self._dataref and isinstance(value, str):
                if not getattr(self, "_logged_xml", False):
                    self._logged_xml = True
                    snippet = value[:600].replace("\n", " ").replace("\r", "")
                    log.info("Fenix MCDU XML (bootstrap): %s", snippet)
                    if on_raw_xml:
                        on_raw_xml(snippet)
                on_update(parse_fenix_mcdu_xml(value))
                got_display = True
                continue
            if on_lamps and self._apply_indicator(name, value):
                on_lamps(self._lamps)

    def _apply_indicator(self, name: str, value: Any) -> bool:
        on = parse_indicator_value(str(value) if value is not None else None)
        changed = False

        if name == self._led_refs["fail"] and self._lamps.fail != on:
            self._lamps.fail = on
            changed = True
        elif name == self._led_refs["fm"] and self._lamps.fm != on:
            self._lamps.fm = on
            changed = True
        elif name == self._led_refs["fm1"] and self._lamps.fm1 != on:
            self._lamps.fm1 = on
            changed = True
        elif name == self._led_refs["fm2"] and self._lamps.fm2 != on:
            self._lamps.fm2 = on
            changed = True
        elif name == self._led_refs["ind"] and self._lamps.ind != on:
            self._lamps.ind = on
            changed = True
        elif name == self._led_refs["rdy"] and self._lamps.rdy != on:
            self._lamps.rdy = on
            changed = True
        elif name == self._led_refs["mcdu_menu"]:
            if self._lamps.mcdu != on:
                self._lamps.mcdu = on
                changed = True
            if self._lamps.menu != on:
                self._lamps.menu = on
                changed = True

        return changed

    @staticmethod
    def _wait_for_ack(websocket, stop_event: threading.Event) -> bool:
        deadline = 5.0
        while not stop_event.is_set() and deadline > 0:
            try:
                raw = websocket.recv(timeout=min(0.5, deadline))
            except TimeoutError:
                deadline -= 0.5
                continue

            message = FenixMcduDisplayClient._parse_message(raw)
            if not message:
                continue
            if message.get("type") == "connection_ack":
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


def fetch_mcdu_snapshot(
    cdu_index: int,
    *,
    timeout: float = 3.5,
) -> tuple[MCDUFrame | None, McduLampState]:
    """Blocking GraphQL-Snapshot für App-/Bridge-Neustart (kein laufendes Subscribe)."""
    try:
        from websockets.sync.client import connect
    except ImportError:
        return None, McduLampState()

    client = FenixMcduDisplayClient(cdu_index=cdu_index)
    frame: MCDUFrame | None = None
    lamps = McduLampState()
    stop = threading.Event()

    def _on_update(f: MCDUFrame) -> None:
        nonlocal frame
        frame = f

    def _on_lamps(state: McduLampState) -> None:
        nonlocal lamps
        lamps = state

    try:
        with connect(
            FENIX_GRAPHQL_WS,
            subprotocols=["graphql-transport-ws"],
            open_timeout=5,
        ) as websocket:
            websocket.send(json.dumps({"type": "connection_init"}))
            if not client._wait_for_ack(websocket, stop):
                return None, McduLampState()
            websocket.send(
                json.dumps(
                    {
                        "id": "mcdu-snapshot",
                        "type": "subscribe",
                        "payload": {
                            "query": SUBSCRIPTION_QUERY,
                            "variables": {
                                "names": mcdu_subscription_names(cdu_index)
                            },
                            "operationName": "OnDataRefChanged",
                        },
                    }
                )
            )
            client._bootstrap_snapshot(
                websocket,
                stop,
                _on_update,
                _on_lamps,
                None,
            )
    except Exception as exc:
        log.debug("MCDU snapshot fetch failed: %s", exc)
        return None, McduLampState()
    return frame, lamps
