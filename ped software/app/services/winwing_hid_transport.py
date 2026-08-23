"""Low-level Winwing MCDU HID transport (Windows-native + hidapi fallback)."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from enum import Enum
from threading import Lock

from app.services.winwing_mcdu import HID_REPORT_ID, HID_REPORT_SIZE
from app.services.winwing_mcdu_protocol import build_probe_packet

_HID_ENUM_CACHE: dict[tuple[int, int], tuple[float, list[dict]]] = {}
_HID_ENUM_CACHE_TTL_S = 3.0
_HID_FALLBACK_COOLDOWN_S = 15.0
_HID_FALLBACK_LAST: dict[int, float] = {}

GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
FILE_SHARE_READ = 0x00000001
FILE_SHARE_WRITE = 0x00000002
OPEN_EXISTING = 3
ERROR_IO_PENDING = 997
WAIT_TIMEOUT = 0x00000102
WAIT_OBJECT_0 = 0x00000000
INVALID_HANDLE_VALUE = -1
MAX_HID_READ_ERRORS = 5


def safe_hid_enumerate(vendor_id: int = 0, product_id: int = 0) -> list[dict]:
    """HID-Geräte auflisten — gecacht, ohne teuren Vollscan bei jedem Aufruf."""
    import time

    try:
        import hid
    except ImportError:
        return []

    cache_key = (vendor_id, product_id)
    now = time.monotonic()
    cached = _HID_ENUM_CACHE.get(cache_key)
    if cached is not None and now - cached[0] <= _HID_ENUM_CACHE_TTL_S:
        return list(cached[1])

    entries: list[dict] = []
    seen_paths: set[bytes] = set()

    def _collect(raw_entries) -> None:
        for entry in raw_entries:
            path = entry.get("path")
            if not path or path in seen_paths:
                continue
            seen_paths.add(path)
            entries.append(entry)

    try:
        _collect(hid.enumerate(vendor_id, product_id))
    except OSError:
        pass

    if vendor_id and not entries:
        last_fallback = _HID_FALLBACK_LAST.get(vendor_id, 0.0)
        if now - last_fallback >= _HID_FALLBACK_COOLDOWN_S:
            _HID_FALLBACK_LAST[vendor_id] = now
            try:
                for entry in hid.enumerate(0, 0):
                    if entry.get("vendor_id") != vendor_id:
                        continue
                    if product_id and entry.get("product_id") != product_id:
                        continue
                    _collect([entry])
            except OSError:
                pass

    _HID_ENUM_CACHE[cache_key] = (now, entries)
    return list(entries)


class WriteEncoding(str, Enum):
    OUTPUT_REPORT_ID = "output_report_id"


@dataclass(frozen=True)
class HidCaps:
    input_report_length: int
    output_report_length: int
    usage_page: int = 0
    usage: int = 0


@dataclass(frozen=True)
class HidTransportState:
    backend: str
    write_encoding: WriteEncoding
    input_report_length: int
    output_report_length: int


def normalize_input_report(data: bytes) -> bytes:
    """Normalize inbound reports to the parser's 64-byte layout."""
    if (
        len(data) >= 2
        and data[0] == 0x00
        and data[1] == HID_REPORT_ID
    ):
        return data[1:]
    return data


class WinwingHidTransport:
    """Single HID handle for concurrent read + write."""

    def __init__(self) -> None:
        self._backend: _HidBackend | None = None
        self._write_encoding = WriteEncoding.OUTPUT_REPORT_ID
        self._write_lock = Lock()

    @property
    def is_open(self) -> bool:
        return self._backend is not None

    @property
    def state(self) -> HidTransportState | None:
        if self._backend is None:
            return None
        caps = self._backend.caps
        return HidTransportState(
            backend=self._backend.name,
            write_encoding=self._write_encoding,
            input_report_length=caps.input_report_length,
            output_report_length=caps.output_report_length,
        )

    def open(self, device_path: bytes) -> HidTransportState:
        self.close()
        errors: list[str] = []

        try:
            backend = _HidApiBackend()
            backend.open(device_path)
            self._verify_write_path(backend)
            self._backend = backend
            return self.state  # type: ignore[return-value]
        except OSError as exc:
            errors.append(f"hidapi: {exc}")

        if sys.platform == "win32":
            try:
                backend = _WindowsHidBackend()
                backend.open(device_path)
                self._verify_write_path(backend)
                self._backend = backend
                return self.state  # type: ignore[return-value]
            except OSError as exc:
                errors.append(f"win32: {exc}")

        detail = "; ".join(errors) if errors else "unbekannter Fehler"
        raise OSError(
            f"MCDU HID konnte nicht beschreibbar geöffnet werden ({detail})"
        )

    def close(self) -> None:
        if self._backend is not None:
            self._backend.close()
            self._backend = None

    def read(self, timeout_ms: int = 50) -> bytes | None:
        if self._backend is None:
            raise RuntimeError("HID transport is not open")
        data = self._backend.read(timeout_ms)
        if not data:
            return None
        return normalize_input_report(data)

    def write_packet(self, packet: bytes) -> int:
        if self._backend is None:
            raise RuntimeError("HID transport is not open")
        if len(packet) != HID_REPORT_SIZE:
            raise ValueError(
                f"HID packet must be {HID_REPORT_SIZE} bytes, got {len(packet)}"
            )

        with self._write_lock:
            return self._backend.write(packet)

    def write_output_report(self, payload: bytes) -> int:
        """Sendet ein HID-Output-Report mit null Report-ID-Präfix (0x00).

        Für Geräte ohne nummerierte Output-Reports (wie WinWing FCU) muss
        das erste Byte 0x00 (null Report-ID) sein, gefolgt von 64 Byte Daten.
        Die Gesamtlänge ist 65 Bytes (Report-ID + Daten).
        """
        if self._backend is None:
            raise RuntimeError("HID transport is not open")
        if len(payload) != HID_REPORT_SIZE:
            raise ValueError(
                f"FCU payload must be {HID_REPORT_SIZE} bytes, got {len(payload)}"
            )
        wire = bytes([0x00]) + payload
        with self._write_lock:
            return self._backend.write(wire)

    def _verify_write_path(self, backend: _HidBackend) -> None:
        wire = build_probe_packet()
        try:
            written = backend.write(wire)
        except OSError as exc:
            raise OSError(f"HID write probe failed: {exc}") from exc
        if written < 0:
            raise OSError(f"HID write probe failed (return code {written})")


class _HidBackend:
    name = "base"

    @property
    def caps(self) -> HidCaps:
        raise NotImplementedError

    def open(self, device_path: bytes) -> None:
        raise NotImplementedError

    def close(self) -> None:
        raise NotImplementedError

    def read(self, timeout_ms: int) -> bytes | None:
        raise NotImplementedError

    def write(self, wire_packet: bytes) -> int:
        raise NotImplementedError


class _HidApiBackend(_HidBackend):
    name = "hidapi"

    def __init__(self) -> None:
        self._device = None
        self._caps = HidCaps(
            input_report_length=HID_REPORT_SIZE,
            output_report_length=HID_REPORT_SIZE,
        )

    @property
    def caps(self) -> HidCaps:
        return self._caps

    def open(self, device_path: bytes) -> None:
        try:
            import hid
        except ImportError as exc:
            raise OSError("hidapi fehlt") from exc

        device = hid.device()
        device.open_path(device_path)
        try:
            device.set_nonblocking(False)
        except (AttributeError, OSError):
            pass

        self._device = device
        self._caps = HidCaps(
            input_report_length=HID_REPORT_SIZE,
            output_report_length=HID_REPORT_SIZE,
        )

    def close(self) -> None:
        if self._device is not None:
            try:
                self._device.close()
            except OSError:
                pass
            self._device = None

    def read(self, timeout_ms: int) -> bytes | None:
        if self._device is None:
            raise RuntimeError("hidapi device is closed")
        data = self._device.read(self._caps.input_report_length, timeout_ms=timeout_ms)
        if not data:
            return None
        return bytes(data)

    def write(self, wire_packet: bytes) -> int:
        if self._device is None:
            raise RuntimeError("hidapi device is closed")
        if len(wire_packet) not in (HID_REPORT_SIZE, HID_REPORT_SIZE + 1):
            raise ValueError(
                f"Wire packet must be {HID_REPORT_SIZE} or {HID_REPORT_SIZE + 1} bytes, "
                f"got {len(wire_packet)}"
            )
        return int(self._device.write(bytes(wire_packet)))


class _WindowsHidBackend(_HidBackend):
    name = "win32"

    def __init__(self) -> None:
        self._handle = None
        self._read_event = None
        self._caps = HidCaps(
            input_report_length=HID_REPORT_SIZE,
            output_report_length=HID_REPORT_SIZE,
        )
        self._kernel32 = None
        self._hid = None

    @property
    def caps(self) -> HidCaps:
        return self._caps

    def open(self, device_path: bytes) -> None:
        import ctypes
        from ctypes import wintypes

        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._hid = ctypes.WinDLL("hid", use_last_error=True)

        kernel32 = self._kernel32
        hid_dll = self._hid

        CreateFileW = kernel32.CreateFileW
        CreateFileW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.LPVOID,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.HANDLE,
        ]
        CreateFileW.restype = wintypes.HANDLE

        CloseHandle = kernel32.CloseHandle
        CloseHandle.argtypes = [wintypes.HANDLE]
        CloseHandle.restype = wintypes.BOOL

        GetLastError = kernel32.GetLastError
        GetLastError.restype = wintypes.DWORD

        WaitForSingleObject = kernel32.WaitForSingleObject
        WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        WaitForSingleObject.restype = wintypes.DWORD

        CancelIoEx = kernel32.CancelIoEx
        CancelIoEx.argtypes = [wintypes.HANDLE, wintypes.LPVOID]
        CancelIoEx.restype = wintypes.BOOL

        CreateEventW = kernel32.CreateEventW
        CreateEventW.argtypes = [
            wintypes.LPVOID,
            wintypes.BOOL,
            wintypes.BOOL,
            wintypes.LPCWSTR,
        ]
        CreateEventW.restype = wintypes.HANDLE

        class OVERLAPPED(ctypes.Structure):
            _fields_ = [
                ("Internal", ctypes.POINTER(ctypes.c_ulong)),
                ("InternalHigh", ctypes.POINTER(ctypes.c_ulong)),
                ("Offset", wintypes.DWORD),
                ("OffsetHigh", wintypes.DWORD),
                ("hEvent", wintypes.HANDLE),
            ]

        class HIDP_CAPS(ctypes.Structure):
            _fields_ = [
                ("Usage", ctypes.c_ushort),
                ("UsagePage", ctypes.c_ushort),
                ("InputReportByteLength", ctypes.c_ushort),
                ("OutputReportByteLength", ctypes.c_ushort),
                ("FeatureReportByteLength", ctypes.c_ushort),
                ("Reserved", ctypes.c_ushort * 17),
                ("NumberLinkCollectionNodes", ctypes.c_ushort),
                ("NumberInputButtonCaps", ctypes.c_ushort),
                ("NumberInputValueCaps", ctypes.c_ushort),
                ("NumberInputDataIndices", ctypes.c_ushort),
                ("NumberOutputButtonCaps", ctypes.c_ushort),
                ("NumberOutputValueCaps", ctypes.c_ushort),
                ("NumberOutputDataIndices", ctypes.c_ushort),
                ("NumberFeatureButtonCaps", ctypes.c_ushort),
                ("NumberFeatureValueCaps", ctypes.c_ushort),
                ("NumberFeatureDataIndices", ctypes.c_ushort),
            ]

        HidD_GetPreparsedData = hid_dll.HidD_GetPreparsedData
        HidD_GetPreparsedData.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_void_p)]
        HidD_GetPreparsedData.restype = wintypes.BOOL

        HidD_FreePreparsedData = hid_dll.HidD_FreePreparsedData
        HidD_FreePreparsedData.argtypes = [ctypes.c_void_p]
        HidD_FreePreparsedData.restype = wintypes.BOOL

        HidP_GetCaps = hid_dll.HidP_GetCaps
        HidP_GetCaps.argtypes = [ctypes.c_void_p, ctypes.POINTER(HIDP_CAPS)]
        HidP_GetCaps.restype = ctypes.c_uint

        path_text = device_path.decode("utf-8")
        handle = CreateFileW(
            path_text,
            GENERIC_READ | GENERIC_WRITE,
            FILE_SHARE_READ | FILE_SHARE_WRITE,
            None,
            OPEN_EXISTING,
            0,
            None,
        )
        if handle in (None, wintypes.HANDLE(INVALID_HANDLE_VALUE).value):
            raise OSError(f"CreateFileW failed (error {GetLastError()})")

        preparsed = ctypes.c_void_p()
        if not HidD_GetPreparsedData(handle, ctypes.byref(preparsed)):
            CloseHandle(handle)
            raise OSError(f"HidD_GetPreparsedData failed (error {GetLastError()})")

        caps = HIDP_CAPS()
        status = HidP_GetCaps(preparsed, ctypes.byref(caps))
        HidD_FreePreparsedData(preparsed)
        if status != 0x00110000:
            CloseHandle(handle)
            raise OSError(f"HidP_GetCaps failed (status 0x{status:08X})")

        read_event = CreateEventW(None, True, False, None)
        if not read_event:
            CloseHandle(handle)
            raise OSError(f"CreateEventW failed (error {GetLastError()})")

        self._handle = handle
        self._read_event = read_event
        self._OVERLAPPED = OVERLAPPED
        self._caps = HidCaps(
            input_report_length=max(1, int(caps.InputReportByteLength)),
            output_report_length=max(1, int(caps.OutputReportByteLength)),
            usage_page=int(caps.UsagePage),
            usage=int(caps.Usage),
        )

    def close(self) -> None:
        if self._kernel32 is not None:
            CloseHandle = self._kernel32.CloseHandle
            if self._read_event:
                CloseHandle(self._read_event)
                self._read_event = None
            if self._handle:
                CloseHandle(self._handle)
                self._handle = None
        self._kernel32 = None
        self._hid = None

    def read(self, timeout_ms: int) -> bytes | None:
        if self._handle is None or self._kernel32 is None:
            raise RuntimeError("win32 HID handle is closed")

        import ctypes
        from ctypes import wintypes

        kernel32 = self._kernel32
        GetLastError = kernel32.GetLastError
        WaitForSingleObject = kernel32.WaitForSingleObject
        CancelIoEx = kernel32.CancelIoEx

        buffer = (ctypes.c_ubyte * self._caps.input_report_length)()
        transferred = wintypes.DWORD(0)
        overlapped = self._OVERLAPPED()
        overlapped.hEvent = self._read_event
        kernel32.ResetEvent(self._read_event)

        success = kernel32.ReadFile(
            self._handle,
            ctypes.byref(buffer),
            self._caps.input_report_length,
            ctypes.byref(transferred),
            ctypes.byref(overlapped),
        )
        if success:
            return bytes(buffer[: transferred.value or self._caps.input_report_length])

        if GetLastError() != ERROR_IO_PENDING:
            raise OSError(f"ReadFile failed (error {GetLastError()})")

        wait_result = WaitForSingleObject(self._read_event, max(0, int(timeout_ms)))
        if wait_result == WAIT_TIMEOUT:
            CancelIoEx(self._handle, ctypes.byref(overlapped))
            return None
        if wait_result != WAIT_OBJECT_0:
            CancelIoEx(self._handle, ctypes.byref(overlapped))
            raise OSError(f"WaitForSingleObject failed (code {wait_result})")

        if not kernel32.GetOverlappedResult(
            self._handle,
            ctypes.byref(overlapped),
            ctypes.byref(transferred),
            False,
        ):
            raise OSError(f"GetOverlappedResult failed (error {GetLastError()})")

        return bytes(buffer[: transferred.value or self._caps.input_report_length])

    def write(self, wire_packet: bytes) -> int:
        if self._handle is None or self._kernel32 is None:
            raise RuntimeError("win32 HID handle is closed")
        nbytes = len(wire_packet)
        if nbytes not in (HID_REPORT_SIZE, HID_REPORT_SIZE + 1):
            raise ValueError(
                f"WriteFile expects {HID_REPORT_SIZE} or {HID_REPORT_SIZE + 1} bytes, "
                f"got {nbytes}"
            )

        import ctypes
        from ctypes import wintypes

        GetLastError = self._kernel32.GetLastError
        transferred = wintypes.DWORD(0)
        buffer = (ctypes.c_ubyte * nbytes).from_buffer_copy(wire_packet)

        if not self._kernel32.WriteFile(
            self._handle,
            ctypes.byref(buffer),
            nbytes,
            ctypes.byref(transferred),
            None,
        ):
            raise OSError(f"WriteFile failed (error {GetLastError()})")

        return int(transferred.value)
