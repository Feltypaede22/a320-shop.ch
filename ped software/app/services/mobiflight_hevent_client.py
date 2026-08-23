"""H:Event-Sender via FSUIPC7 WASM und optional MobiFlight.Command."""

from __future__ import annotations

import ctypes
import logging
import pathlib
import subprocess
import threading
import time

_log = logging.getLogger(__name__)

_DLL_PATH = pathlib.Path(r"C:\MSFS 2024 SDK\SimConnect SDK\lib\SimConnect.dll")

_CD_ID_CALCCODE: int = 51
_DEF_ID_CALCCODE: int = 51
_CALC_CODE_SIZE: int = 1024

_CD_ID_MFCMD: int = 52
_DEF_ID_MFCMD: int = 52
_MF_CMD_SIZE: int = 256


def _fsuipc7_process_running() -> bool:
    try:
        import psutil
        for proc in psutil.process_iter(['name']):
            try:
                name = proc.info['name']
                if name and name.lower() == "fsuipc7.exe":
                    return True
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                pass
        return False
    except Exception:
        return False


class FsuipcHeventClient:
    """Sendet H:Events via FSUIPC7 WASM Calculator-Code (FSUIPC_CalcCode CDA)."""

    def __init__(self) -> None:
        self._dll: ctypes.CDLL | None = None
        self._handle = ctypes.c_void_p(0)
        self._ready = False
        self._primed = False
        self._lock = threading.Lock()

    @property
    def is_ready(self) -> bool:
        return self._ready

    def connect(self) -> bool:
        if not _fsuipc7_process_running():
            _log.debug("FSUIPC7: FSUIPC7.exe nicht gefunden")
            return False

        try:
            dll = ctypes.CDLL(str(_DLL_PATH))
        except OSError as exc:
            _log.debug("FSUIPC7: SimConnect.dll nicht ladbar: %s", exc)
            return False

        _setup_dll_sigs(dll)

        handle = ctypes.c_void_p(0)
        hr = dll.SimConnect_Open(ctypes.byref(handle), b"FenixPanel_FSUIPC", None, 0, None, 0)
        if hr != 0:
            _log.debug("FSUIPC7: SimConnect_Open fehlgeschlagen: 0x%08X", hr & 0xFFFFFFFF)
            return False

        hr = dll.SimConnect_MapClientDataNameToID(handle, b"FSUIPC_CalcCode", _CD_ID_CALCCODE)
        if hr != 0:
            _log.debug("FSUIPC7: Map CalcCode fehlgeschlagen: 0x%08X", hr & 0xFFFFFFFF)
            dll.SimConnect_Close(handle)
            return False

        hr = dll.SimConnect_AddToClientDataDefinition(
            handle, _DEF_ID_CALCCODE, 0, _CALC_CODE_SIZE, ctypes.c_float(0.0), 0
        )
        if hr != 0:
            _log.debug("FSUIPC7: AddToClientDataDefinition fehlgeschlagen: 0x%08X", hr & 0xFFFFFFFF)
            dll.SimConnect_Close(handle)
            return False

        self._dll = dll
        self._handle = handle
        self._ready = True
        self._prime_channel()
        return True

    def _prime_channel(self) -> None:
        if self._primed or not self._ready or self._dll is None:
            return
        self._execute_code("(>A:SIM ON GROUND, Bool)")
        self._primed = True

    def send_hevent(self, event_name: str) -> bool:
        if not self._ready or self._dll is None:
            return False
        name = event_name[2:] if event_name.startswith("H:") else event_name
        return self._execute_code(f"(>H:{name})")

    def execute_calc(self, code: str) -> bool:
        """Führt FSUIPC-Calculator-Code aus (z. B. Fenix LVar ++)."""
        return self._execute_code(code)

    def _execute_code(self, code: str) -> bool:
        if not self._ready or self._dll is None:
            return False

        raw = code.encode("utf-8")
        size = min(len(raw), _CALC_CODE_SIZE - 1)
        buf = ctypes.create_string_buffer(_CALC_CODE_SIZE)
        buf.raw = raw[:size] + b"\x00" * (_CALC_CODE_SIZE - size)

        with self._lock:
            if not self._ready:
                return False
            hr = self._dll.SimConnect_SetClientData(
                self._handle,
                _CD_ID_CALCCODE,
                _DEF_ID_CALCCODE,
                0,
                0,
                _CALC_CODE_SIZE,
                ctypes.cast(buf, ctypes.c_void_p),
            )
            if hr == 0:
                self._pump_dispatch()
        if hr != 0:
            _log.debug("FSUIPC7: SetClientData CalcCode fehlgeschlagen: 0x%08X", hr & 0xFFFFFFFF)
        return hr == 0

    def _pump_dispatch(self) -> None:
        if self._dll is None or not self._handle.value:
            return
        p_data = ctypes.c_void_p(0)
        cb_data = ctypes.c_uint32(0)
        deadline = time.monotonic() + 0.2
        while time.monotonic() < deadline:
            hr = self._dll.SimConnect_GetNextDispatch(
                self._handle,
                ctypes.byref(p_data),
                ctypes.byref(cb_data),
            )
            if hr != 0:
                break

    def close(self) -> None:
        with self._lock:
            if self._handle and self._dll:
                try:
                    self._dll.SimConnect_Close(self._handle)
                except Exception:
                    pass
            self._handle = ctypes.c_void_p(0)
            self._ready = False
            self._primed = False
            self._dll = None


class MobiflightCommandHeventClient:
    """Fallback: MobiFlight.Command Kanal (mobiflight-event-module)."""

    def __init__(self) -> None:
        self._dll: ctypes.CDLL | None = None
        self._handle = ctypes.c_void_p(0)
        self._ready = False
        self._lock = threading.Lock()

    @property
    def is_ready(self) -> bool:
        return self._ready

    def connect(self) -> bool:
        try:
            dll = ctypes.CDLL(str(_DLL_PATH))
        except OSError:
            return False
        _setup_dll_sigs(dll)
        handle = ctypes.c_void_p(0)
        hr = dll.SimConnect_Open(ctypes.byref(handle), b"FenixPanel_MF", None, 0, None, 0)
        if hr != 0:
            return False
        hr = dll.SimConnect_MapClientDataNameToID(handle, b"MobiFlight.Command", _CD_ID_MFCMD)
        if hr != 0:
            dll.SimConnect_Close(handle)
            return False
        hr = dll.SimConnect_AddToClientDataDefinition(
            handle, _DEF_ID_MFCMD, 0, _MF_CMD_SIZE, ctypes.c_float(0.0), 0
        )
        if hr != 0:
            dll.SimConnect_Close(handle)
            return False
        self._dll = dll
        self._handle = handle
        self._ready = True
        self._send_raw(b"MF.Clients.Add.FenixPanel")
        return True

    def send_hevent(self, event_name: str) -> bool:
        if not self._ready or self._dll is None:
            return False
        name = event_name[2:] if event_name.startswith("H:") else event_name
        cmd = f"MF.SimVars.Set.1 (>H:{name})"
        return self._send_raw(cmd.encode("utf-8"))

    def execute_calc(self, code: str) -> bool:
        if not self._ready or self._dll is None or not code:
            return False
        cmd = f"MF.SimVars.Set.1 {code.strip()}"
        return self._send_raw(cmd.encode("utf-8"))

    def _send_raw(self, raw: bytes) -> bool:
        buf = ctypes.create_string_buffer(_MF_CMD_SIZE)
        size = min(len(raw), _MF_CMD_SIZE - 1)
        buf.raw = raw[:size] + b"\x00" * (_MF_CMD_SIZE - size)
        with self._lock:
            if not self._ready or self._dll is None:
                return False
            hr = self._dll.SimConnect_SetClientData(
                self._handle,
                _CD_ID_MFCMD,
                _DEF_ID_MFCMD,
                0,
                0,
                _MF_CMD_SIZE,
                ctypes.cast(buf, ctypes.c_void_p),
            )
        return hr == 0

    def close(self) -> None:
        with self._lock:
            if self._handle and self._dll:
                try:
                    self._dll.SimConnect_Close(self._handle)
                except Exception:
                    pass
            self._handle = ctypes.c_void_p(0)
            self._ready = False
            self._dll = None


MobiFlightHeventClient = FsuipcHeventClient


def _setup_dll_sigs(dll: ctypes.CDLL) -> None:
    c_int = ctypes.c_int32
    c_uint = ctypes.c_uint32
    c_float = ctypes.c_float
    c_vp = ctypes.c_void_p
    c_cp = ctypes.c_char_p

    dll.SimConnect_Open.restype = c_int
    dll.SimConnect_Open.argtypes = [ctypes.POINTER(c_vp), c_cp, c_vp, c_uint, c_vp, c_uint]

    dll.SimConnect_MapClientDataNameToID.restype = c_int
    dll.SimConnect_MapClientDataNameToID.argtypes = [c_vp, c_cp, c_uint]

    dll.SimConnect_AddToClientDataDefinition.restype = c_int
    dll.SimConnect_AddToClientDataDefinition.argtypes = [c_vp, c_uint, c_uint, c_uint, c_float, c_uint]

    dll.SimConnect_SetClientData.restype = c_int
    dll.SimConnect_SetClientData.argtypes = [c_vp, c_uint, c_uint, c_uint, c_uint, c_uint, c_vp]

    dll.SimConnect_GetNextDispatch.restype = c_int
    dll.SimConnect_GetNextDispatch.argtypes = [c_vp, ctypes.POINTER(c_vp), ctypes.POINTER(c_uint)]

    dll.SimConnect_Close.restype = c_int
    dll.SimConnect_Close.argtypes = [c_vp]
