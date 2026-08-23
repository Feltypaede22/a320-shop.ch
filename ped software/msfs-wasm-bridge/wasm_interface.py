from __future__ import annotations

import collections
import logging
import os
import struct
import threading
import time
from ctypes import POINTER, Structure, byref, c_byte, c_void_p, cast, sizeof
from ctypes.wintypes import DWORD, HANDLE
from pathlib import Path
from typing import Callable, Optional

try:
    from SimConnect.Attributes import SimConnectDll
    from SimConnect.Constants import SIMCONNECT_UNUSED
    from SimConnect.Enum import (
        SIMCONNECT_CLIENT_DATA_PERIOD,
        SIMCONNECT_CLIENT_DATA_REQUEST_FLAG,
        SIMCONNECT_RECV_CLIENT_DATA,
    )
except ImportError:
    # Fallback for alternate package layouts.
    from SimConnect import SimConnectDll  # type: ignore
    from SimConnect.Constants import SIMCONNECT_UNUSED  # type: ignore
    from SimConnect.Enum import (  # type: ignore
        SIMCONNECT_CLIENT_DATA_PERIOD,
        SIMCONNECT_CLIENT_DATA_REQUEST_FLAG,
        SIMCONNECT_RECV_CLIENT_DATA,
    )

_log = logging.getLogger(__name__)


_WASM_CMD_NAME = b"MobiFlight.Command"
_WASM_LVARS_NAME = b"MobiFlight.LVars"
_WASM_RSP_NAME = b"MobiFlight.Response"
_WASM_BUF_SIZE = 1024
_WASM_LVARS_BUF_SIZE = 4096
_CDA_CMD_ID = 0x4D46_0001
_CDA_RSP_ID = 0x4D46_0002
_CDA_LVARS_ID = 0x4D46_0003
_DEF_CMD = 1
_DEF_RSP = 2
_REQ_RSP = 100
_LVAR_DEF_BASE = 1000
_PERIOD_VISUAL_FRAME = 2
_CREATE_DEFAULT = 0
_SET_DEFAULT = 0
_RECV_ID_CLIENT_DATA = 16
_RECV_ID_OPEN = 2
_RECV_OBJECT_DATA_HDR_SIZE = 40


def default_simconnect_dll_path() -> str | None:
    """MSFS SimConnect.dll path candidates for MSFS2020 and MSFS2024."""
    candidates = [
        Path(r"C:\MSFS 2024 SDK\SimConnect SDK\lib\SimConnect.dll"),
        Path(r"C:\MSFS SDK\SimConnect SDK\lib\SimConnect.dll"),
        Path(
            os.path.expandvars(
                r"%LOCALAPPDATA%\Packages\Microsoft.FlightSimulator_8wekyb3d8bbwe\LocalState\packages\microsoft-flight-simulator\SimConnect.dll"
            )
        ),
        Path(
            os.path.expandvars(
                r"%LOCALAPPDATA%\Packages\Microsoft.Limitless_8wekyb3d8bbwe\LocalState\packages\microsoft-limitless\SimConnect.dll"
            )
        ),
        Path(r"C:\Windows\System32\SimConnect.dll"),
        Path(r"C:\Program Files (x86)\Microsoft Games\Microsoft Flight Simulator 2024\SimConnect.dll"),
        Path(r"C:\Program Files (x86)\Steam\steamapps\common\Microsoft Flight Simulator\SimConnect.dll"),
    ]
    for path in candidates:
        if path.is_file():
            return str(path)
    env_path = os.environ.get("SIMCONNECT_DLL")
    if env_path and Path(env_path).is_file():
        return env_path
    return None


class _RecvHdr(Structure):
    _fields_ = [("dwSize", DWORD), ("dwVersion", DWORD), ("dwID", DWORD)]


class WasmClientInterface:
    """Low-latency Mobiflight WASM client using SimConnect ClientData push callbacks.

    This class mirrors the working callback and ClientData setup from the LED monitor
    reference so the main application can receive LVAR changes on-set instead of
    relying on a polling cache.
    """

    def __init__(self, dll_path: Optional[str], client_name: bytes = b"FDC_WASM_BRIDGE"):
        self._dll_path = dll_path
        self._client_name = client_name
        self._dll = None
        self._handle = None
        self._dispatch_cb = None
        self._cached_callback = None  # Keep callback alive across reconnects.
        self._dispatch_thread: Optional[threading.Thread] = None
        self._running = False
        self._connected = False
        self._pong_seen = False
        self._open_seen = False
        self._shared_handle = False  # True if using parent's SimConnect handle
        self._lock = threading.RLock()
        self._text_handlers: list[Callable[[str], None]] = []
        self._value_handlers: list[Callable[[int, float], None]] = []
        self._subscriptions: dict[int, str] = {}
        self._subscription_ids: dict[str, int] = {}
        self._write_queue: collections.deque[tuple[str, float]] = collections.deque(maxlen=512)
        self._queued_latest: dict[str, float] = {}
        self._queued_markers: set[str] = set()
        self._next_sub_id = 1

    @property
    def connected(self) -> bool:
        return bool(self._connected)

    def _log(self, msg: str) -> None:
        _log.info("%s", msg)

    def add_text_handler(self, handler: Callable[[str], None]) -> None:
        with self._lock:
            self._text_handlers.append(handler)

    def add_value_handler(self, handler: Callable[[int, float], None]) -> None:
        with self._lock:
            self._value_handlers.append(handler)

    def connect(self, timeout_s: float = 30.0, shared_dll=None, shared_handle=None) -> bool:
        """Connect to the WASM module via SimConnect ClientData.

        If shared_dll and shared_handle are provided (from a parent SimConnect
        connection), use them instead of opening a new connection.  This works
        around MSFS2024's limitation on multiple SimConnect connections per process.
        """
        if self._connected:
            return True

        if shared_dll is not None and shared_handle is not None:
            # Use the parent's existing SimConnect connection
            if not hasattr(shared_dll, "CallDispatch"):
                _log.error("Invalid shared SimConnect DLL object")
                return False
            if not hasattr(shared_handle, "value"):
                _log.error("Invalid shared SimConnect handle object")
                return False
            if getattr(shared_handle, "value", None) in (None, 0):
                _log.error("Shared SimConnect handle is null")
                return False
            self._log("Using shared SimConnect handle (MSFS2024 compat)")
            self._dll = shared_dll
            self._handle = shared_handle
            self._shared_handle = True
            self._pong_seen = True   # Assume parent already connected
            self._open_seen = True   # Parent already received OPEN
        else:
            if not self._dll_path:
                return False

            self._dll = SimConnectDll(self._dll_path)
            self._handle = HANDLE()
            hr = self._dll.Open(byref(self._handle), self._client_name, None, 0, 0, 0)
            hr_code = hr & 0xFFFFFFFF
            if hr_code:
                raise RuntimeError(f"SimConnect_Open failed hr=0x{hr_code:08X}")

        self._setup_client_data()
        self._dispatch_cb = self._make_dispatch_cb()

        if not self._shared_handle:
            try:
                self._send_cmd("MF.Ping")
                self._send_cmd("MF.DummyCmd")
                self._wait_for_pong(timeout_s=timeout_s)
            except RuntimeError as exc:
                _log.error("WASM connect failed: %s", exc)
                try:
                    if self._dll is not None and self._handle is not None:
                        self._dll.Close(self._handle)
                except Exception:
                    pass
                self._handle = None
                self._dll = None
                self._connected = False
                raise

        self._send_cmd("MF.Clients.Add.FenixPanel")
        # WASM-Kanal-SimVar-Liste leeren, damit unsere sub_id-Offsets exakt zur
        # WASM-Reihenfolge passen. Ohne Clear bleiben SimVars einer früheren
        # App-Sitzung im persistenten WASM-Modul stehen -> wir lesen an unseren
        # Offsets fremde LVar-Werte (z. B. alter Squawk 3521 im Backlight-LVar,
        # vertauschte Squawk-Readbacks). Das ruiniert die gesamte MSFS-Sync.
        self._send_cmd("MF.SimVars.Clear")
        with self._lock:
            self._subscriptions.clear()
            self._subscription_ids.clear()
            self._next_sub_id = 1

        self._running = True
        self._dispatch_thread = threading.Thread(target=self._dispatch_loop, daemon=True, name="WasmClientDispatch")
        self._dispatch_thread.start()
        self._connected = True
        return True

    def disconnect(self) -> None:
        self._running = False
        thread = self._dispatch_thread
        if thread and thread.is_alive():
            thread.join(timeout=1.0)
        self._dispatch_thread = None
        if not self._shared_handle:
            try:
                if self._dll is not None and self._handle is not None:
                    self._dll.Close(self._handle)
            except Exception:
                pass
        self._dispatch_cb = None
        self._cached_callback = None
        self._handle = None
        self._dll = None
        self._connected = False
        self._pong_seen = False
        self._open_seen = False
        with self._lock:
            self._subscriptions.clear()
            self._subscription_ids.clear()
            self._write_queue.clear()
            self._queued_latest.clear()
            self._queued_markers.clear()
            self._next_sub_id = 1

    def subscribe_lvar(self, lvar_name: str, *, live: bool = False) -> int:
        normalized = self._normalize_lvar_name(lvar_name)
        with self._lock:
            existing = self._subscription_ids.get(normalized)
            if existing is not None:
                if live:
                    self._register_lvar_live_request(existing)
                return existing
            sub_id = self._next_sub_id
            self._next_sub_id += 1
            self._subscription_ids[normalized] = sub_id
            self._subscriptions[sub_id] = normalized
        self._register_lvar_request(sub_id)
        if live:
            self._register_lvar_live_request(sub_id)
        add_target = normalized if normalized.startswith("(") else f"({normalized})"
        self._send_cmd(f"MF.SimVars.Add.{add_target}")
        return sub_id

    def subscribe_lvars(self, names: list[str], *, live_names: set[str] | None = None) -> bool:
        if not self._connected or not names:
            return False
        live = live_names or set()
        for name in names:
            key = self._normalize_lvar_name(name)
            self.subscribe_lvar(name, live=key in live)
        return True

    def lvar_name_for_sub_id(self, sub_id: int) -> str | None:
        with self._lock:
            return self._subscriptions.get(sub_id)

    def set_lvar(self, lvar_name: str, value: float, *, coalesce: bool = False) -> None:
        self.queue_set_lvar(lvar_name, value, coalesce=coalesce)
        self.flush_write()

    def clear_subscriptions(self) -> None:
        with self._lock:
            self._subscriptions.clear()
            self._subscription_ids.clear()
            self._next_sub_id = 1
        self._send_cmd("MF.SimVars.Clear")

    def queue_set_lvar(self, lvar_name: str, value: float, *, coalesce: bool = False) -> None:
        normalized = self._normalize_lvar_name(lvar_name)
        numeric_value = float(value)
        with self._lock:
            if coalesce:
                self._queued_latest[normalized] = numeric_value
                if normalized not in self._queued_markers:
                    self._queued_markers.add(normalized)
                    self._write_queue.append(("__LATEST__", normalized))
                return
            self._write_queue.append((normalized, numeric_value))

    def flush_write(self) -> bool:
        pending = self._pop_next_write()
        if pending is None:
            return False
        lvar_name, value = pending
        encoded_value = str(int(value)) if float(value).is_integer() else format(float(value), ".6g")
        self._send_cmd(f"MF.SimVars.Set.1 {encoded_value} (>{lvar_name})")
        return True

    def run_command(self, text: str, *, settle_s: float = 0.12) -> bool:
        """Befehl senden — Pumpen nur im Dispatch-Thread (kein CallDispatch von hier)."""
        if not self._connected or not text:
            return False
        with self._lock:
            self._send_cmd(text)
        if settle_s > 0:
            time.sleep(settle_s)
        return True

    def run_pump(self, *, settle_s: float = 0.08) -> None:
        """Legacy — nur noch kurz warten; Dispatch-Loop pumpt SimConnect."""
        if settle_s > 0:
            time.sleep(settle_s)

    def pump_once(self) -> None:
        if self._dll is None or self._handle is None or self._dispatch_cb is None:
            return
        self._dll.CallDispatch(self._handle, self._dispatch_cb, None)

    def _dispatch_loop(self) -> None:
        last_ping = time.monotonic()
        while self._running:
            try:
                self.pump_once()
                sent_write = self.flush_write()
                now = time.monotonic()
                if not sent_write and (now - last_ping) >= 5.0:
                    self._send_cmd("MF.Ping")
                    last_ping = now
                time.sleep(0.001)
            except Exception:
                time.sleep(0.01)

    def _pop_next_write(self) -> Optional[tuple[str, float]]:
        with self._lock:
            if not self._write_queue:
                return None
            item = self._write_queue.popleft()
            if isinstance(item, tuple) and len(item) == 2 and item[0] == "__LATEST__":
                _, lvar_name = item
                self._queued_markers.discard(lvar_name)
                value = self._queued_latest.pop(lvar_name, None)
                if value is None:
                    return None
                return lvar_name, float(value)
            if isinstance(item, tuple) and len(item) == 2:
                lvar_name, value = item
                return str(lvar_name), float(value)
        return None

    def _setup_client_data(self) -> None:
        assert self._dll is not None and self._handle is not None
        try:
            self._dll.MapClientDataNameToID(self._handle, _WASM_CMD_NAME, _CDA_CMD_ID)
            self._dll.MapClientDataNameToID(self._handle, _WASM_LVARS_NAME, _CDA_LVARS_ID)
            self._dll.MapClientDataNameToID(self._handle, _WASM_RSP_NAME, _CDA_RSP_ID)
            self._dll.CreateClientData(self._handle, _CDA_CMD_ID, _WASM_BUF_SIZE, _CREATE_DEFAULT)
            self._dll.CreateClientData(self._handle, _CDA_LVARS_ID, _WASM_LVARS_BUF_SIZE, _CREATE_DEFAULT)
            self._dll.CreateClientData(self._handle, _CDA_RSP_ID, _WASM_BUF_SIZE, _CREATE_DEFAULT)
            self._dll.AddToClientDataDefinition(self._handle, _DEF_CMD, 0, _WASM_BUF_SIZE, 0.0, 0xFFFFFFFF)
            self._dll.AddToClientDataDefinition(self._handle, _DEF_RSP, 0, _WASM_BUF_SIZE, 0.0, 0xFFFFFFFF)
            self._dll.RequestClientData(
                self._handle,
                _CDA_RSP_ID,
                _REQ_RSP,
                _DEF_RSP,
                _PERIOD_VISUAL_FRAME,
                0,
                0,
                0,
                0,
            )
        except Exception as exc:
            _log.error("ClientData setup failed: %s", exc)
            raise RuntimeError(f"Failed to setup SimConnect ClientData: {exc}") from exc

    def _register_lvar_request(self, sub_id: int) -> None:
        assert self._dll is not None and self._handle is not None
        definition_id = _LVAR_DEF_BASE + sub_id
        offset = (sub_id - 1) * 4
        try:
            self._dll.AddToClientDataDefinition(
                self._handle, definition_id, offset, 4, 0.0, SIMCONNECT_UNUSED
            )
            self._dll.RequestClientData(
                self._handle,
                _CDA_LVARS_ID,
                definition_id,
                definition_id,
                SIMCONNECT_CLIENT_DATA_PERIOD.SIMCONNECT_CLIENT_DATA_PERIOD_ONCE,
                0,
                0,
                0,
                0,
            )
            self._dll.RequestClientData(
                self._handle,
                _CDA_LVARS_ID,
                definition_id,
                definition_id,
                SIMCONNECT_CLIENT_DATA_PERIOD.SIMCONNECT_CLIENT_DATA_PERIOD_ON_SET,
                SIMCONNECT_CLIENT_DATA_REQUEST_FLAG.SIMCONNECT_CLIENT_DATA_REQUEST_FLAG_CHANGED,
                0,
                0,
                0,
            )
        except Exception as exc:
            _log.error("Failed to register LVAR request for sub_id %s: %s", sub_id, exc)
            raise

    def _register_lvar_live_request(self, sub_id: int) -> None:
        assert self._dll is not None and self._handle is not None
        definition_id = _LVAR_DEF_BASE + sub_id
        live_request_id = definition_id + 5000
        try:
            self._dll.RequestClientData(
                self._handle,
                _CDA_LVARS_ID,
                live_request_id,
                definition_id,
                SIMCONNECT_CLIENT_DATA_PERIOD.SIMCONNECT_CLIENT_DATA_PERIOD_VISUAL_FRAME,
                0,
                0,
                0,
                0,
            )
        except Exception as exc:
            _log.error("Failed to register live LVAR request for sub_id %s: %s", sub_id, exc)
            raise

    def _send_cmd(self, text: str) -> None:
        assert self._dll is not None and self._handle is not None
        buf = (c_byte * _WASM_BUF_SIZE)()
        encoded = text.encode("utf-8")
        if len(encoded) >= _WASM_BUF_SIZE:
            _log.warning("WASM command truncated: %s...", text[:80])
            encoded = encoded[: _WASM_BUF_SIZE - 1]
        for idx, value in enumerate(encoded):
            buf[idx] = value
        self._dll.SetClientData(
            self._handle,
            _CDA_CMD_ID,
            _DEF_CMD,
            _SET_DEFAULT,
            0,
            _WASM_BUF_SIZE,
            cast(buf, c_void_p),
        )

    def _wait_for_pong(self, timeout_s: float) -> None:
        deadline = time.monotonic() + timeout_s
        next_ping = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            self.pump_once()
            if self._pong_seen:
                return
            if time.monotonic() >= next_ping:
                self._send_cmd("MF.Ping")
                self._send_cmd("MF.DummyCmd")
                next_ping = time.monotonic() + 2.0
            time.sleep(0.01)
        _log.error("No MF.Pong received after %.1f seconds", timeout_s)
        raise RuntimeError(f"No MF.Pong received from WASM bridge (timeout: {timeout_s}s)")

    def _make_dispatch_cb(self):
        assert self._dll is not None
        if self._cached_callback is not None:
            return self._cached_callback

        @self._dll.DispatchProc
        def _callback(p_data, cb_data, _ctx):
            if p_data is None or cb_data < sizeof(_RecvHdr):
                return
            addr = cast(p_data, c_void_p).value
            if addr is None:
                return
            header = cast(p_data, POINTER(_RecvHdr)).contents
            recv_id = int(header.dwID)

            if recv_id == _RECV_ID_OPEN:
                self._open_seen = True
                return

            if recv_id != _RECV_ID_CLIENT_DATA:
                return

            client_data = cast(p_data, POINTER(SIMCONNECT_RECV_CLIENT_DATA)).contents
            request_id = int(client_data.dwRequestID)
            value = struct.unpack("<f", struct.pack("I", int(client_data.dwData[0])))[0]
            emit_sub_id = None
            with self._lock:
                sub_id = request_id - _LVAR_DEF_BASE
                if sub_id in self._subscriptions:
                    emit_sub_id = sub_id
                else:
                    live_sub_id = request_id - 5000 - _LVAR_DEF_BASE
                    if live_sub_id in self._subscriptions:
                        emit_sub_id = live_sub_id
            if emit_sub_id is not None:
                self._emit_value(emit_sub_id, value)
                return

            if request_id != _REQ_RSP or cb_data < (_RECV_OBJECT_DATA_HDR_SIZE + 1):
                return

            payload_addr = addr + _RECV_OBJECT_DATA_HDR_SIZE
            data = bytes((c_byte * _WASM_BUF_SIZE).from_address(payload_addr))
            nul = data.find(b"\x00")
            raw = data[:nul] if nul >= 0 else data
            if not any(raw):
                return
            text = raw.decode("utf-8", errors="ignore").strip()
            for line in text.splitlines():
                self._handle_text(line.strip())

        self._cached_callback = _callback
        return _callback

    def _handle_text(self, text: str) -> None:
        if not text:
            return
        if text == "MF.Pong":
            self._pong_seen = True
            return
        handlers = []
        with self._lock:
            handlers = list(self._text_handlers)
        for handler in handlers:
            try:
                handler(text)
            except Exception:
                pass

    def _emit_value(self, sub_id: int, value: float) -> None:
        handlers = []
        with self._lock:
            handlers = list(self._value_handlers)
        for handler in handlers:
            try:
                handler(sub_id, value)
            except Exception as exc:
                _log.error("Value handler error: %s", exc)

    @staticmethod
    def _normalize_lvar_name(lvar_name: str) -> str:
        s = str(lvar_name).strip()
        if s.startswith("(A:") or s.startswith("(H:"):
            return s
        if s.startswith("(L:"):
            inner = s[3:]
            end = inner.find(",")
            if end == -1:
                end = inner.find(")")
            token = inner[:end].strip() if end != -1 else inner.strip()
            return token if token.upper().startswith("L:") else f"L:{token}"
        if s.upper().startswith("L:"):
            comma = s.find(",")
            return s[:comma].strip() if comma != -1 else s
        return f"L:{s}"