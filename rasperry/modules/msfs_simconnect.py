"""
MSFS SimConnect-Reader (nur Windows + laufendes MSFS).

Smart Reconnect: wartet auf MSFS-Prozess, verbindet/trennt sauber,
wirft keine Exceptions nach außen.
"""

from __future__ import annotations

import logging
from typing import Optional

from modules.flight_data import FlightData, derive_flight_phase

logger = logging.getLogger(__name__)

MSFS_PROCESS_NAMES = (
    "FlightSimulator.exe",
    "FlightSimulator2024.exe",
)


def is_msfs_running(process_names: tuple[str, ...] = MSFS_PROCESS_NAMES) -> bool:
    """True, wenn ein MSFS-Prozess läuft."""
    try:
        import psutil
    except ImportError:
        return True  # ohne psutil: Verbindungsversuch trotzdem erlauben

    targets = {n.lower() for n in process_names}
    try:
        for proc in psutil.process_iter(["name"]):
            name = (proc.info.get("name") or "").lower()
            if name in targets:
                return True
    except Exception:  # noqa: BLE001
        return False
    return False


class MsfsSimConnectReader:
    """Kapselt die optionale SimConnect-Python-API inkl. Reconnect."""

    def __init__(self) -> None:
        self._sm = None
        self._aq = None
        self._ok = False
        self._import_missing = False
        self._was_connected = False

    @property
    def connected(self) -> bool:
        return self._ok

    def connect(self) -> bool:
        if self._ok:
            return True
        if self._import_missing:
            return False

        try:
            from SimConnect import AircraftRequests, SimConnect  # type: ignore
        except ImportError:
            self._import_missing = True
            logger.warning("Paket 'SimConnect' fehlt – pip install SimConnect")
            return False

        if not is_msfs_running():
            return False

        try:
            self._sm = SimConnect()
            self._aq = AircraftRequests(self._sm, _time=0)
            self._ok = True
            if not self._was_connected:
                logger.info("SimConnect verbunden (MSFS erkannt)")
            self._was_connected = True
            return True
        except Exception as exc:  # noqa: BLE001
            logger.debug("SimConnect Connect fehlgeschlagen: %s", exc)
            self._soft_reset()
            return False

    def close(self) -> None:
        had = self._ok or self._sm is not None
        self._soft_reset()
        if had and self._was_connected:
            logger.info("SimConnect getrennt – warte auf MSFS…")
            self._was_connected = False

    def _soft_reset(self) -> None:
        self._ok = False
        self._aq = None
        if self._sm is not None:
            try:
                self._sm.exit()
            except Exception:  # noqa: BLE001
                pass
        self._sm = None

    def read(self) -> Optional[FlightData]:
        """Liest einen Snapshot oder None (kein Crash)."""
        try:
            if not is_msfs_running():
                if self._ok:
                    self.close()
                return None

            if not self._ok and not self.connect():
                return None

            assert self._aq is not None
            alt = self._get("PLANE_ALTITUDE")
            spd = self._get("AIRSPEED_INDICATED")
            hdg = self._get("PLANE_HEADING_DEGREES_TRUE")
            vs = self._get("VERTICAL_SPEED")
            on_gnd = self._get("SIM_ON_GROUND")

            # Sanity: wenn alle Kernwerte None → Verbindung tot
            if alt is None and spd is None and hdg is None:
                self.close()
                return None

            if hdg is not None and hdg < 7:
                hdg = hdg * 57.2957795
            if vs is not None and abs(vs) < 200:
                vs = vs * 60.0

            data = FlightData(
                connected=True,
                source="simconnect",
                altitude_ft=_f(alt),
                airspeed_kts=_f(spd),
                heading_deg=(_f(hdg) % 360) if hdg is not None else None,
                vertical_speed_fpm=_f(vs),
                ap_master=bool(self._get("AUTOPILOT_MASTER") or 0),
                ap_nav=bool(self._get("AUTOPILOT_NAV1_LOCK") or 0),
                ap_alt=bool(self._get("AUTOPILOT_ALTITUDE_LOCK") or 0),
                ap_app=bool(self._get("AUTOPILOT_APPROACH_HOLD") or 0),
                on_ground=bool(on_gnd) if on_gnd is not None else True,
            )
            data.phase = derive_flight_phase(data)
            return data
        except Exception as exc:  # noqa: BLE001
            logger.debug("SimConnect Read-Fehler: %s", exc)
            self.close()
            return None

    def _get(self, name: str):
        try:
            return self._aq.get(name)
        except Exception:  # noqa: BLE001
            return None


def _f(value) -> Optional[float]:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
