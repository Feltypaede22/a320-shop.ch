"""
Komplettes Fenix OHP AIR COND / BLEED / PRESS L-Var Set.

Quelle: fnx-aircraft-320 (S_/I_/A_OH_PNEUMATIC_*).
"""

from __future__ import annotations

# Switches (Buttons) — 0/1
SWITCH_LVARS: dict[str, str] = {
    "PACK1": "L:S_OH_PNEUMATIC_PACK_1",
    "PACK2": "L:S_OH_PNEUMATIC_PACK_2",
    "HOT_AIR": "L:S_OH_PNEUMATIC_HOT_AIR",
    "ENG1_BLEED": "L:S_OH_PNEUMATIC_ENG1_BLEED",
    "ENG2_BLEED": "L:S_OH_PNEUMATIC_ENG2_BLEED",
    "APU_BLEED": "L:S_OH_PNEUMATIC_APU_BLEED",
    "RAM_AIR": "L:S_OH_PNEUMATIC_RAM_AIR",
    "CAB_FANS": "L:S_OH_PNEUMATIC_CAB_FANS",
    "BLOWER": "L:S_OH_PNEUMATIC_BLOWER",
    "EXTRACT": "L:S_OH_PNEUMATIC_EXTRACT",
    "HOT_AIR_AFT_CARGO": "L:S_OH_PNEUMATIC_HOT_AIR_AFT_CARGO",
    "CARGO_AFT_ISOL": "L:S_OH_PNEUMATIC_CARGO_AFT_ISOL_VALVE",
    "PRESS_MODE": "L:S_OH_PNEUMATIC_PRESS_MODE",
    "PRESS_MAN": "L:S_OH_PNEUMATIC_PRESS_MAN",
    "DITCHING": "L:S_OH_PNEUMATIC_DITCHING",
    "WING_ANTI_ICE": "L:S_OH_PNEUMATIC_WING_ANTI_ICE",
    "ENG1_ANTI_ICE": "L:S_OH_PNEUMATIC_ENG1_ANTI_ICE",
    "ENG2_ANTI_ICE": "L:S_OH_PNEUMATIC_ENG2_ANTI_ICE",
}

# Rotaries
PACK_FLOW = "L:S_OH_PNEUMATIC_PACK_FLOW"  # 0=LO 1=NORM 2=HI
XBLEED = "L:S_OH_PNEUMATIC_XBLEED_SELECTOR"  # 0=SHUT 1=AUTO 2=OPEN

PACK_FLOW_LABELS = {0: "LO", 1: "NORM", 2: "HI"}
XBLEED_LABELS = {0: "SHUT", 1: "AUTO", 2: "OPEN"}

# Analog / zone temps
TEMP_LVARS: dict[str, str] = {
    "air_cond_ckpt": "L:A_OH_PNEUMATIC_COCKPIT_TEMP",
    "air_cond_fwd": "L:A_OH_PNEUMATIC_FWD_TEMP",
    "air_cond_aft": "L:A_OH_PNEUMATIC_AFT_TEMP",
    "cargo_aft_temp": "L:A_OH_PNEUMATIC_CARGO_AFT_TEMP",
    "ldg_elev": "L:A_OH_PNEUMATIC_LDG_ELEV",
}

# Annunciator lights → SR bit (muss zu hardware_config.h passen)
ANNUN_BITS: list[tuple[str, str, int]] = [
    ("PACK1_FAULT", "L:I_OH_PNEUMATIC_PACK_1_U", 0),
    ("PACK1_OFF", "L:I_OH_PNEUMATIC_PACK_1_L", 1),
    ("PACK2_FAULT", "L:I_OH_PNEUMATIC_PACK_2_U", 2),
    ("PACK2_OFF", "L:I_OH_PNEUMATIC_PACK_2_L", 3),
    ("HOT_AIR_FAULT", "L:I_OH_PNEUMATIC_HOT_AIR_U", 4),
    ("HOT_AIR_OFF", "L:I_OH_PNEUMATIC_HOT_AIR_L", 5),
    ("ENG1_BLEED_FAULT", "L:I_OH_PNEUMATIC_ENG1_BLEED_U", 6),
    ("ENG1_BLEED_OFF", "L:I_OH_PNEUMATIC_ENG1_BLEED_L", 7),
    ("ENG2_BLEED_FAULT", "L:I_OH_PNEUMATIC_ENG2_BLEED_U", 8),
    ("ENG2_BLEED_OFF", "L:I_OH_PNEUMATIC_ENG2_BLEED_L", 9),
    ("APU_BLEED_ON", "L:I_OH_PNEUMATIC_APU_BLEED_U", 10),
    ("APU_BLEED_OFF", "L:I_OH_PNEUMATIC_APU_BLEED_L", 11),
    ("RAM_AIR_ON", "L:I_OH_PNEUMATIC_RAM_AIR_L", 12),
    ("CAB_FANS_FAULT", "L:I_OH_PNEUMATIC_CAB_FANS_U", 13),
    ("CAB_FANS_OFF", "L:I_OH_PNEUMATIC_CAB_FANS_L", 14),
    ("BLOWER_FAULT", "L:I_OH_PNEUMATIC_BLOWER_U", 15),
    ("BLOWER_OFF", "L:I_OH_PNEUMATIC_BLOWER_L", 16),
    ("EXTRACT_FAULT", "L:I_OH_PNEUMATIC_EXTRACT_U", 17),
    ("EXTRACT_OFF", "L:I_OH_PNEUMATIC_EXTRACT_L", 18),
    ("HOT_AIR_CARGO_FAULT", "L:I_OH_PNEUMATIC_HOT_AIR_AFT_CARGO_U", 19),
    ("HOT_AIR_CARGO_OFF", "L:I_OH_PNEUMATIC_HOT_AIR_AFT_CARGO_L", 20),
    ("CARGO_ISOL_FAULT", "L:I_OH_PNEUMATIC_CARGO_AFT_ISOL_VALVE_U", 21),
    ("CARGO_ISOL_OFF", "L:I_OH_PNEUMATIC_CARGO_AFT_ISOL_VALVE_L", 22),
    ("PRESS_MODE_FAULT", "L:I_OH_PNEUMATIC_PRESS_MODE_U", 23),
    ("PRESS_MODE_OFF", "L:I_OH_PNEUMATIC_PRESS_MODE_L", 24),
    ("DITCHING_ON", "L:I_OH_PNEUMATIC_DITCHING_L", 25),
    ("WING_AI_FAULT", "L:I_OH_PNEUMATIC_WING_ANTI_ICE_U", 26),
    ("WING_AI_ON", "L:I_OH_PNEUMATIC_WING_ANTI_ICE_L", 27),
    ("ENG1_AI_FAULT", "L:I_OH_PNEUMATIC_ENG1_ANTI_ICE_U", 28),
    ("ENG1_AI_ON", "L:I_OH_PNEUMATIC_ENG1_ANTI_ICE_L", 29),
    ("ENG2_AI_FAULT", "L:I_OH_PNEUMATIC_ENG2_ANTI_ICE_U", 30),
    ("ENG2_AI_ON", "L:I_OH_PNEUMATIC_ENG2_ANTI_ICE_L", 31),
]


def all_subscribe_lvars() -> tuple[str, ...]:
    names: list[str] = []
    names.extend(SWITCH_LVARS.values())
    names.append(PACK_FLOW)
    names.append(XBLEED)
    names.extend(TEMP_LVARS.values())
    names.extend(lv for _, lv, _ in ANNUN_BITS)
    # unique, keep order
    seen: set[str] = set()
    out: list[str] = []
    for n in names:
        if n not in seen:
            seen.add(n)
            out.append(n)
    return tuple(out)


def annun_mask_from_snap(snap: dict[str, float | None]) -> tuple[int, dict[str, int]]:
    """Baut 32-bit SR-Maske + Detail-Dict aus Indicator-LVars (1 = Licht AN)."""
    mask = 0
    detail: dict[str, int] = {}
    for name, lvar, bit in ANNUN_BITS:
        raw = snap.get(lvar)
        on = 1 if raw is not None and float(raw) > 0.5 else 0
        detail[name] = on
        if on:
            mask |= 1 << bit
    return mask, detail


def switches_from_snap(snap: dict[str, float | None]) -> dict[str, int]:
    out: dict[str, int] = {}
    for name, lvar in SWITCH_LVARS.items():
        raw = snap.get(lvar)
        if raw is None:
            continue
        out[name] = 1 if float(raw) > 0.5 else 0
    return out
