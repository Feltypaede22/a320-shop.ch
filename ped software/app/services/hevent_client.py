"""SimConnect H-Events (Fenix / MSFS Custom Events)."""

from __future__ import annotations


class HeventClient:
    def __init__(self, simconnect) -> None:
        self._sm = simconnect
        self._events: dict[str, object] = {}

    def send(self, name: str) -> bool:
        key = name if name.startswith("H:") else f"H:{name}"
        event = self._events.get(key)
        if event is None:
            event = self._sm.map_to_sim_event(key.encode())
            if event is None:
                return False
            self._events[key] = event
        return bool(self._sm.send_event(event))
