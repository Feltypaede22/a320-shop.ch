"""SimVar-Zugriff über WASM oder SimConnect."""

from __future__ import annotations

from app.services.sim_backend.base import SimBackend


class BackendSimVarClient:
    def __init__(self, backend: SimBackend) -> None:
        self._backend = backend

    def get(self, name: str, units: str = "Number") -> float | None:
        if ":" in name:
            base, index_text = name.rsplit(":", 1)
            try:
                index = int(index_text)
            except ValueError:
                base = name
                index = 0
            else:
                return self._backend.get_simvar(base, units, index)
        return self._backend.get_simvar(name, units, 0)
