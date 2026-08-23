"""Direkter LVAR-Zugriff für Fenix — schnelle Reads für LEDs, Cache für Toggles."""

from __future__ import annotations

import time

from SimConnect.RequestList import Request


class LvarClient:
    def __init__(self, simconnect) -> None:
        self._sm = simconnect
        self._write_handles: dict[str, Request] = {}
        self._read_handles: dict[str, Request] = {}
        self._failed_keys: set[str] = set()  # LVars, die nicht existieren
        self._cache: dict[str, float] = {}
        self._cache_time: dict[str, float] = {}

    def get(self, name: str) -> float | None:
        return self._read(name, max_age=0.0)

    def get_fast(self, name: str, max_age: float = 0.04) -> float | None:
        return self._read(name, max_age=max_age)

    def set(self, name: str, value: float) -> bool:
        key = self._key(name)
        handle = self._write_handle(key)
        if handle is None:
            return False
        handle.value = float(value)
        self._cache[key] = float(value)
        self._cache_time[key] = time.monotonic()
        return True

    def toggle(self, name: str) -> bool:
        key = self._key(name)
        if key not in self._cache:
            self.get_fast(name, max_age=0.0)
        current = self._cache.get(key, 0.0)
        return self.set(name, 0.0 if int(bool(current)) else 1.0)

    def increment(self, name: str) -> bool:
        key = self._key(name)
        if key not in self._cache:
            self.get_fast(name, max_age=0.0)
        current = int(self._cache.get(key, 0.0))
        return self.set(name, float(current + 1))

    def decrement(self, name: str) -> bool:
        key = self._key(name)
        if key not in self._cache:
            self.get_fast(name, max_age=0.0)
        current = int(self._cache.get(key, 0.0))
        return self.set(name, float(current - 1))

    def _read(self, name: str, max_age: float) -> float | None:
        key = self._key(name)
        now = time.monotonic()
        if max_age > 0 and key in self._cache:
            if now - self._cache_time.get(key, 0.0) <= max_age:
                return self._cache[key]

        handle = self._read_handle(key)
        if handle is None:
            return self._cache.get(key)

        value = handle.value
        if value is None:
            return self._cache.get(key)

        self._cache[key] = float(value)
        self._cache_time[key] = now
        return float(value)

    def _key(self, name: str) -> str:
        key = name if name.startswith("L:") else f"L:{name}"
        comma = key.find(",")
        if comma != -1:
            key = key[:comma].strip()
        return key

    def _write_handle(self, key: str) -> Request | None:
        if key in self._failed_keys:
            return None
        if key not in self._write_handles:
            request = Request(
                (key.encode(), b"number"),
                self._sm,
                _settable=True,
                _time=2,
                _attemps=2,
            )
            if not request._deff_test():
                self._failed_keys.add(key)
                return None
            self._write_handles[key] = request
        return self._write_handles[key]

    def _read_handle(self, key: str) -> Request | None:
        if key in self._failed_keys:
            return None
        if key not in self._read_handles:
            request = Request(
                (key.encode(), b"number"),
                self._sm,
                _settable=False,
                _time=2,
                _attemps=2,
            )
            if not request._deff_test():
                self._failed_keys.add(key)
                return None
            self._read_handles[key] = request
        return self._read_handles[key]
