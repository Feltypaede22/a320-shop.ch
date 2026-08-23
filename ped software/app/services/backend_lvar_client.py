"""LVar-Hilfsfunktionen auf jedem Sim-Backend (WASM oder SimConnect)."""

from __future__ import annotations

import time

from app.services.sim_backend.base import SimBackend


class BackendLvarClient:
    def __init__(self, backend: SimBackend) -> None:
        self._backend = backend
        self._cache: dict[str, float] = {}
        self._cache_time: dict[str, float] = {}

    def get(self, name: str) -> float | None:
        return self.get_fast(name, max_age=0.0)

    def get_fast(self, name: str, max_age: float = 0.04) -> float | None:
        return self._backend.get_lvar_fast(name, max_age=max_age)

    def set(self, name: str, value: float) -> bool:
        return self._backend.set_lvar(name, value)

    def toggle(self, name: str) -> bool:
        current = self.get_fast(name, max_age=0.0) or 0.0
        return self.set(name, 0.0 if int(bool(current)) else 1.0)

    def increment(self, name: str) -> bool:
        current = int(self.get_fast(name, max_age=0.0) or 0)
        return self.set(name, float(current + 1))

    def decrement(self, name: str) -> bool:
        current = int(self.get_fast(name, max_age=0.0) or 0)
        return self.set(name, float(current - 1))
