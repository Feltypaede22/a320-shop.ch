"""UDP-Befehle vom Pi an den Haupt-PC (z. B. Shutdown)."""

from __future__ import annotations

import json
import logging
import socket
import threading
from typing import Callable, Optional

logger = logging.getLogger(__name__)


def send_pc_command(host: str, port: int, action: str) -> bool:
    payload = json.dumps(
        {"type": "cmd", "action": action},
        separators=(",", ":"),
    ).encode("utf-8")
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.sendto(payload, (host, int(port)))
        logger.info("PC-Befehl '%s' → %s:%s", action, host, port)
        return True
    except OSError as exc:
        logger.warning("PC-Befehl fehlgeschlagen: %s", exc)
        return False


class PcCommandListener(threading.Thread):
    """Läuft auf dem Windows-PC (Bridge) und empfängt Befehle."""

    def __init__(
        self,
        bind_host: str,
        port: int,
        on_shutdown: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(name="PcCommandListener", daemon=True)
        self.bind_host = bind_host
        self.port = port
        self.on_shutdown = on_shutdown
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
            logger.info("PC-Command lauscht auf UDP %s:%s", self.bind_host, self.port)
        except OSError as exc:
            logger.error("PC-Command Bind fehlgeschlagen: %s", exc)
            return

        while not self._stop.is_set():
            try:
                raw, _addr = self._sock.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                msg = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue
            if msg.get("type") != "cmd":
                continue
            action = str(msg.get("action") or "").lower()
            if action == "shutdown" and self.on_shutdown:
                try:
                    self.on_shutdown()
                except Exception:  # noqa: BLE001
                    logger.exception("Shutdown-Handler Fehler")
