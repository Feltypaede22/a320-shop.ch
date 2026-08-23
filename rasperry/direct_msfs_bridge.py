#!/usr/bin/env python3
"""
Standalone MSFS → Tür-Display Bridge.

- SimConnect: native A: Licht-SimVars (Asobo / IniBuilds / FBW Pots)
- MobiFlight WASM Fallback: Fenix L-Vars (L:S_OH_INT_LT …)
- Tastatur: Taste 0 / 1 / 2 → sofort UDP {"int_lt": X} (ohne MSFS)

Installation:
    pip install SimConnect

Start:
    Terminal 1:  python run_pc_test_environment.py
    Terminal 2:  python direct_msfs_bridge.py
                 dann 0 / 1 / 2 tippen zum UDP-Test
"""

from __future__ import annotations

import json
import logging
import os
import socket
import sys
import time
from pathlib import Path
from typing import Any, Optional

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
log = logging.getLogger("direct_msfs_bridge")

DOOR_HOST = os.environ.get("DOOR_DISPLAY_HOST", "127.0.0.1")
DOOR_PORT = int(os.environ.get("DOOR_DISPLAY_PORT", "5005"))
POLL_S = float(os.environ.get("DOOR_MSFS_POLL_S", "0.2"))
HEARTBEAT_S = 1.0

PED_SOFTWARE = Path(
    os.environ.get("PED_SOFTWARE", r"C:\Users\skytycoon\Desktop\ped software")
)

# SimConnect find-Namen → Label
SIMVAR_FIND = (
    ("LIGHT_PANEL_1", "LIGHT PANEL:1"),
    ("LIGHT_POTENTIOMETER_1", "LIGHT POTENTIOMETER:1"),
    ("LIGHT_POTENTIOMETER_86", "LIGHT POTENTIOMETER:86"),
    ("LIGHT_POTENTIOMETER_7", "LIGHT POTENTIOMETER:7"),
    ("LIGHT_DOME", "LIGHT DOME"),
)

# Fenix / FBW L-Vars (WASM)
LVAR_CANDIDATES = (
    "L:A320_Neo_Interior_INT_LT",
    "L:S_OH_INT_LT",
    "L:A324_INT_LT",
    "L:A32NX_OVHD_INT_LT_INTEG_LT_KNOB",
    "L:A32NX_OVHD_INTLT_INTEG",
)


def normalize_int_lt_value(raw_val: float | int | bool | None) -> int:
    if raw_val is None:
        return 0
    if isinstance(raw_val, bool):
        return 2 if raw_val else 0
    try:
        v = float(raw_val)
    except (TypeError, ValueError):
        return 0
    if abs(v - round(v)) < 1e-6:
        iv = int(round(v))
        if iv in (0, 1, 2):
            return iv
    if 0.0 <= v <= 100.0 and v > 2.0 + 1e-6:
        if v <= 0.0:
            return 0
        if v <= 50.0:
            return 1
        return 2
    if 0.0 <= v <= 1.0:
        if v <= 0.0:
            return 0
        if v <= 0.50:
            return 1
        return 2
    return max(0, min(2, int(round(v))))


def send_udp(int_lt: int, source: str = "manual", raw: float = 0.0) -> None:
    int_lt = max(0, min(2, int(int_lt)))
    payload = {
        "int_lt": int_lt,
        "value": int_lt,
        "source": source,
        "raw": raw,
        "status": {0: "OPEN", 1: "BOARDING", 2: "FLIGHT_IN_PROGRESS"}[int_lt],
        "reason": {0: "COLD_DARK", 1: "INT_LT_DIM", 2: "INT_LT_BRT"}[int_lt],
    }
    raw_b = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setblocking(False)
    try:
        sock.sendto(raw_b, (DOOR_HOST, DOOR_PORT))
        print(
            f"[DIRECT MSFS] Schalter geändert! Wert: {int_lt} "
            f"({source} raw={raw}) -> Sende UDP an {DOOR_HOST}:{DOOR_PORT}",
            flush=True,
        )
    except OSError as exc:
        print(f"[DIRECT MSFS] UDP FEHLER: {exc}", flush=True)
    finally:
        try:
            sock.close()
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Tastatur (Windows: msvcrt, sonst stdin-Thread)
# ---------------------------------------------------------------------------
def poll_keyboard() -> Optional[int]:
    """Gibt 0/1/2 zurück wenn Taste gedrückt, sonst None."""
    try:
        import msvcrt

        while msvcrt.kbhit():
            ch = msvcrt.getch()
            if ch in (b"0", b"1", b"2"):
                return int(ch.decode("ascii"))
            # Enter/Escape ignorieren
        return None
    except ImportError:
        pass

    # Nicht-Windows: nicht-blockierend schwer — Hinweis nur einmal
    return None


# ---------------------------------------------------------------------------
# SimConnect
# ---------------------------------------------------------------------------
def connect_simconnect():
    try:
        from SimConnect import AircraftRequests, SimConnect  # type: ignore
    except ImportError:
        print(
            "[MSFS CHECK] SimConnect Paket fehlt → pip install SimConnect",
            flush=True,
        )
        return None, None, "FEHLER (kein Paket)"
    try:
        sm = SimConnect()
        aq = AircraftRequests(sm, _time=0)
        return sm, aq, "OK"
    except Exception as exc:  # noqa: BLE001
        return None, None, f"FEHLER ({exc})"


def _aq_get(aq, name: str) -> Optional[float]:
    variants = [
        name,
        name.replace(":", "_"),
        name.replace(" ", "_"),
        name.replace(" ", "_").replace(":", "_"),
    ]
    for key in variants:
        try:
            val = aq.get(key)
        except Exception:  # noqa: BLE001
            continue
        if val is None:
            continue
        try:
            return float(val)
        except (TypeError, ValueError):
            continue
    return None


def read_simvars(aq) -> dict[str, Optional[float]]:
    out: dict[str, Optional[float]] = {}
    for find_name, label in SIMVAR_FIND:
        val = _aq_get(aq, find_name)
        if val is None:
            val = _aq_get(aq, label)
        out[label] = val
    return out


# ---------------------------------------------------------------------------
# MobiFlight WASM (Fenix L-Vars) — aus ped software
# ---------------------------------------------------------------------------
class WasmLvarReader:
    def __init__(self) -> None:
        self.client = None
        self.values: dict[int, float] = {}
        self.name_by_sid: dict[int, str] = {}
        self.status = "AUS"

    def connect(self) -> bool:
        if not PED_SOFTWARE.is_dir():
            self.status = "FEHLER (ped software Pfad fehlt)"
            return False
        ped = str(PED_SOFTWARE.resolve())
        if ped not in sys.path:
            sys.path.insert(0, ped)
        try:
            from wasm_interface import (  # type: ignore
                WasmClientInterface,
                default_simconnect_dll_path,
            )
        except ImportError as exc:
            self.status = f"FEHLER (wasm_interface: {exc})"
            return False

        dll = default_simconnect_dll_path()
        if not dll:
            self.status = "FEHLER (SimConnect.dll fehlt)"
            return False

        try:
            client = WasmClientInterface(dll, client_name=b"HOME_COCKPIT_DOOR")
            client.add_value_handler(self._on_value)
            if not client.connect(timeout_s=12.0):
                self.status = "FEHLER (WASM connect)"
                return False
            self.client = client
            for name in LVAR_CANDIDATES:
                try:
                    sid = client.subscribe_lvar(name, live=True)
                except Exception:  # noqa: BLE001
                    continue
                if sid is None or sid < 0:
                    continue
                self.name_by_sid[int(sid)] = name
            self.status = "OK" if self.name_by_sid else "OK (keine LVar-Subs)"
            print(
                f"[MSFS CHECK] WASM L-Vars subscribed: "
                f"{list(self.name_by_sid.values())}",
                flush=True,
            )
            return True
        except Exception as exc:  # noqa: BLE001
            self.status = f"FEHLER ({exc})"
            return False

    def _on_value(self, sub_id: int, val: float) -> None:
        self.values[int(sub_id)] = float(val)

    def snapshot(self) -> dict[str, Optional[float]]:
        out: dict[str, Optional[float]] = {n: None for n in LVAR_CANDIDATES}
        for sid, name in self.name_by_sid.items():
            if sid in self.values:
                out[name] = self.values[sid]
        return out

    def close(self) -> None:
        if self.client is not None:
            try:
                self.client.disconnect()
            except Exception:  # noqa: BLE001
                pass
        self.client = None


def pick_best(readings: dict[str, Optional[float]]) -> Optional[tuple[int, str, float]]:
    """Wählt besten INT-LT Mapping aus allen Rohwerten."""
    best: Optional[tuple[int, str, float]] = None
    # Fenix/FBW LVars zuerst (diskrete 0/1/2)
    priority = list(LVAR_CANDIDATES) + [lbl for _, lbl in SIMVAR_FIND]
    for name in priority:
        raw = readings.get(name)
        if raw is None:
            continue
        mapped = normalize_int_lt_value(raw)
        if best is None:
            best = (mapped, name, float(raw))
            continue
        # Bevorzuge L: Quellen und höhere Helligkeit
        is_lvar = name.startswith("L:")
        best_is_lvar = best[1].startswith("L:")
        if is_lvar and not best_is_lvar:
            best = (mapped, name, float(raw))
        elif is_lvar == best_is_lvar and mapped > best[0]:
            best = (mapped, name, float(raw))
    return best


def dump_readings(readings: dict[str, Optional[float]]) -> None:
    parts = []
    for name, raw in readings.items():
        if raw is None:
            parts.append(f"{name}=n/a")
        else:
            parts.append(f"{name}={raw:.2f}→{normalize_int_lt_value(raw)}")
    print("[MSFS VALUES] " + " | ".join(parts), flush=True)


def main() -> int:
    print("=" * 66, flush=True)
    print(" DIRECT MSFS BRIDGE  (+ WASM L-Vars + Tastatur 0/1/2)", flush=True)
    print(f" UDP Ziel: {DOOR_HOST}:{DOOR_PORT}", flush=True)
    print(f" PED path: {PED_SOFTWARE}", flush=True)
    print("=" * 66, flush=True)
    print(
        "Tasten:  0 = Cold&Dark   1 = Boarding   2 = Flight\n"
        "         (sofort UDP, auch ohne MSFS)\n",
        flush=True,
    )

    sm = aq = None
    sc_status = "FEHLER"
    wasm = WasmLvarReader()
    last_map: Optional[int] = None
    last_hb = 0.0
    fail_streak = 0

    # WASM parallel versuchen (Fenix)
    print("[MSFS CHECK] Verbinde mit MSFS... WASM Status: …", flush=True)
    if wasm.connect():
        print(f"[MSFS CHECK] WASM Status: {wasm.status}", flush=True)
    else:
        print(f"[MSFS CHECK] WASM Status: {wasm.status}", flush=True)
        print(
            "  (ohne WASM: nur A: SimVars / Tastatur — Fenix L-Vars brauchen WASM)",
            flush=True,
        )

    while True:
        # --- Tastatur-Fallback ---
        key = poll_keyboard()
        if key is not None:
            send_udp(key, source="KEYBOARD", raw=float(key))
            last_map = key

        now = time.monotonic()
        need_hb = (now - last_hb) >= HEARTBEAT_S

        # --- SimConnect ---
        if aq is None:
            if need_hb:
                print(
                    "[MSFS CHECK] Verbinde mit MSFS... SimConnect Status: …",
                    flush=True,
                )
            sm, aq, sc_status = connect_simconnect()
            if need_hb:
                print(
                    f"[MSFS CHECK] Verbinde mit MSFS... "
                    f"SimConnect Status: {sc_status} | WASM: {wasm.status}",
                    flush=True,
                )
                last_hb = now
            if aq is None:
                time.sleep(1.0)
                continue

        readings: dict[str, Optional[float]] = {}
        try:
            readings.update(read_simvars(aq))
            fail_streak = 0
            sc_status = "OK"
        except Exception as exc:  # noqa: BLE001
            fail_streak += 1
            sc_status = f"FEHLER ({exc})"
            if fail_streak >= 5:
                try:
                    if sm is not None:
                        sm.exit()
                except Exception:  # noqa: BLE001
                    pass
                sm = aq = None
            if need_hb:
                print(
                    f"[MSFS CHECK] Verbinde mit MSFS... "
                    f"SimConnect Status: {sc_status} | WASM: {wasm.status}",
                    flush=True,
                )
                last_hb = now
            time.sleep(POLL_S)
            continue

        # WASM L-Vars mergen
        readings.update(wasm.snapshot())

        if need_hb:
            print(
                f"[MSFS CHECK] Verbinde mit MSFS... "
                f"SimConnect Status: {sc_status} | WASM: {wasm.status}",
                flush=True,
            )
            dump_readings(readings)
            last_hb = now

        hit = pick_best(readings)
        if hit is not None:
            mapped, source, raw = hit
            if last_map is None or mapped != last_map:
                # Nur senden wenn sich Mapping ändert (oder erste Lesung)
                if last_map is not None or mapped >= 0:
                    send_udp(mapped, source=source, raw=raw)
                last_map = mapped

        time.sleep(POLL_S)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\n[DIRECT MSFS] Beendet.", flush=True)
        raise SystemExit(0)
