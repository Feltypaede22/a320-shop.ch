"""HTTP-Steuerung für Shelly Smart Plug (Gen1 relay / Gen2 Plus RPC)."""

from __future__ import annotations

import logging
import threading
from typing import Optional

import requests

import config

logger = logging.getLogger(__name__)


def _shelly_offline() -> bool:
    return bool(getattr(config, "OFFLINE_TEST_MODE", False))


def control_shelly(ip: str, turn_on: bool, timeout_s: float = 1.0) -> None:
    """
    Fire-and-Forget Shelly Gen2/Gen3 Switch.Set (non-blocking).
    URL: http://<ip>/rpc/Switch.Set?id=0&on=true|false
    Fehler werden verschluckt — GUI hängt nie.
    """
    if _shelly_offline():
        return
    host = (ip or getattr(config, "SHELLY_IP", "") or "").strip()
    if not host:
        return
    relay = int(getattr(config, "SHELLY_RELAY", 0))
    on_txt = "true" if turn_on else "false"
    url = f"http://{host}/rpc/Switch.Set?id={relay}&on={on_txt}"

    def _run() -> None:
        try:
            requests.get(url, timeout=timeout_s)
        except Exception:  # noqa: BLE001
            pass

    threading.Thread(target=_run, name="ShellyCtrl", daemon=True).start()


class ShellyController:
    """Steuert Shelly Relais / Switch (Gen1 oder Plus Gen2)."""

    def __init__(
        self,
        ip: str = config.SHELLY_IP,
        relay: int = config.SHELLY_RELAY,
        timeout: float = config.SHELLY_TIMEOUT_S,
        gen: int | None = None,
    ) -> None:
        self.ip = ip
        self.relay = relay
        self.timeout = timeout
        self.gen = int(gen if gen is not None else getattr(config, "SHELLY_GEN", 2))
        self._last_state: Optional[bool] = None

    def turn(self, on: bool) -> bool:
        """Schaltet ein/aus. True bei Erfolg."""
        if _shelly_offline():
            self._last_state = on
            return True
        try:
            if self.gen >= 2:
                ok = self._turn_gen2(on)
            else:
                ok = self._turn_gen1(on)
            if ok:
                self._last_state = on
                logger.info("Shelly %s (gen%s) -> %s", self.ip, self.gen, "on" if on else "off")
            return ok
        except Exception as exc:  # noqa: BLE001
            logger.warning("Shelly unerwarteter Fehler: %s", exc)
            return False

    def turn_on(self) -> bool:
        return self.turn(True)

    def turn_off(self) -> bool:
        return self.turn(False)

    def toggle(self) -> Optional[bool]:
        current = self.get_state()
        if current is None:
            ok = self.turn_on()
            return True if ok else None
        ok = self.turn(not current)
        return (not current) if ok else None

    def get_state(self) -> Optional[bool]:
        if _shelly_offline():
            return self._last_state
        try:
            if self.gen >= 2:
                return self._get_gen2()
            return self._get_gen1()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Shelly-Status unerwarteter Fehler: %s", exc)
            return None

    # --- Gen1: /relay/0?turn=on ---
    def _turn_gen1(self, on: bool) -> bool:
        action = "on" if on else "off"
        url = f"http://{self.ip}/relay/{self.relay}?turn={action}"
        try:
            response = requests.get(url, timeout=self.timeout)
            response.raise_for_status()
            return True
        except requests.RequestException as exc:
            logger.warning("Shelly Gen1 fehlgeschlagen (%s): %s", url, exc)
            return False

    def _get_gen1(self) -> Optional[bool]:
        url = f"http://{self.ip}/relay/{self.relay}"
        try:
            response = requests.get(url, timeout=self.timeout)
            response.raise_for_status()
            data = response.json()
            state = bool(data.get("ison", False))
            self._last_state = state
            return state
        except (requests.RequestException, ValueError) as exc:
            logger.warning("Shelly Gen1 Status nicht lesbar: %s", exc)
            return self._last_state

    # --- Gen2 Plus: /rpc/Switch.Set ---
    def _turn_gen2(self, on: bool) -> bool:
        url = f"http://{self.ip}/rpc/Switch.Set"
        params = {"id": self.relay, "on": "true" if on else "false"}
        try:
            response = requests.get(url, params=params, timeout=self.timeout)
            response.raise_for_status()
            return True
        except requests.RequestException as exc:
            logger.warning("Shelly Gen2 fehlgeschlagen (%s): %s", url, exc)
            # Fallback Gen1 (manche Firmwares)
            return self._turn_gen1(on)

    def _get_gen2(self) -> Optional[bool]:
        url = f"http://{self.ip}/rpc/Switch.GetStatus"
        params = {"id": self.relay}
        try:
            response = requests.get(url, params=params, timeout=self.timeout)
            response.raise_for_status()
            data = response.json()
            state = bool(data.get("output", data.get("ison", False)))
            self._last_state = state
            return state
        except (requests.RequestException, ValueError) as exc:
            logger.warning("Shelly Gen2 Status nicht lesbar: %s", exc)
            return self._get_gen1()
