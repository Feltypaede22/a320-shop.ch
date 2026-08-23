#!/usr/bin/env python3
"""
Live-Diagnose: Multi-A320 INT LT / Panel / Dome → UDP 127.0.0.1:5005

Unterstützt Asobo / Inibuilds / FBW A32NX / Fenix.

  cd C:\\Users\\skytycoon\\Desktop\\ped software
  python debug_fenix_live.py
"""

from __future__ import annotations

import json
import os
import socket
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.services.int_lt_mapping import (  # noqa: E402
    INT_LT_SOURCES,
    describe_mapping,
    normalize_int_lt_value,
)

DOOR_HOST = os.environ.get("DOOR_DISPLAY_HOST", "127.0.0.1")
DOOR_PORT = int(os.environ.get("DOOR_DISPLAY_PORT", "5005"))


def send_udp(payload: dict) -> None:
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setblocking(False)
    try:
        sock.sendto(raw, (DOOR_HOST, DOOR_PORT))
        print(f"[UDP DISPATCH] Sendet an {DOOR_HOST}:{DOOR_PORT} -> {payload}", flush=True)
    except OSError as exc:
        print(f"[UDP DISPATCH] Fehler: {exc}", flush=True)
    finally:
        try:
            sock.close()
        except OSError:
            pass


def emit_int_lt(val: int, source: str, raw: float) -> None:
    val = max(0, min(2, int(val)))
    status = {0: "OPEN", 1: "BOARDING", 2: "FLIGHT_IN_PROGRESS"}[val]
    reason = {0: "COLD_DARK", 1: "INT_LT_DIM", 2: "INT_LT_BRT"}[val]
    print(describe_mapping(source, raw, val), flush=True)
    send_udp(
        {
            "int_lt": val,
            "lvar": source,
            "value": val,
            "source": source,
            "status": status,
            "reason": reason,
        }
    )


def main() -> int:
    print("=" * 60, flush=True)
    print(" Multi-A320 INT LT Live-Diagnose", flush=True)
    print(f" Projekt: {ROOT}", flush=True)
    print(f" UDP Ziel: {DOOR_HOST}:{DOOR_PORT}", flush=True)
    print(f" Quellen: {len(INT_LT_SOURCES)}", flush=True)
    for s in INT_LT_SOURCES:
        print(f"   - {s}", flush=True)
    print("=" * 60, flush=True)

    try:
        from wasm_interface import WasmClientInterface, default_simconnect_dll_path
    except ImportError as exc:
        print(f"wasm_interface Import fehlgeschlagen: {exc}", flush=True)
        return 1

    dll = default_simconnect_dll_path()
    if not dll:
        print("SimConnect.dll nicht gefunden.", flush=True)
        return 1

    client = WasmClientInterface(dll, client_name=b"FDC_DOOR_INT_LT")
    values: dict[int, float] = {}
    name_by_sid: dict[int, str] = {}
    last_sent: dict[str, int] = {}

    def on_value(sub_id: int, val: float) -> None:
        values[sub_id] = float(val)

    client.add_value_handler(on_value)

    print("Verbinde WASM/SimConnect…", flush=True)
    if not client.connect(timeout_s=20.0):
        print(
            "Connect fehlgeschlagen. MSFS + WASM prüfen.\n"
            "Tipp: PanelHub schließen und erneut versuchen.",
            flush=True,
        )
        return 1

    print("Verbunden. Subscribe Multi-A320 Quellen…", flush=True)
    for name in INT_LT_SOURCES:
        try:
            sid = client.subscribe_lvar(name, live=True)
        except Exception as exc:  # noqa: BLE001
            print(f"  !! {name}: {exc}", flush=True)
            continue
        if sid is None or sid < 0:
            print(f"  !! Subscribe fehlgeschlagen: {name}", flush=True)
            continue
        name_by_sid[int(sid)] = name
        print(f"  OK  {name}  (sub_id={sid})", flush=True)

    if not name_by_sid:
        print("Keine Variable subscribed — Abbruch.", flush=True)
        client.disconnect()
        return 1

    print(
        "\nSchalte jetzt INT LT / Dome / Panel Light im A320.\n"
        "Ctrl+C zum Beenden.\n",
        flush=True,
    )

    try:
        while True:
            for sid, name in name_by_sid.items():
                if sid not in values:
                    continue
                raw = values[sid]
                val = normalize_int_lt_value(raw)
                if last_sent.get(name) == val:
                    continue
                last_sent[name] = val
                emit_int_lt(val, name, raw)
            time.sleep(0.05)
    except KeyboardInterrupt:
        print("\nBeendet.", flush=True)
    finally:
        try:
            client.disconnect()
        except Exception:  # noqa: BLE001
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
