"""Testet Kandidaten-LVars: setzt Testwert, liest zurueck -> existierende/beschreibbare
LVars spiegeln den Wert. Stellt Originalwerte danach wieder her.
Manueller Connect OHNE Clear, stoert laufende App nicht.

Aufruf:  python probe_lvars.py
"""
import sys
import threading
import time
from ctypes import byref
from ctypes.wintypes import HANDLE

sys.path.insert(0, ".")
from wasm_interface import WasmClientInterface, default_simconnect_dll_path
from SimConnect.Attributes import SimConnectDll

CANDIDATES = [
    "A_MIP_LIGHTING_FLOOD_MAIN",
    "A_MIP_LIGHTING_FLOOD_PEDESTAL",
    "A_MIP_LIGHTING_INTEG_MAIN",
    "A_MIP_LIGHTING_INT_LT",
    "A_MIP_LIGHTING_INTEGRAL",
    "A_FO_LIGHTING_FLOOD_MAIN",
    "A_FO_LIGHTING_FLOOD",
    "A_FO_LIGHTING_INTEG",
    "A_FO_LIGHTING_INTEGRAL",
    "A_OH_LIGHTING_OVD",
    "A_FCU_LIGHTING",
    "A_PED_LIGHTING_PEDESTAL",
    "A_MIP_LIGHTING_MAP_CAPT",
    "A_MIP_LIGHTING_MAP_FO",
]
TEST_VALUE = 0.42

dll = default_simconnect_dll_path()
if not dll:
    print("SimConnect.dll nicht gefunden.")
    sys.exit(1)

c = WasmClientInterface(dll, client_name=b"FDC_LVAR_PROBE")

values: dict[int, float] = {}

def on_value(sub_id, val):
    values[sub_id] = val

c.add_value_handler(on_value)

print("WICHTIG: Fenix-Connect-App muss GESCHLOSSEN sein (MSFS bleibt an),")
print("sonst kollidieren die WASM-Offsets. Verbinde sauber (mit Clear)...")
if not c.connect(timeout_s=15.0):
    print("Connect fehlgeschlagen.")
    sys.exit(1)

print("Verbunden. Subscribe Kandidaten (live)...")
sub_ids = {}
for name in CANDIDATES:
    sid = c.subscribe_lvar(f"L:{name}", live=True)
    sub_ids[name] = sid

time.sleep(2.5)  # Baseline einsammeln
baseline = {name: values.get(sid, 0.0) for name, sid in sub_ids.items()}
print("\nBaseline-Werte:")
for name in CANDIDATES:
    print(f"  {name:32s} = {baseline[name]:.4f}")

print(f"\nTeste Schreibbarkeit (setze {TEST_VALUE}, lese zurueck)...")
results = {}
for name in CANDIDATES:
    sid = sub_ids[name]
    c.set_lvar(f"L:{name}", TEST_VALUE)
    time.sleep(0.45)
    readback = values.get(sid, 0.0)
    results[name] = readback
    # sofort zuruecksetzen
    c.set_lvar(f"L:{name}", baseline[name])
    time.sleep(0.15)

print("\n=== ERGEBNIS (readback ~0.42 => LVar existiert & beschreibbar) ===")
for name in CANDIDATES:
    ok = abs(results[name] - TEST_VALUE) < 0.05
    flag = "  <== EXISTIERT" if ok else ""
    print(f"  {name:32s} readback={results[name]:.4f}{flag}")

time.sleep(0.5)
c.disconnect()
print("\nOriginalwerte wiederhergestellt.")
