"""Scannt FCU/EFIS LVar-Kandidaten — findet lesbare Display-Quellen."""
import sys
import time

sys.path.insert(0, r"C:\Users\skytycoon\Neuer Ordner")

from app.services.sim_backend.shared import acquire_shared_sim_backend

CANDIDATES = [
    # Display readouts
    "H_FCU_SPD", "H_FCU_HDG", "H_FCU_ALT", "H_FCU_VS",
    "N_FCU_SPD", "N_FCU_HDG", "N_FCU_ALT", "N_FCU_VS",
    "FNX2PLD_FCU_SPD", "FNX2PLD_FCU_HDG", "FNX2PLD_FCU_ALT", "FNX2PLD_FCU_VS",
    "FNX2PLD_SPD", "FNX2PLD_HDG", "FNX2PLD_ALT", "FNX2PLD_VS",
    "FNX2PLD_EFIS1_BARO", "FNX2PLD_EFIS2_BARO", "FNX2PLD_BARO_L", "FNX2PLD_BARO_R",
    "H_FCU_EFIS1_BARO", "H_FCU_EFIS2_BARO", "N_FCU_EFIS1_BARO", "N_FCU_EFIS2_BARO",
    "N_FCU_BARO1", "N_FCU_BARO2",
    # Encoders (NOT display)
    "E_FCU_SPEED", "E_FCU_HEADING", "E_FCU_ALTITUDE", "E_FCU_VS",
    "E_FCU_EFIS1_BARO", "E_FCU_EFIS2_BARO",
    # Switches / indicators
    "S_FCU_SPEED", "S_FCU_HEADING", "S_FCU_ALTITUDE", "S_FCU_VERTICAL_SPEED",
    "S_FCU_EFIS1_BARO_STD", "S_FCU_EFIS2_BARO_STD",
    "S_FCU_EFIS1_BARO_MODE", "S_FCU_EFIS2_BARO_MODE",
    "I_FCU_SPD_DASHES", "I_FCU_HDG_DASHES", "I_FCU_ALT_DASHES", "I_FCU_VS_DASHES",
    "I_FCU_SPD_MANAGED", "I_FCU_HDG_MANAGED", "I_FCU_ALT_MANAGED", "I_FCU_VS_MANAGED",
    "I_EFIS1_BARO_STD", "I_EFIS2_BARO_STD",
    # FenixQuartz dash/state exports
    "FNX2PLD_FCU_SPD_DASH", "FNX2PLD_FCU_HDG_DASH", "FNX2PLD_FCU_ALT_DASH", "FNX2PLD_FCU_VS_DASH",
    "FNX2PLD_FCU_SPD_DASHES", "FNX2PLD_FCU_HDG_DASHES", "FNX2PLD_FCU_ALT_DASHES", "FNX2PLD_FCU_VS_DASHES",
    "FNX2PLD_FCU_HDG", "FNX2PLD_FCU_VS", "FNX2PLD_EFIS2_BARO", "FNX2PLD_BARO_R",
    "H_FCU_HDG", "H_FCU_VS", "H_FCU_EFIS2_BARO", "N_FCU_HDG", "N_FCU_VS", "N_FCU_EFIS2_BARO", "N_FCU_BARO2",
    "S_FCU_HEADING", "S_FCU_VERTICAL_SPEED", "S_FCU_EFIS1_BARO_STD", "S_FCU_EFIS1_BARO_MODE",
    "I_FCU_SPD_DASHES", "I_FCU_ALT_DASHES", "I_FCU_SPD_MANAGED", "I_FCU_ALT_MANAGED",
    "L_FCU_SPD", "L_FCU_HDG", "L_FCU_ALT", "L_FCU_VS",
    "D_FCU_SPD", "D_FCU_HDG", "D_FCU_ALT", "D_FCU_VS",
    "O_FCU_SPD", "O_FCU_HDG", "O_FCU_ALT", "O_FCU_VS",
    "B_FCU_POWER",
]

SIMVARS = [
    ("AUTOPILOT AIRSPEED HOLD VAR", "Knots", 0),
    ("AUTOPILOT HEADING LOCK DIR", "Degrees", 0),
    ("AUTOPILOT ALTITUDE LOCK VAR", "Feet", 0),
    ("AUTOPILOT VERTICAL HOLD VAR", "Feet per minute", 0),
    ("KOHLSMAN SETTING MB", "Millibars", 1),
    ("KOHLSMAN SETTING MB", "Millibars", 2),
    ("KOHLSMAN SETTING HG", "inHg", 1),
    ("KOHLSMAN SETTING HG", "inHg", 2),
]

backend = acquire_shared_sim_backend()
time.sleep(0.3)

print("=== LVars mit Wert (nicht None) ===")
found = []
for name in CANDIDATES:
    val = backend.get_lvar(name)
    if val is not None:
        found.append((name, val))
        print(f"  {name:<35} = {val}")

print(f"\nGefunden: {len(found)} / {len(CANDIDATES)}")

print("\n=== SimVars ===")
for name, unit, idx in SIMVARS:
    try:
        val = backend.get_simvar(name, unit, idx)
        print(f"  {name}[{idx}] ({unit}) = {val}")
    except Exception as exc:
        print(f"  {name}[{idx}] ERROR: {exc}")
