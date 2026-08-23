"""
UDP Status-Sync zwischen Haupt-PC (Overhead-Bridge) und Raspberry Pi GUI.

Protokoll (JSON, UDP):
  {"type": "light", "on": true,  "source": "panel"|"gui"|"bridge"}
  {"type": "panel", "connected": true, "source": "bridge"}
"""

from __future__ import annotations

import json
import logging
import socket
import threading
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

MessageHandler = Callable[[dict[str, Any]], None]


def encode_message(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, separators=(",", ":")).encode("utf-8")


def decode_message(data: bytes) -> Optional[dict[str, Any]]:
    try:
        obj = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(obj, dict) or "type" not in obj:
        return None
    return obj


def send_udp(host: str, port: int, payload: dict[str, Any]) -> bool:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(0.5)
            sock.sendto(encode_message(payload), (host, int(port)))
        return True
    except OSError as exc:
        logger.warning("UDP-Send fehlgeschlagen (%s:%s): %s", host, port, exc)
        return False


def send_light_status(host: str, port: int, on: bool, source: str = "bridge") -> bool:
    return send_udp(host, port, {"type": "light", "on": bool(on), "source": source})


def send_panel_status(host: str, port: int, connected: bool, source: str = "bridge") -> bool:
    return send_udp(
        host, port, {"type": "panel", "connected": bool(connected), "source": source}
    )


class UdpStatusListener(threading.Thread):
    """Hintergrund-Thread: empfängt Status-Updates (auf dem Pi)."""

    def __init__(
        self,
        bind_host: str,
        port: int,
        on_message: Optional[MessageHandler] = None,
        name: str = "UdpStatusListener",
    ) -> None:
        super().__init__(name=name, daemon=True)
        self.bind_host = bind_host
        self.port = port
        self.on_message = on_message
        self._stop = threading.Event()
        self._sock: Optional[socket.socket] = None

    def stop(self) -> None:
        self._stop.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass

    def run(self) -> None:
        try:
            self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            self._sock.bind((self.bind_host, int(self.port)))
            self._sock.settimeout(0.5)
            logger.info("Status-Sync lauscht auf UDP %s:%s", self.bind_host, self.port)
        except OSError as exc:
            logger.error("Status-Sync Bind fehlgeschlagen: %s", exc)
            return

        while not self._stop.is_set():
            try:
                data, addr = self._sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                if self._stop.is_set():
                    break
                continue

            msg = decode_message(data)
            if msg is None:
                continue
            msg["_from"] = f"{addr[0]}:{addr[1]}"
            if self.on_message:
                try:
                    self.on_message(msg)
                except Exception:  # noqa: BLE001
                    logger.exception("Status-Sync Handler-Fehler")

        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
