"""H-Event-Zugriff über WASM oder SimConnect."""

from __future__ import annotations

from app.services.sim_backend.base import SimBackend


class BackendHeventClient:
    def __init__(self, backend: SimBackend) -> None:
        self._backend = backend

    def send(self, name: str) -> bool:
        return self._backend.send_hevent(name)
