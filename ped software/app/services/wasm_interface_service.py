"""Lifecycle + LVar-Push-Bridge für wasm_interface.WasmClientInterface."""

from __future__ import annotations

import sys
from pathlib import Path

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import logging
import threading
import time

from PySide6.QtCore import QObject, Signal

from app.services.sim_backend.wasm_push import emit_lvar_push, set_wasm_live

_log = logging.getLogger(__name__)


class _WasmSignals(QObject):
    data_received = Signal(str, float)


def bootstrap_wasm_interface() -> "WasmInterfaceService":
    """Startet den Hintergrund-Client aus wasm_interface.py (idempotent)."""
    service = WasmInterfaceService.instance()
    service.start()
    return service


def shutdown_wasm_interface() -> None:
    WasmInterfaceService.instance().shutdown()


class WasmInterfaceService:
    """Startet den direkten MobiFlight-WASM-Client im Hintergrund."""

    _instance: WasmInterfaceService | None = None
    _instance_lock = threading.Lock()

    @classmethod
    def instance(cls) -> WasmInterfaceService:
        with cls._instance_lock:
            if cls._instance is None:
                cls._instance = cls()
            return cls._instance

    def __init__(self) -> None:
        self._client = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._connected = False
        self._lock = threading.RLock()
        self._signals: _WasmSignals | None = None

    def _ensure_signals(self) -> _WasmSignals:
        if self._signals is None:
            self._signals = _WasmSignals()
            try:
                from PySide6.QtWidgets import QApplication

                app = QApplication.instance()
                if app is not None:
                    self._signals.moveToThread(app.thread())
            except Exception:
                pass
        return self._signals

    @property
    def data_received(self) -> Signal:
        return self._ensure_signals().data_received

    def _emit_data(self, name: str, value: float) -> None:
        self._ensure_signals().data_received.emit(name, value)

    def _set_connected(self, connected: bool) -> None:
        with self._lock:
            prev = self._connected
            self._connected = connected
        if prev == connected:
            return
        set_wasm_live(connected)
        self._emit_data("WASM_CONNECTED", 1.0 if connected else 0.0)

    @property
    def is_connected(self) -> bool:
        with self._lock:
            return self._connected and self._client is not None and self._client.connected

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(
                target=self._connect_loop,
                name="WasmInterfaceConnect",
                daemon=True,
            )
            self._thread.start()

    def shutdown(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)
        with self._lock:
            if self._client is not None:
                try:
                    self._client.disconnect()
                except Exception:
                    pass
                self._client = None
        self._set_connected(False)
        self._thread = None

    def subscribe_lvars(self, names: list[str], *, live_names: set[str] | None = None) -> bool:
        with self._lock:
            client = self._client
            connected = self._connected
        if not connected or client is None:
            return False
        return client.subscribe_lvars(names, live_names=live_names)

    def set_lvar(
        self,
        name: str,
        value: float,
        *,
        coalesce: bool = False,
        lane: str | None = None,
    ) -> bool:
        with self._lock:
            client = self._client
            connected = self._connected
        if not connected or client is None:
            return False
        try:
            client.set_lvar(name, value, coalesce=coalesce, lane=lane)
        except TypeError:
            try:
                client.set_lvar(name, value, coalesce=coalesce)
            except Exception:
                return False
        except Exception:
            return False
        return True

    def send_mf_command(
        self,
        command: str,
        *,
        settle_s: float = 0.0,
        lane: str | None = None,
    ) -> bool:
        # Default settle_s=0.0: LVar-Updates kommen async via wasm_push zurück.
        command = (command or "").strip()
        if not command:
            return False
        with self._lock:
            client = self._client
            connected = self._connected
        if not connected or client is None:
            return False
        try:
            return client.run_command(command, settle_s=settle_s, lane=lane)
        except TypeError:
            try:
                return client.run_command(command, settle_s=settle_s)
            except Exception:
                return False
        except Exception:
            return False

    def send_hevent(self, name: str) -> bool:
        event = name[2:] if name.startswith("H:") else name
        if self.send_mf_command(
            f"MF.SimVars.Set.1 (>H:{event})", lane="rmp"
        ):
            return True
        return self.send_mf_command(
            f"MF.SimVars.Set.1 (>H:{event},bool)", lane="rmp"
        )

    def run_pump(self, *, settle_s: float = 0.08) -> None:
        """Kurz warten bis MobiFlight-WASM LVar-Writes verarbeitet hat."""
        with self._lock:
            client = self._client
        if client is not None and hasattr(client, "run_pump"):
            client.run_pump(settle_s=settle_s)
            return
        if settle_s > 0:
            time.sleep(settle_s)

    def _connect_loop(self) -> None:
        from wasm_interface import WasmClientInterface, default_simconnect_dll_path

        dll_path = default_simconnect_dll_path()
        if not dll_path:
            _log.warning(
                "wasm_interface.py: SimConnect.dll nicht gefunden "
                "(MSFS 2024 SDK installieren)."
            )
            return

        _log.info("wasm_interface.py: starte MobiFlight-WASM-Client (wartet auf MSFS)…")
        logged_wait = False
        while not self._stop.is_set():
            client = WasmClientInterface(dll_path)
            try:
                if not client.connect(timeout_s=12.0):
                    raise RuntimeError("connect() returned False")
                client.add_value_handler(self._on_lvar_value)
                with self._lock:
                    self._client = client
                self._set_connected(True)
                try:
                    from app.services.mf_lanes import write_channels_label

                    if getattr(client, "_lane_cmd_cda", None):
                        channel = write_channels_label()
                    elif getattr(client, "_mf_client_ready", False):
                        channel = f"{getattr(client, '_mf_lvars_client', '') or 'PanelHub'}.Command"
                    else:
                        channel = "MobiFlight.Command (fallback)"
                except Exception:
                    channel = "PanelHub*.Command"
                _log.info(
                    "wasm_interface.py: MobiFlight-WASM Push verbunden "
                    "(writes → %s).",
                    channel,
                )
                logged_wait = False
                while not self._stop.is_set() and client.connected:
                    time.sleep(0.25)
            except Exception as exc:
                if not logged_wait:
                    _log.info(
                        "wasm_interface.py: MSFS noch nicht bereit (%s) — "
                        "verbinde erneut sobald Simulator läuft.",
                        exc,
                    )
                    logged_wait = True
                else:
                    _log.debug("wasm_interface.py: Verbindung fehlgeschlagen (%s)", exc)
            finally:
                with self._lock:
                    if self._client is client:
                        try:
                            client.disconnect()
                        except Exception:
                            pass
                        self._client = None
                    self._set_connected(False)
            # Schneller Reconnect ohne lange Pausen.
            if self._stop.wait(1.5):
                break

    def _on_lvar_value(self, sub_id: int, value: float) -> None:
        with self._lock:
            client = self._client
        if client is None:
            return
        name = client.lvar_name_for_sub_id(sub_id)
        if not name:
            return
        emit_lvar_push(name, value)
        # NOTE: Do NOT emit data_received for every LVar update.
        # LVar data is delivered to bridge workers via the wasm_push queue/drain
        # (emit_lvar_push above). Emitting data_received here flooded the UI
        # thread with ~3000 QMetaCallEvents/sec — one per LVar per sim frame.


if __name__ == "__main__":
    print(
        "wasm_interface_service.py ist kein eigenes Programm — starte skypanel.py …",
        flush=True,
    )
    from main import main

    raise SystemExit(main())
