"""UDP-Transport für MSFS-Telemetrie (PC → Raspberry Pi)."""

from __future__ import annotations

import json
import logging
import socket
import threading
import time
from typing import Callable, Optional

from modules.flight_data import FlightData, derive_flight_phase, offline_flight_data

logger = logging.getLogger(__name__)


def flight_to_payload(data: FlightData) -> dict:
    return {
        "type": "flight",
        "connected": data.connected,
        "source": data.source,
        "altitude_ft": data.altitude_ft,
        "airspeed_kts": data.airspeed_kts,
        "heading_deg": data.heading_deg,
        "vertical_speed_fpm": data.vertical_speed_fpm,
        "ap_master": data.ap_master,
        "ap_nav": data.ap_nav,
        "ap_alt": data.ap_alt,
        "ap_app": data.ap_app,
        "on_ground": data.on_ground,
        "phase": data.phase,
        "ts": time.time(),
    }


def payload_to_flight(msg: dict) -> FlightData:
    data = FlightData(
        connected=bool(msg.get("connected", True)),
        source=str(msg.get("source") or "udp"),
        altitude_ft=_opt_float(msg.get("altitude_ft")),
        airspeed_kts=_opt_float(msg.get("airspeed_kts")),
        heading_deg=_opt_float(msg.get("heading_deg")),
        vertical_speed_fpm=_opt_float(msg.get("vertical_speed_fpm")),
        ap_master=bool(msg.get("ap_master")),
        ap_nav=bool(msg.get("ap_nav")),
        ap_alt=bool(msg.get("ap_alt")),
        ap_app=bool(msg.get("ap_app")),
        on_ground=bool(msg.get("on_ground", True)),
        phase=str(msg.get("phase") or "OFFLINE"),
    )
    if data.connected and data.phase in ("", "OFFLINE"):
        data.phase = derive_flight_phase(data)
    return data


def send_flight_udp(host: str, port: int, data: FlightData) -> bool:
    try:
        payload = json.dumps(flight_to_payload(data), separators=(",", ":")).encode("utf-8")
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.sendto(payload, (host, int(port)))
        return True
    except OSError as exc:
        logger.debug("Flight-UDP Send fehlgeschlagen: %s", exc)
        return False


class FlightUdpReceiver(threading.Thread):
    """Empfängt FlightData-Pakete und hält den letzten Stand."""

    def __init__(self, bind_host: str, port: int) -> None:
        super().__init__(name="FlightUdpReceiver", daemon=True)
        self.bind_host = bind_host
        self.port = port
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._latest: FlightData = offline_flight_data()
        self._latest_ts = 0.0
        self._sock: Optional[socket.socket] = None

    def latest(self, max_age_s: float = 1.5) -> Optional[FlightData]:
        with self._lock:
            if time.time() - self._latest_ts > max_age_s:
                return None
            return self._latest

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
            self._sock.settimeout(0.4)
            logger.info("Flight-UDP lauscht auf %s:%s", self.bind_host, self.port)
        except OSError as exc:
            logger.error("Flight-UDP Bind fehlgeschlagen: %s", exc)
            return

        while not self._stop.is_set():
            try:
                raw, _addr = self._sock.recvfrom(8192)
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                msg = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue
            if msg.get("type") != "flight":
                continue
            data = payload_to_flight(msg)
            data.source = "udp"
            with self._lock:
                self._latest = data
                self._latest_ts = time.time()


def _opt_float(value) -> Optional[float]:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
