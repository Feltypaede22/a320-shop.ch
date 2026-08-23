"""WASM-basierter Sim-Zugriff über den nativen Bridge Host."""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

from app.services.sim_backend.simconnect_backend import _parse_lvar_calc_code
from app.services.sim_backend.wasm_client import WasmBridgeClient, default_bridge_host_path
from app.services.sim_backend.wasm_push import reset as reset_wasm_push
from app.services.sim_backend.wasm_push import wait_for_wasm, wasm_live


def _kill_stale_bridge_hosts(port: int) -> None:
    """Beendet alte Bridge-Host-Prozesse auf dem gleichen Port."""
    if sys.platform != "win32":
        return
    try:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                (
                    f"$port = {int(port)}; "
                    "Get-NetTCPConnection -LocalPort $port -ErrorAction SilentlyContinue | "
                    "Select-Object -ExpandProperty OwningProcess -Unique | "
                    "ForEach-Object { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue }"
                ),
            ],
            capture_output=True,
            text=True,
            timeout=8,
            creationflags=creationflags,
        )
    except (OSError, subprocess.TimeoutExpired):
        pass
    time.sleep(0.3)


def _default_python_bridge_host_path() -> Path:
    """Pfad zum Python-Bridge-Host-Script."""
    return Path(__file__).resolve().parent / "python_bridge_host.py"


from app.services.msfs_paths import find_fenix_panel_bridge_wasm


def _community_wasm_path() -> Path:
    path = find_fenix_panel_bridge_wasm()
    if path is not None:
        return path
    return (
        Path.home()
        / "AppData/Local/Packages/Microsoft.Limitless_8wekyb3d8bbwe/LocalCache/Packages/Community/fenix-panel-bridge/modules/FenixPanelBridge.wasm"
    )


class WasmSimBackend:
    name = "wasm"
    lvar_route = "fenix-panel-bridge WASM"

    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 28765,
        bridge_host_path: Path | None = None,
        auto_start_host: bool = True,
    ) -> None:
        self._client = WasmBridgeClient(host=host, port=port)
        self._bridge_host_path = bridge_host_path or default_bridge_host_path()
        self._auto_start_host = auto_start_host
        self._host_process: subprocess.Popen | None = None
        self._wasm_live = False

    @property
    def wasm_lvars_ready(self) -> bool:
        return self._wasm_live

    def connect(self, *, quick: bool = False) -> None:
        if self._auto_start_host:
            self._ensure_bridge_host()
        reset_wasm_push()
        last_error: Exception | None = None
        # quick=True: max ~2s — darf UI/Bridge-Start nie blockieren
        wait_secs = 0.8 if quick else 6.0
        attempts = 1 if quick else 4
        for attempt in range(attempts):
            try:
                self._client.connect()
                if not self._client.ping():
                    raise ConnectionError("Bridge-Host antwortet nicht auf ping.")
                if wait_for_wasm(wait_secs) or wasm_live():
                    self._wasm_live = True
                    return
                if self._client.wasm_ping():
                    self._wasm_live = True
                    return
                wasm_file = _community_wasm_path()
                if wasm_file is None or not Path(wasm_file).is_file():
                    raise ConnectionError(
                        "FenixPanelBridge.wasm fehlt im MSFS Community-Ordner "
                        "(fenix-panel-bridge/modules/)."
                    )
                raise ConnectionError(
                    "fenix-panel-bridge WASM antwortet nicht — MSFS/Package laden."
                )
            except Exception as exc:
                last_error = exc
                try:
                    self._client.disconnect()
                except Exception:
                    pass
                if quick:
                    break
                time.sleep(0.4)
        self._wasm_live = False
        if last_error:
            raise ConnectionError(str(last_error)) from last_error
        raise ConnectionError("WASM bridge host nicht erreichbar.")

    def subscribe_lvars(
        self, names: list[str], *, live_names: set[str] | None = None
    ) -> bool:
        # Nur eigener fenix-panel-bridge-Pfad (TCP → CommBus) — kein MobiFlight nötig.
        _ = live_names
        return self._client.subscribe_lvars(names)

    def disconnect(self) -> None:
        self._wasm_live = False
        reset_wasm_push()
        self._client.disconnect()
        if self._host_process is not None:
            try:
                self._host_process.terminate()
                self._host_process.wait(timeout=2)
            except Exception:
                try:
                    self._host_process.kill()
                except Exception:
                    pass
            self._host_process = None

    def ping(self) -> bool:
        try:
            return self._client.ping()
        except Exception:
            return False

    def get_lvar(self, name: str) -> float | None:
        return self._client.get_lvar(name)

    def get_lvar_fast(self, name: str, max_age: float = 0.04) -> float | None:
        return self._client.get_lvar_fast(name, max_age=max_age)

    def set_lvar(self, name: str, value: float) -> bool:
        return self._client.set_lvar(name, value)

    def batch_get_lvars(self, names: list[str]) -> dict[str, float | None]:
        return self._client.batch_get_lvars(names)

    def send_hevent(self, name: str) -> bool:
        return self._client.send_hevent(name)

    def get_simvar(self, name: str, units: str = "Number", index: int = 0) -> float | None:
        return self._client.get_simvar(name, units=units, index=index)

    def send_lvar_calc_code(self, code: str) -> bool:
        parsed = _parse_lvar_calc_code(code)
        if parsed is not None:
            lvar_name, lvar_value = parsed
            return self.set_lvar(lvar_name, lvar_value)
        stripped = (code or "").strip()
        if "++" in stripped or "--" in stripped:
            target = _extract_calc_target(stripped)
            if target is None:
                return False
            # Fenix E_PED_* (RMP-Encoder) ignoriert absolute set_lvar — kein Fake-Erfolg.
            t = (target or "").upper()
            if "E_PED_" in t or t.startswith("L:E_PED_"):
                return False
            current = self.get_lvar(target)
            if current is None:
                current = 0.0
            delta = 1.0 if "++" in stripped else -1.0
            return self.set_lvar(target, float(current) + delta)
        return False

    def send_calc_code(self, code: str) -> bool:
        return self.send_lvar_calc_code(code)

    def _ensure_bridge_host(self) -> None:
        if self._client.is_connected:
            return
        if self._host_process is not None and self._host_process.poll() is None:
            return

        port_arg = str(self._client._port)

        # Python-Host: Retry + lokales ping/wasm_ping (robuster als C++-Exe)
        _kill_stale_bridge_hosts(self._client._port)
        py_script = _default_python_bridge_host_path()
        if py_script.exists():
            cmd = [sys.executable, str(py_script), port_arg]
        elif self._bridge_host_path.exists():
            cmd = [str(self._bridge_host_path), port_arg]
        else:
            return

        self._host_process = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        time.sleep(0.8)  # Python-Host braucht etwas länger zum Starten


def _extract_calc_target(code: str) -> str | None:
    import re

    match = re.search(r"\(>L:([^)]+)\)", code, re.IGNORECASE)
    if not match:
        return None
    return f"L:{match.group(1).strip()}"
