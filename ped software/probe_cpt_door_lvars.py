"""Baseline + Schreibtest fuer CPT-DOOR Schalter-LVars (Fenix Cockpit_Behavior.xml).

Aufruf: python probe_cpt_door_lvars.py
Fenix-Connect-App muss GESCHLOSSEN sein, MSFS mit Fenix A320 geladen.
"""
import sys
import time

sys.path.insert(0, ".")
from wasm_interface import WasmClientInterface, default_simconnect_dll_path

# Aus fnx-aircraft-320 ... Cockpit_Behavior.xml (PedestalMisc)
SWITCH_CANDIDATES = [
    ("S_PED_COCKPIT_DOOR", "3pos: 0=UNLOCK 1=NORM 2=LOCK"),
    ("S_PED_COCKPIT_DOOR_VIDEO", "momentary toggle video"),
    ("S_PED_DFDR_EVENT", "momentary DFDR event"),
    ("S_PED_AIDS_PRINT", "momentary ADIRS print"),
    ("S_COCKPIT_DOOR", "cockpit door open/close (PNL-DOOR Kandidat)"),
]

INDICATOR_CANDIDATES = [
    ("I_PED_COCKPIT_DOOR_L", "LED DOOR FAULT"),
    ("I_PED_COCKPIT_DOOR_U", "LED DOOR OPEN"),
]

POT_CANDIDATES = [
    "A_MIP_LIGHTING_FLOOD_MAIN",
    "A_MIP_LIGHTING_INTEG_MAIN",
    "A_PED_LIGHTING_PEDESTAL",
    "A_MIP_LIGHTING_FLOOD_PEDESTAL",
]

TEST_VAL = 0.42

dll = default_simconnect_dll_path()
if not dll:
    print("SimConnect.dll nicht gefunden.")
    sys.exit(1)

c = WasmClientInterface(dll, client_name=b"FDC_CPT_DOOR_PROBE")
values: dict[int, float] = {}


def on_value(sub_id, val):
    values[sub_id] = val


c.add_value_handler(on_value)

print("Verbinde WASM (App muss zu sein)...")
if not c.connect(timeout_s=15.0):
    print("Connect fehlgeschlagen — MSFS laeuft? Fenix geladen? App geschlossen?")
    sys.exit(1)

all_names = [n for n, _ in SWITCH_CANDIDATES] + [n for n, _ in INDICATOR_CANDIDATES] + POT_CANDIDATES
sub_ids: dict[str, int] = {}
for name in all_names:
    sub_ids[name] = c.subscribe_lvar(f"L:{name}", live=True)

time.sleep(2.5)
print("\n=== BASELINE (non-zero = LVar aktiv/existiert) ===")
for name, note in SWITCH_CANDIDATES + INDICATOR_CANDIDATES:
    v = values.get(sub_ids[name], 0.0)
    flag = "  <-- aktiv" if abs(v) > 0.001 else ""
    print(f"  {name:30s} = {v:8.4f}  ({note}){flag}")

for name in POT_CANDIDATES:
    v = values.get(sub_ids[name], 0.0)
    print(f"  {name:30s} = {v:8.4f}")

print(f"\n=== SCHREIBTEST Switches (set {TEST_VAL}, readback) ===")
writable: list[str] = []
for name, note in SWITCH_CANDIDATES:
    sid = sub_ids[name]
    base = values.get(sid, 0.0)
    c.set_lvar(f"L:{name}", TEST_VAL)
    time.sleep(0.4)
    rb = values.get(sid, 0.0)
    c.set_lvar(f"L:{name}", base)
    time.sleep(0.15)
    ok = abs(rb - TEST_VAL) < 0.05
    if ok:
        writable.append(name)
    print(f"  {name:30s} readback={rb:.4f}{'  OK' if ok else ''}")

print(f"\n=== S_PED_COCKPIT_DOOR Positionstest (0/1/2) ===")
door_sid = sub_ids["S_PED_COCKPIT_DOOR"]
door_base = values.get(door_sid, 1.0)
for pos in (0, 1, 2):
    c.set_lvar("L:S_PED_COCKPIT_DOOR", float(pos))
    time.sleep(0.35)
    rb = values.get(door_sid, -1)
    print(f"  set {pos} -> readback {rb:.4f}")
c.set_lvar("L:S_PED_COCKPIT_DOOR", door_base)

print("\n=== ZUSAMMENFASSUNG ===")
print("Beschreibbare Switches:", ", ".join(writable) or "(keine)")
c.disconnect()
print("Fertig.")
