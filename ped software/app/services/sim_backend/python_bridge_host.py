"""Python CommBus bridge host — ersetzt fcp-bridge-host.exe.

Lädt SimConnect.dll aus dem MSFS 2024 SDK, verbindet sich mit MSFS,
abonniert CommBus-Events vom WASM-Modul (fenix-panel-bridge) und
leitet JSON-Kommandos vom TCP-Client über CommBus weiter.
"""

from __future__ import annotations

import ctypes
import json
import queue
import socket
import sys
import time

# ── SimConnect-Konstanten ─────────────────────────────────────────────────────
_RECV_ID_COMM_BUS: int = 43          # SIMCONNECT_RECV_ID_COMM_BUS (enum-Wert)
_BROADCAST_TO_WASM: int = 1 << 1     # SIMCONNECT_COMM_BUS_BROADCAST_TO_WASM = 2
_COMM_BUS_EVENT_ID: int = 1          # beliebige Event-ID für die Subscription
_REQUEST_EVENT = b"FCP_BRIDGE_REQ"
_RESPONSE_EVENT = b"FCP_BRIDGE_RSP"
_PUSH_EVENT = b"FCP_BRIDGE_PUSH"

# Offset innerhalb SIMCONNECT_RECV_COMM_BUS wo rgData beginnt
# RECV (12) + LIST_TEMPLATE (16) + uEventID (4) = 32 Bytes Header
_COMM_BUS_DATA_OFFSET: int = 32


def _resolve_simconnect_dll() -> str:
    """Gleiche Suche wie wasm_interface — nicht nur hardcodierter SDK-Pfad."""
    try:
        from wasm_interface import default_simconnect_dll_path

        found = default_simconnect_dll_path()
        if found:
            return found
    except Exception:
        pass
    return r"C:\MSFS 2024 SDK\SimConnect SDK\lib\SimConnect.dll"


def _load_dll() -> ctypes.CDLL:
    dll = ctypes.CDLL(_resolve_simconnect_dll())

    dll.SimConnect_Open.argtypes = [
        ctypes.POINTER(ctypes.c_void_p),  # HANDLE* phSimConnect
        ctypes.c_char_p,                   # LPCSTR szName
        ctypes.c_void_p,                   # HWND hWnd
        ctypes.c_uint32,                   # DWORD UserEventWin32
        ctypes.c_void_p,                   # HANDLE hEventHandle
        ctypes.c_uint32,                   # DWORD ConfigIndex
    ]
    dll.SimConnect_Open.restype = ctypes.c_long

    dll.SimConnect_Close.argtypes = [ctypes.c_void_p]
    dll.SimConnect_Close.restype = ctypes.c_long

    dll.SimConnect_GetNextDispatch.argtypes = [
        ctypes.c_void_p,                    # HANDLE hSimConnect
        ctypes.POINTER(ctypes.c_void_p),    # SIMCONNECT_RECV** ppData
        ctypes.POINTER(ctypes.c_uint32),    # DWORD* pcbData
    ]
    dll.SimConnect_GetNextDispatch.restype = ctypes.c_long

    dll.SimConnect_SubscribeToCommBusEvent.argtypes = [
        ctypes.c_void_p,   # HANDLE hSimConnect
        ctypes.c_uint32,   # SIMCONNECT_CLIENT_EVENT_ID EventID
        ctypes.c_char_p,   # const char* EventName
    ]
    dll.SimConnect_SubscribeToCommBusEvent.restype = ctypes.c_long

    dll.SimConnect_CallCommBusEvent.argtypes = [
        ctypes.c_void_p,   # HANDLE hSimConnect
        ctypes.c_char_p,   # const char* EventName
        ctypes.c_uint32,   # SIMCONNECT_COMM_BUS_BROADCAST_TO BroadcastTo
        ctypes.c_uint32,   # DWORD BufferSize
        ctypes.c_char_p,   # const char* Data
    ]
    dll.SimConnect_CallCommBusEvent.restype = ctypes.c_long

    return dll


class PythonBridgeHost:
    """TCP-Server, der WASM-Kommandos via SimConnect CommBus weiterleitet."""

    def __init__(self, port: int = 28765) -> None:
        self._port = port
        self._dll: ctypes.CDLL | None = None
        self._sc_handle = ctypes.c_void_p(0)
        self._response_q: queue.SimpleQueue[dict] = queue.SimpleQueue()
        self._push_q: queue.SimpleQueue[dict] = queue.SimpleQueue()
        self._wasm_live = False
        self._last_wasm_probe = 0.0

    # ── SimConnect ─────────────────────────────────────────────────────────────

    def _connect_simconnect(self) -> bool:
        try:
            self._dll = _load_dll()
        except OSError as exc:
            print(f"[bridge] SimConnect.dll laden fehlgeschlagen: {exc}")
            return False

        # SimConnect_Open mit Retry (MSFS muss laufen)
        handle = ctypes.c_void_p(0)
        for attempt in range(8):
            hr = self._dll.SimConnect_Open(
                ctypes.byref(handle),
                b"Fenix Panel Bridge Host",
                None, 0, None, 0,
            )
            if hr == 0:
                break
            if attempt < 7:
                time.sleep(1.0)
        else:
            print(f"[bridge] SimConnect_Open fehlgeschlagen nach 8 Versuchen")
            return False

        self._sc_handle = handle

        hr = self._dll.SimConnect_SubscribeToCommBusEvent(
            self._sc_handle.value,
            _COMM_BUS_EVENT_ID,
            _RESPONSE_EVENT,
        )
        if hr != 0:
            print(f"[bridge] SubscribeToCommBusEvent fehlgeschlagen: 0x{hr & 0xFFFFFFFF:08X}")
            return False

        hr = self._dll.SimConnect_SubscribeToCommBusEvent(
            self._sc_handle.value,
            _COMM_BUS_EVENT_ID + 1,
            _PUSH_EVENT,
        )
        if hr != 0:
            print(f"[bridge] SubscribeToCommBus PUSH fehlgeschlagen: 0x{hr & 0xFFFFFFFF:08X}")
            return False

        print("[bridge] SimConnect CommBus bereit.")
        return True

    def _drain_simconnect(self) -> None:
        """Alle ausstehenden SimConnect-Pakete abrufen und CommBus-Antworten in Queue legen."""
        if not self._sc_handle.value or self._dll is None:
            return
        pData = ctypes.c_void_p(0)
        cbData = ctypes.c_uint32(0)
        while True:
            hr = self._dll.SimConnect_GetNextDispatch(
                self._sc_handle.value,
                ctypes.byref(pData),
                ctypes.byref(cbData),
            )
            if hr != 0:
                break  # E_FAIL → keine weiteren Pakete
            if not pData.value or cbData.value < 12:
                continue

            addr = pData.value
            dw_id = ctypes.c_uint32.from_address(addr + 8).value
            if dw_id != _RECV_ID_COMM_BUS:
                continue

            total = ctypes.c_uint32.from_address(addr).value
            if total <= _COMM_BUS_DATA_OFFSET:
                continue

            data_len = total - _COMM_BUS_DATA_OFFSET
            raw = bytes(
                (ctypes.c_char * data_len).from_address(addr + _COMM_BUS_DATA_OFFSET)
            ).rstrip(b"\x00")
            if not raw:
                continue
            try:
                payload = json.loads(raw.decode("utf-8"))
            except Exception:
                continue
            op = str(payload.get("op", "") or "")
            if op == "lvar_push":
                self._push_q.put(payload)
            else:
                self._response_q.put(payload)

    def _send_commbus(self, request: dict, *, timeout: float = 2.0) -> dict:
        """Schickt eine JSON-Anfrage an das WASM-Modul und wartet auf Antwort."""
        payload = json.dumps(request, separators=(",", ":")).encode("utf-8")
        assert self._dll is not None
        hr = self._dll.SimConnect_CallCommBusEvent(
            self._sc_handle.value,
            _REQUEST_EVENT,
            _BROADCAST_TO_WASM,
            len(payload),
            payload,
        )
        if hr != 0:
            return {"ok": 0, "error": f"commbus_call_failed:0x{hr & 0xFFFFFFFF:08X}"}

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self._drain_simconnect()
            try:
                return self._response_q.get_nowait()
            except Exception:
                time.sleep(0.005)
        return {"ok": 0, "error": "timeout"}

    def _flush_push_events(self, client: socket.socket | None) -> None:
        if client is None:
            while True:
                try:
                    self._push_q.get_nowait()
                except Exception:
                    break
            return
        while True:
            try:
                payload = self._push_q.get_nowait()
            except Exception:
                break
            line = json.dumps(payload, separators=(",", ":")).encode() + b"\n"
            try:
                client.sendall(line)
            except Exception:
                break

    def _push_wasm_status(self, client: socket.socket | None, *, live: bool) -> None:
        if client is None:
            return
        payload = json.dumps(
            {"op": "wasm_status", "ok": 1 if live else 0, "wasm": 1 if live else 0},
            separators=(",", ":"),
        ).encode() + b"\n"
        try:
            client.sendall(payload)
        except Exception:
            pass

    def _set_wasm_live(self, client: socket.socket | None, live: bool) -> None:
        if self._wasm_live == live:
            return
        self._wasm_live = live
        self._push_wasm_status(client, live=live)

    def _probe_wasm_status(self, client: socket.socket | None) -> None:
        now = time.monotonic()
        if now - self._last_wasm_probe < 2.0:
            return
        self._last_wasm_probe = now
        response = self._send_commbus({"op": "ping"}, timeout=0.5)
        self._set_wasm_live(client, bool(response.get("ok")))

    def run(self) -> int:
        if not self._connect_simconnect():
            return 1

        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            srv.bind(("127.0.0.1", self._port))
        except OSError as exc:
            print(f"[bridge] bind() fehlgeschlagen: {exc}")
            return 1
        srv.listen(1)
        srv.settimeout(0.05)
        print(f"[bridge] TCP-Server auf 127.0.0.1:{self._port}")

        client: socket.socket | None = None
        pending = b""

        while True:
            # Auf neuen Client warten
            if client is None:
                try:
                    client, _ = srv.accept()
                    client.settimeout(0.0)
                    pending = b""
                    print("[bridge] Python-Client verbunden.")
                except socket.timeout:
                    self._drain_simconnect()
                    self._probe_wasm_status(client)
                    self._flush_push_events(client)
                    continue

            # Daten vom Client lesen
            try:
                chunk = client.recv(4096)
                if not chunk:
                    client.close()
                    client = None
                    continue
                pending += chunk
            except BlockingIOError:
                self._drain_simconnect()
                self._probe_wasm_status(client)
                self._flush_push_events(client)
                time.sleep(0.003)
                continue
            except Exception:
                client.close()
                client = None
                continue

            # Vollständige JSON-Zeilen verarbeiten
            while b"\n" in pending:
                line, pending = pending.split(b"\n", 1)
                line = line.strip()
                if not line:
                    continue
                try:
                    request = json.loads(line.decode("utf-8"))
                    op = request.get("op")
                    if op == "subscribe_wasm":
                        response = {"ok": 1, "subscribed": 1, "wasm": 1 if self._wasm_live else 0}
                        self._push_wasm_status(client, live=self._wasm_live)
                    # Ping: Bridge-Host lebt (ohne WASM-Roundtrip)
                    elif op == "ping":
                        response = {"ok": 1, "bridge": "python"}
                    # WASM-Probe: kurzer CommBus-Roundtrip
                    elif op == "subscribe_lvars":
                        response = self._send_commbus(request)
                    elif op == "wasm_ping":
                        response = self._send_commbus({"op": "ping"}, timeout=0.6)
                        live = bool(response.get("ok"))
                        response["wasm"] = 1 if live else 0
                        self._set_wasm_live(client, live)
                    else:
                        response = self._send_commbus(request)
                        if response.get("ok"):
                            self._set_wasm_live(client, True)
                except Exception as exc:
                    response = {"ok": 0, "error": str(exc)}
                try:
                    client.sendall(
                        json.dumps(response, separators=(",", ":")).encode() + b"\n"
                    )
                except Exception:
                    client.close()
                    client = None
                    break


def main() -> int:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 28765
    host = PythonBridgeHost(port=port)
    return host.run()


if __name__ == "__main__":
    sys.exit(main())
