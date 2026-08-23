"""Diagnose SimConnect, MobiFlight-Push, FSUIPC7 und fenix-panel-bridge WASM."""

from __future__ import annotations

import json
import socket
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _line(title: str, detail: str, *, ok: bool | None = None) -> None:
    mark = "OK" if ok is True else "!!" if ok is False else "--"
    print(f"[{mark}] {title}: {detail}")


def _commbus_probe() -> dict:
    import ctypes

    sdk = Path(r"C:\MSFS 2024 SDK\SimConnect SDK\lib\SimConnect.dll")
    if not sdk.is_file():
        return {"ok": 0, "error": "SimConnect.dll fehlt"}

    dll = ctypes.CDLL(str(sdk))
    handle = ctypes.c_void_p(0)
    hr = dll.SimConnect_Open(ctypes.byref(handle), b"FCP Diagnose", None, 0, None, 0)
    if hr != 0:
        return {"ok": 0, "error": f"SimConnect_Open=0x{hr & 0xFFFFFFFF:08X}"}

    dll.SimConnect_SubscribeToCommBusEvent.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_char_p,
    ]
    dll.SimConnect_SubscribeToCommBusEvent.restype = ctypes.c_long
    dll.SimConnect_CallCommBusEvent.argtypes = [
        ctypes.c_void_p,
        ctypes.c_char_p,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_char_p,
    ]
    dll.SimConnect_CallCommBusEvent.restype = ctypes.c_long
    dll.SimConnect_GetNextDispatch.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_uint32),
    ]
    dll.SimConnect_GetNextDispatch.restype = ctypes.c_long
    dll.SimConnect_Close.argtypes = [ctypes.c_void_p]

    dll.SimConnect_SubscribeToCommBusEvent(handle.value, 1, b"FCP_BRIDGE_RSP")
    payload = json.dumps({"op": "ping"}).encode()
    hr = dll.SimConnect_CallCommBusEvent(handle.value, b"FCP_BRIDGE_REQ", 2, len(payload), payload)
    if hr != 0:
        dll.SimConnect_Close(handle)
        return {"ok": 0, "error": f"commbus_call_failed:0x{hr & 0xFFFFFFFF:08X}"}

    recv_comm_bus = 43
    offset = 32
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        p_data = ctypes.c_void_p(0)
        cb = ctypes.c_uint32(0)
        if dll.SimConnect_GetNextDispatch(handle.value, ctypes.byref(p_data), ctypes.byref(cb)) != 0:
            time.sleep(0.01)
            continue
        if not p_data.value:
            continue
        addr = p_data.value
        if ctypes.c_uint32.from_address(addr + 8).value != recv_comm_bus:
            continue
        total = ctypes.c_uint32.from_address(addr).value
        if total <= offset:
            continue
        raw = bytes(
            (ctypes.c_char * (total - offset)).from_address(addr + offset)
        ).rstrip(b"\x00")
        dll.SimConnect_Close(handle)
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            return {"ok": 0, "error": "invalid_json_response"}

    dll.SimConnect_Close(handle)
    return {"ok": 0, "error": "timeout"}


def main() -> int:
    from app.services.msfs_paths import community_roots, find_fenix_panel_bridge_wasm
    from app.services.mobiflight_hevent_client import (
        FsuipcHeventClient,
        MobiflightCommandHeventClient,
        _fsuipc7_process_running,
    )

    print("=== Fenix Control Panel — Sim-Diagnose ===\n")

    roots = community_roots()
    _line("Community-Ordner", ", ".join(str(r) for r in roots) or "keiner", ok=bool(roots))

    wasm_path = find_fenix_panel_bridge_wasm()
    _line(
        "fenix-panel-bridge.wasm",
        str(wasm_path) if wasm_path else "nicht installiert",
        ok=wasm_path is not None,
    )

    wasm_work = Path.home() / (
        "AppData/Local/Packages/Microsoft.Limitless_8wekyb3d8bbwe/"
        "LocalState/WASM/MSFS2020/fenix-panel-bridge/work"
    )
    wasm_logs = list(wasm_work.glob("*.log")) if wasm_work.is_dir() else []
    _line(
        "WASM Laufzeit-Log",
        f"{len(wasm_logs)} Log-Datei(en)" if wasm_logs else "Modul startet nicht / kein Log",
        ok=bool(wasm_logs),
    )

    comm = _commbus_probe()
    if comm.get("ok"):
        _line("fenix-panel-bridge CommBus", json.dumps(comm), ok=True)
    else:
        _line("fenix-panel-bridge CommBus", comm.get("error", "?"), ok=False)

    try:
        sock = socket.create_connection(("127.0.0.1", 28765), timeout=1.5)
        sock.settimeout(2)
        for op in ("ping", "wasm_ping"):
            sock.sendall((json.dumps({"op": op}) + "\n").encode())
            data = sock.recv(4096).decode("utf-8", errors="replace").strip()
            ok = '"ok":1' in data and (op != "wasm_ping" or '"wasm":1' in data)
            _line(f"Bridge-Host {op}", data, ok=ok)
        sock.close()
    except Exception as exc:
        _line("Bridge-Host TCP :28765", str(exc), ok=False)

    fsuipc_proc = _fsuipc7_process_running()
    _line("FSUIPC7.exe Prozess", "laeuft" if fsuipc_proc else "nicht gefunden", ok=fsuipc_proc)

    fs = FsuipcHeventClient()
    fs_ok = fs.connect()
    _line("FSUIPC7 CalcCode SimConnect", "verbunden" if fs_ok else "fehlgeschlagen", ok=fs_ok)
    if fs_ok:
        tcas = fs.execute_calc("1 (>L:A32NX_SWITCH_TCAS_Position)")
        clr = fs.send_hevent("A320_Neo_ATC_BTN_CLR")
        _line("FSUIPC TCAS-LVar Test", "ok" if tcas else "fehlgeschlagen", ok=tcas)
        _line("FSUIPC H-Event CLR Test", "ok" if clr else "fehlgeschlagen", ok=clr)
        fs.close()

    mf = MobiflightCommandHeventClient()
    mf_ok = mf.connect()
    _line("MobiFlight.Command", "verbunden" if mf_ok else "fehlgeschlagen", ok=mf_ok)
    if mf_ok:
        mf.close()

    try:
        from wasm_interface import WasmClientInterface, default_simconnect_dll_path

        dll = default_simconnect_dll_path()
        client = WasmClientInterface(dll)
        push_ok = client.connect(timeout_s=8.0)
        _line("MobiFlight-WASM Push", "verbunden" if push_ok else "fehlgeschlagen", ok=push_ok)
        if push_ok:
            client.disconnect()
    except Exception as exc:
        _line("MobiFlight-WASM Push", str(exc), ok=False)

    print("\n=== Empfehlung ===")
    if comm.get("ok"):
        print("fenix-panel-bridge WASM ist aktiv — Einstellungen: WASM.")
    elif fsuipc_proc and fs_ok:
        print(
            "fenix-panel-bridge WASM laedt nicht, aber FSUIPC7 funktioniert.\n"
            "App neu starten — Tasten sollten ueber FSUIPC7 CalcCode laufen."
        )
    elif fsuipc_proc:
        print("FSUIPC7 laeuft, CalcCode-Verbindung fehlt — warten bis Fenix geladen ist.")
    else:
        print(
            "Weder WASM noch FSUIPC7 bereit.\n"
            "1) FSUIPC7.exe starten (empfohlen)\n"
            "2) MSFS komplett neu starten (fenix-panel-bridge WASM laden)\n"
            "3) Dev Mode: Package fenix-panel-bridge pruefen"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
