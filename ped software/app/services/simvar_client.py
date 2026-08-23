"""Direkter A: SimVar-Zugriff (z. B. Potentiometer für Backlight)."""

from __future__ import annotations

from SimConnect.RequestList import Request


class SimVarClient:
    def __init__(self, simconnect) -> None:
        self._sm = simconnect
        self._handles: dict[str, Request] = {}

    def get(self, name: str, units: str = "Number") -> float | None:
        handle = self._handle(name, units)
        if handle is None:
            return None
        value = handle.value
        if value is None:
            return None
        return float(value)

    def _handle(self, name: str, units: str) -> Request | None:
        key = f"{name}|{units}"
        if key not in self._handles:
            request = Request(
                (name.encode(), units.encode()),
                self._sm,
                _settable=False,
                _time=2,
                _attemps=2,
            )
            if not request._deff_test():
                return None
            self._handles[key] = request
        return self._handles[key]
