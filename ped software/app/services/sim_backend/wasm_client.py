"""TCP-Client für den nativen WASM Bridge Host."""

from __future__ import annotations

import json
import queue
import socket
import threading
import time
from pathlib import Path

from app.services.sim_backend.wasm_push import handle_lvar_push_payload, set_wasm_live


class WasmBridgeClient:
    def __init__(self, host: str = "127.0.0.1", port: int = 28765, timeout: float = 2.0) -> None:
        self._host = host
        self._port = port
        self._timeout = timeout
        self._socket: socket.socket | None = None
        self._lock = threading.Lock()
        self._cache: dict[str, float] = {}
        self._cache_time: dict[str, float] = {}
        self._response_q: queue.Queue[dict] = queue.Queue()
        self._reader_thread: threading.Thread | None = None
        self._reader_stop = threading.Event()

    @property
    def is_connected(self) -> bool:
        return self._socket is not None

    def connect(self) -> None:
        self.disconnect()
        sock = socket.create_connection((self._host, self._port), timeout=self._timeout)
        sock.settimeout(self._timeout)
        self._socket = sock
        self._reader_stop.clear()
        self._reader_thread = threading.Thread(
            target=self._reader_loop,
            name="wasm-bridge-reader",
            daemon=True,
        )
        self._reader_thread.start()
        try:
            self.request({"op": "subscribe_wasm"})
        except Exception:
            pass

    def disconnect(self) -> None:
        self._reader_stop.set()
        if self._reader_thread is not None:
            self._reader_thread.join(timeout=1.0)
        self._reader_thread = None
        if self._socket is not None:
            try:
                self._socket.close()
            except OSError:
                pass
        self._socket = None
        while True:
            try:
                self._response_q.get_nowait()
            except queue.Empty:
                break

    def _reader_loop(self) -> None:
        pending = b""
        sock = self._socket
        if sock is None:
            return
        sock.settimeout(0.2)
        while not self._reader_stop.is_set():
            try:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                pending += chunk
            except socket.timeout:
                continue
            except OSError:
                break

            while b"\n" in pending:
                line, pending = pending.split(b"\n", 1)
                line = line.strip()
                if not line:
                    continue
                try:
                    payload = json.loads(line.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    continue
                op = str(payload.get("op", "") or "")
                if op == "wasm_status":
                    set_wasm_live(bool(payload.get("wasm")) and bool(payload.get("ok")))
                    continue
                if op == "lvar_push":
                    handle_lvar_push_payload(payload)
                    now = time.monotonic()
                    for entry in payload.get("values", []):
                        if not isinstance(entry, list) or len(entry) < 2:
                            continue
                        key = str(entry[0])
                        if not key.startswith("L:"):
                            key = f"L:{key}"
                        try:
                            self._cache[key] = float(entry[1])
                            self._cache_time[key] = now
                        except (TypeError, ValueError):
                            continue
                    continue
                self._response_q.put(payload)

    def request(self, payload: dict, *, timeout: float | None = None) -> dict:
        wait_timeout = self._timeout if timeout is None else timeout
        with self._lock:
            if self._socket is None:
                raise ConnectionError("WASM bridge host not connected")
            while True:
                try:
                    self._response_q.get_nowait()
                except queue.Empty:
                    break
            line = json.dumps(payload, separators=(",", ":")) + "\n"
            self._socket.sendall(line.encode("utf-8"))
            try:
                return self._response_q.get(timeout=wait_timeout)
            except queue.Empty as exc:
                raise TimeoutError("WASM bridge host response timeout") from exc

    def ping(self) -> bool:
        response = self.request({"op": "ping"})
        return bool(response.get("ok"))

    def wasm_ping(self) -> bool:
        response = self.request({"op": "wasm_ping"}, timeout=1.2)
        live = bool(response.get("ok")) and bool(response.get("wasm"))
        set_wasm_live(live)
        return live

    def subscribe_lvars(self, names: list[str]) -> bool:
        normalized = [name if name.startswith("L:") else f"L:{name}" for name in names]
        if not normalized:
            return False
        response = self.request({"op": "subscribe_lvars", "names": normalized})
        return bool(response.get("ok"))

    def get_lvar(self, name: str) -> float | None:
        response = self.request({"op": "get_lvar", "name": name})
        if not response.get("ok"):
            return None
        value = response.get("value")
        return float(value) if value is not None else None

    def get_lvar_fast(self, name: str, max_age: float = 0.04) -> float | None:
        key = name if name.startswith("L:") else f"L:{name}"
        now = time.monotonic()
        if max_age > 0 and key in self._cache:
            if now - self._cache_time.get(key, 0.0) <= max_age:
                return self._cache[key]
        value = self.get_lvar(key)
        if value is not None:
            self._cache[key] = value
            self._cache_time[key] = now
        return value

    def set_lvar(self, name: str, value: float) -> bool:
        key = name if name.startswith("L:") else f"L:{name}"
        response = self.request({"op": "set_lvar", "name": key, "value": float(value)})
        ok = bool(response.get("ok"))
        if ok:
            self._cache[key] = float(value)
            self._cache_time[key] = time.monotonic()
        return ok

    def batch_get_lvars(self, names: list[str]) -> dict[str, float | None]:
        normalized = [name if name.startswith("L:") else f"L:{name}" for name in names]
        if not normalized:
            return {}
        response = self.request({"op": "batch_get", "names": normalized})
        result: dict[str, float | None] = {}
        now = time.monotonic()
        for entry in response.get("values", []):
            if not isinstance(entry, list) or len(entry) < 2:
                continue
            key = str(entry[0])
            if len(entry) >= 3 and not entry[2]:
                result[key] = None
                continue
            try:
                value = float(entry[1])
            except (TypeError, ValueError):
                value = None
            result[key] = value
            if value is not None:
                self._cache[key] = value
                self._cache_time[key] = now
        return result

    def send_hevent(self, name: str) -> bool:
        key = name if name.startswith("H:") else f"H:{name}"
        response = self.request({"op": "send_hevent", "name": key})
        return bool(response.get("ok"))

    def get_simvar(self, name: str, units: str = "Number", index: int = 0) -> float | None:
        response = self.request(
            {
                "op": "get_avar",
                "name": name,
                "unit": units,
                "index": index,
            }
        )
        if not response.get("ok"):
            return None
        value = response.get("value")
        return float(value) if value is not None else None


def default_bridge_host_path() -> Path:
    root = Path(__file__).resolve().parents[3]
    release = root / "msfs-bridge-host" / "build" / "Release" / "fcp-bridge-host.exe"
    if release.exists():
        return release
    debug = root / "msfs-bridge-host" / "build" / "Debug" / "fcp-bridge-host.exe"
    return debug
