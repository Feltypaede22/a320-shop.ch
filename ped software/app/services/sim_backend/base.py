"""Abstrakte Sim-Schnittstelle — WASM bevorzugt, SimConnect als Fallback."""

from __future__ import annotations

from typing import Protocol


class SimBackend(Protocol):
    name: str

    def connect(self) -> None:
        ...

    def disconnect(self) -> None:
        ...

    def ping(self) -> bool:
        ...

    def get_lvar(self, name: str) -> float | None:
        ...

    def get_lvar_fast(self, name: str, max_age: float = 0.04) -> float | None:
        ...

    def set_lvar(self, name: str, value: float) -> bool:
        ...

    def batch_get_lvars(self, names: list[str]) -> dict[str, float | None]:
        ...

    def send_hevent(self, name: str) -> bool:
        ...

    def get_simvar(self, name: str, units: str = "Number", index: int = 0) -> float | None:
        ...
