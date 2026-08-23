# -*- coding: utf-8 -*-
import sys
from pathlib import Path

sys.path.insert(0, ".")
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

print("=== COM/IDENT ===")
from app.services.serial_devices import (
    invalidate_comports_cache,
    list_serial_ports,
    probe_panel_identity,
)

invalidate_comports_cache()
for d in list_serial_ports():
    if d.controller not in {"pro_micro", "generic"}:
        continue
    try:
        i = probe_panel_identity(d.port, timeout=1.5)
        print(f"  {d.port}: {getattr(i, 'panel', None)} SN={getattr(i, 'hardware_sn', None)}")
    except Exception as e:
        print(f"  {d.port}: BUSY {e}")

print("=== GSX config ===")
from app.services.fenix_bridge import _load_acp_gsx_hotkeys

keys = _load_acp_gsx_hotkeys()
print(f"  hotkeys geladen: {len(keys)} -> {list(keys)[:12]}")

print("=== WASM / MF ===")
from app.services.sim_backend.wasm_push import wasm_live
from app.services.wasm_interface_service import WasmInterfaceService
from app.services.sim_backend.shared import peek_shared_sim_backend

print("  wasm_live=", wasm_live())
print("  MF connected=", WasmInterfaceService.instance().is_connected)
b = peek_shared_sim_backend()
print("  shared=", type(b).__name__ if b else None)

print("=== Community ===")
import os

base = (
    Path(os.environ["LOCALAPPDATA"])
    / "Packages"
    / "Microsoft.Limitless_8wekyb3d8bbwe"
    / "LocalCache"
    / "Packages"
    / "Community"
)
if not base.is_dir():
    base = (
        Path(os.environ["LOCALAPPDATA"])
        / "Packages"
        / "Microsoft.FlightSimulator_8wekyb3d8bbwe"
        / "LocalCache"
        / "Packages"
        / "Community"
    )
for name in ("fenix-panel-bridge", "mobiflight-event-module"):
    print(f"  {name}: {'OK' if (base / name).is_dir() else 'FEHLT'}")
