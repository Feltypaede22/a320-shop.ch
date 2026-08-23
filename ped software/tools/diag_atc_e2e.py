"""ATC-TCAS End-to-End Diagnose — COM17 + MSFS Backend."""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import serial

from app.services.backend_hevent_client import BackendHeventClient
from app.services.backend_lvar_client import BackendLvarClient
from app.services.fenix_bridge import (
    _build_input_index,
    _execute_custom_action,
    _parse_hardware_line,
)
from app.services.config_loader import load_config
from app.services.serial_devices import (
    detect_atc_firmware_mode,
    probe_panel_name,
    pro_micro_port_mode,
)
from app.services.settings_manager import SettingsManager
from app.services.sim_backend.factory import create_sim_backend
from app.services.wasm_interface_service import WasmInterfaceService


def main() -> None:
    port_name = "COM17"
    print("=== COM17 ===")
    print("port_mode:", pro_micro_port_mode(port_name))
    print("fw:", detect_atc_firmware_mode(port_name, timeout=3))
    print("panel:", probe_panel_name(port_name, timeout=3))

    svc = WasmInterfaceService.instance()
    for _ in range(30):
        if svc.is_connected:
            break
        time.sleep(0.2)
    print("MF push:", svc.is_connected)

    print("=== MSFS Backend ===")
    backend = create_sim_backend(SettingsManager())
    print("backend:", backend.name, getattr(backend, "lvar_route", ""))
    lvars = BackendLvarClient(backend)
    hevents = BackendHeventClient(backend)

    loaded = load_config(ROOT / "config")
    mapping = loaded.mappings.get("ATC-TCAS")
    if mapping is None:
        print("ERROR: kein ATC-TCAS Mapping")
        return
    idx = _build_input_index(mapping.inputs)
    stby = idx.get("MS_STBY")
    print("MS_STBY mapped:", stby is not None)
    if stby:
        ok = _execute_custom_action(lvars, stby.action_on, hevents, sim_backend=backend)
        print("STBY -> sim:", ok)
        print("MODE:", lvars.get("L:A32NX_TRANSPONDER_MODE"))

    line = '{"device":"MS_STBY","state":1}'
    print("parse line:", _parse_hardware_line(line))

    print("=== Serial ===")
    port = serial.Serial(port_name, 115200, timeout=0.15)
    port.reset_input_buffer()
    port.write(b'{"probe":1}\n')
    time.sleep(0.4)
    lines: list[str] = []
    while port.in_waiting:
        raw = port.readline().decode("utf-8", errors="ignore").strip()
        if raw:
            lines.append(raw)
    print("ready lines:", lines[:3])
    port.write(b'{"splash":0}\n{"disp":0,"text":"1234"}\n')
    time.sleep(0.4)
    while port.in_waiting:
        raw = port.readline().decode("utf-8", errors="ignore").strip()
        if raw:
            lines.append(raw)
    print("display ack:", [l for l in lines if "disp" in l or "ready" in l][-3:])
    port.close()
    print("=== Fertig ===")


if __name__ == "__main__":
    main()
