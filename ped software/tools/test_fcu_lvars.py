"""
Schnelltest der korrigierten FCU LVar-Namen + SimVar Baro-Fallback.
"""
import sys, time
sys.path.insert(0, r'C:\Users\skytycoon\Neuer Ordner')

from app.services.sim_backend.shared import acquire_shared_sim_backend
from app.services.backend_lvar_client import BackendLvarClient
from app.services.fcu_display_sync import read_display_values, read_lamp_values

backend = acquire_shared_sim_backend()
lvars = BackendLvarClient(backend)

print("=== FCU Display Werte ===")
time.sleep(0.5)  # Warten auf SimConnect-Initialisierung

for _ in range(3):
    display = read_display_values(lvars, sim_backend=backend)
    lamps = read_lamp_values(lvars)
    print(f"  Speed:    '{display.speed}'")
    print(f"  Heading:  '{display.heading}'")
    print(f"  Altitude: '{display.altitude}'")
    print(f"  VS:       '{display.vertical_speed}'")
    print(f"  EFIS L:   '{display.efis_l}'")
    print(f"  EFIS R:   '{display.efis_r}'")
    print(f"  Lamps: AP1={lamps.ap1} AP2={lamps.ap2} ATHR={lamps.athr} LOC={lamps.loc} FD1={lamps.efis_l_fd}")
    print()
    time.sleep(0.3)

print("=== Rohe LVar-Werte (neue Namen) ===")
for name in ["E_FCU_SPEED", "E_FCU_HEADING", "E_FCU_ALTITUDE", "E_FCU_VS",
             "E_FCU_EFIS1_BARO", "E_FCU_EFIS2_BARO",
             "I_FCU_AP1", "I_FCU_EFIS1_FD", "I_FCU_EFIS1_VORD",
             "B_FCU_POWER", "S_FCU_EFIS1_BARO_MODE"]:
    val = backend.get_lvar(name)
    print(f"  {name:<35} = {val!r}")

print()
baro_mb1 = backend.get_simvar("KOHLSMAN SETTING MB", "Millibars", 1)
baro_mb2 = backend.get_simvar("KOHLSMAN SETTING MB", "Millibars", 2)
print(f"  KOHLSMAN MB:1 = {baro_mb1}")
print(f"  KOHLSMAN MB:2 = {baro_mb2}")
