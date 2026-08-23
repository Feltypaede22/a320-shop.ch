"""H:Events via fenix-panel-bridge WASM (fsEventsHEventCall).

Startet bei Bedarf den Python Bridge-Host und nutzt CommBus nur wenn
das WASM-Modul antwortet (kein 2s-Timeout pro Taste wenn WASM fehlt).
"""

from __future__ import annotations

import logging
import subprocess
import sys
import threading
import time
from pathlib import Path

_log = logging.getLogger(__name__)

_BRIDGE_SCRIPT = Path(__file__).resolve().parent / "sim_backend" / "python_bridge_host.py"


class WasmHeventClient:
    def __init__(self, port: int = 28765) -> None:
        self._port = port
        self._client = None
        self._host_process: subprocess.Popen | None = None
        self._ready = False
        self._wasm_live = False
        self._lock = threading.Lock()
        self._logged_mode = False

    @property
    def is_ready(self) -> bool:
        return self._ready and self._wasm_live

    @property
    def mode_label(self) -> str:
        if self._wasm_live:
            return "fenix-panel-bridge WASM"
        if self._ready:
            return "Bridge-Host (WASM nicht geladen)"
        return "nicht verfügbar"

    def connect(self) -> bool:
        from app.services.sim_backend.wasm_client import WasmBridgeClient

        with self._lock:
            if self._ready and self._client is not None:
                return self._wasm_live

            client = WasmBridgeClient(host="127.0.0.1", port=self._port, timeout=0.8)
            try:
                client.connect()
            except OSError:
                self._ensure_bridge_host()
                deadline = time.monotonic() + 6.0
                while time.monotonic() < deadline:
                    try:
                        client.connect()
                        break
                    except OSError:
                        time.sleep(0.4)
                else:
                    self._ready = False
                    self._wasm_live = False
                    return False

            try:
                if not client.ping():
                    self._ready = False
                    self._wasm_live = False
                    return False
            except (ConnectionError, OSError, TimeoutError):
                self._ready = False
                self._wasm_live = False
                return False

            self._client = client
            self._ready = True
            self._wasm_live = self._probe_wasm(client)
            if self._wasm_live and not self._logged_mode:
                self._logged_mode = True
                _log.info("H:Events via %s", self.mode_label)
            return self._wasm_live

    def send_hevent(self, event_name: str) -> bool:
        if not self.is_ready or self._client is None:
            return False
        key = event_name[2:] if event_name.startswith("H:") else event_name
        with self._lock:
            if not self.is_ready or self._client is None:
                return False
            try:
                return self._client.send_hevent(key)
            except (ConnectionError, OSError, TimeoutError) as exc:
                _log.debug("WASM H:Event fehlgeschlagen: %s", exc)
                self._wasm_live = False
                return False

    def get_lvar(self, name: str) -> float | None:
        if not self.is_ready or self._client is None:
            return None
        with self._lock:
            if not self.is_ready or self._client is None:
                return None
            try:
                return self._client.get_lvar(name)
            except (ConnectionError, OSError, TimeoutError) as exc:
                _log.debug("WASM LVar-Lesen fehlgeschlagen: %s", exc)
                self._wasm_live = False
                return None

    def get_lvar_fast(self, name: str, max_age: float = 0.04) -> float | None:
        if not self.is_ready or self._client is None:
            return None
        with self._lock:
            if not self.is_ready or self._client is None:
                return None
            try:
                return self._client.get_lvar_fast(name, max_age=max_age)
            except (ConnectionError, OSError, TimeoutError) as exc:
                _log.debug("WASM LVar-Lesen fehlgeschlagen: %s", exc)
                self._wasm_live = False
                return None

    def set_lvar(self, name: str, value: float) -> bool:
        if not self.is_ready or self._client is None:
            return False
        with self._lock:
            if not self.is_ready or self._client is None:
                return False
            try:
                return self._client.set_lvar(name, value)
            except (ConnectionError, OSError, TimeoutError) as exc:
                _log.debug("WASM LVar-Schreiben fehlgeschlagen: %s", exc)
                self._wasm_live = False
                return False

    def batch_get_lvars(self, names: list[str]) -> dict[str, float | None]:
        if not self.is_ready or self._client is None:
            return {}
        with self._lock:
            if not self.is_ready or self._client is None:
                return {}
            try:
                return self._client.batch_get_lvars(names)
            except (ConnectionError, OSError, TimeoutError) as exc:
                _log.debug("WASM LVar-Batch fehlgeschlagen: %s", exc)
                self._wasm_live = False
                return {}

    def close(self) -> None:
        with self._lock:
            self._client = None
            self._ready = False
            self._wasm_live = False
            proc = self._host_process
            self._host_process = None
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    def _ensure_bridge_host(self) -> None:
        if self._host_process is not None and self._host_process.poll() is None:
            return
        if not _BRIDGE_SCRIPT.exists():
            return
        self._host_process = subprocess.Popen(
            [sys.executable, str(_BRIDGE_SCRIPT), str(self._port)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        time.sleep(0.6)

    @staticmethod
    def _probe_wasm(client) -> bool:
        """Prüft ob fenix-panel-bridge WASM auf CommBus antwortet."""
        from app.services.sim_backend.wasm_push import wait_for_wasm, wasm_live

        try:
            client.request({"op": "subscribe_wasm"})
        except Exception:
            pass
        if wait_for_wasm(2.0) or wasm_live():
            return True
        try:
            response = client.request({"op": "wasm_ping"}, timeout=1.2)
            return bool(response.get("ok")) and bool(response.get("wasm"))
        except (ConnectionError, OSError, TimeoutError, ValueError):
            return False
