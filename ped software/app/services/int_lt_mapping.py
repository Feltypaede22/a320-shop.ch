"""
Multi-A320 INT LT / Panel / Dome Lighting → normalisiert 0 / 1 / 2.

Unterstützt:
  - Standard MSFS (Asobo / Inibuilds): LIGHT PANEL / LIGHT POTENTIOMETER / LIGHT DOME
  - FlyByWire A32NX: LIGHT POTENTIOMETER:86 (OVHD INTEG) + optionale LVars
  - Fenix: L:A_OH_LIGHTING_OVD (OVHD Integ, 0..1) / L:S_OH_INT_LT (Fallback)
"""

from __future__ import annotations

from typing import Optional

# ---------------------------------------------------------------------------
# Subscribe-Liste (WASM / MobiFlight live names)
# ---------------------------------------------------------------------------
INT_LT_SOURCES: tuple[str, ...] = (
    # Fenix OVHD Integ-Poti (HubHop / PanelHub Standard)
    "L:A_OH_LIGHTING_OVD",
    "L:S_OH_INT_LT",
    "L:A324_INT_LT",
    "L:A320_Neo_Interior_INT_LT",  # Fallback Asobo
    # FlyByWire A32NX (Community / ältere Presets)
    "L:A32NX_OVHD_INT_LT_INTEG_LT_KNOB",
    "L:A32NX_OVHD_INTLT_INTEG",
    # FBW offizielle API: OVHD INTEG = Pot 86 (0..100)
    "(A:LIGHT POTENTIOMETER:86, Percent)",
    # FBW Dome Helligkeit
    "(A:LIGHT POTENTIOMETER:7, Percent)",
    # Standard MSFS Panel / Dome
    "(A:LIGHT PANEL:1, Percent)",
    "(A:LIGHT POTENTIOMETER:1, Percent)",
    "(A:LIGHT DOME:1, Bool)",
    "(A:LIGHT DOME, Bool)",
)

# Quellen-Priorität beim gleichzeitigen Update (höher = wichtiger)
_SOURCE_PRIORITY: tuple[str, ...] = (
    "A_OH_LIGHTING_OVD",
    "A320_NEO_INTERIOR_INT_LT",
    "S_OH_INT_LT",
    "A324_INT_LT",
    "A32NX_OVHD_INT_LT_INTEG_LT_KNOB",
    "A32NX_OVHD_INTLT_INTEG",
    "LIGHT POTENTIOMETER:86",
    "LIGHT PANEL:1",
    "LIGHT POTENTIOMETER:1",
    "LIGHT POTENTIOMETER:7",
    "LIGHT DOME",
)


def normalize_int_lt_value(raw_val: float | int | bool | None) -> int:
    """
    Mappt Rohwert → 0 (OFF) / 1 (DIM) / 2 (BRT).

    - Diskret 0/1/2 → direkt
    - Prozent 0..100 → 0 | 1..50 | 51..100
    - Normiert 0.0..1.0 → 0 | ≤0.5 | >0.5
    - Bool → 0 / 2
    """
    if raw_val is None:
        return 0
    if isinstance(raw_val, bool):
        return 2 if raw_val else 0

    try:
        v = float(raw_val)
    except (TypeError, ValueError):
        return 0

    # Exakte Stufen 0 / 1 / 2
    if abs(v - round(v)) < 1e-6:
        iv = int(round(v))
        if iv in (0, 1, 2):
            return iv

    # Prozent 0..100 (typisch LIGHT POTENTIOMETER)
    if 0.0 <= v <= 100.0 and v > 2.0 + 1e-6:
        if v <= 0.0:
            return 0
        if v <= 50.0:
            return 1
        return 2

    # 0..1 Potentiometer
    if 0.0 <= v <= 1.0:
        if v <= 0.0:
            return 0
        if v <= 0.50:
            return 1
        return 2

    # Fallback clamp
    return max(0, min(2, int(round(v))))


def is_int_lt_source(name: str) -> bool:
    """True wenn Variable als INT LT / Panel / Dome behandelt werden soll."""
    key = (name or "").upper().replace(" ", "")
    if not key:
        return False
    compact = key.replace("(", "").replace(")", "").replace(",", "").replace(" ", "")

    # Ausschlüsse zuerst — sonst matched S_OH_INT_LT ⊂ S_OH_INT_LT_EMER_OFF
    if any(
        bad in compact
        for bad in (
            "ANN_LT",
            "ANNLT",
            "INTLT_ANN",
            "EMER",
            "PEDESTAL",
            "FLOOD",
            "MAP_",
            "SIGNS",
            "LANDING",
            "RWY",
            "BEACON",
            "STROBE",
            "DOME",
            "STBY",
            "COMPASS",
        )
    ):
        return False

    needles = (
        "A320_NEO_INTERIOR_INT_LT",
        "S_OH_INT_LT",
        "A324_INT_LT",
        "A32NX_OVHD_INT_LT_INTEG",
        "A32NX_OVHD_INTLT_INTEG",
        "LIGHTPOTENTIOMETER:86",
        "LIGHTPOTENTIOMETER:7",
        "LIGHTPOTENTIOMETER:1",
        "LIGHTPANEL:1",
        "LIGHTDOME",
        "LIGHTDOME",
    )
    # Leerzeichen/Klammern raus, aber ":" behalten — sonst matched
    # LIGHTPOTENTIOMETER:1 fälschlich in ...POTENTIOMETER:15.
    for n in needles:
        token = n.replace(" ", "")
        idx = compact.find(token)
        if idx < 0:
            continue
        end = idx + len(token)
        # Token-Ende: nicht weiter mit Ziffer ODER Underscore+Buchstabe
        # (S_OH_INT_LT ⊂ S_OH_INT_LT_EMER_OFF / …_DOME).
        if end < len(compact):
            nxt = compact[end]
            if nxt.isdigit():
                continue
            if nxt == "_" and end + 1 < len(compact) and compact[end + 1].isalpha():
                # Erlaubt nur exakte INTEG-Suffixe
                rest = compact[end + 1 :]
                if not rest.startswith("INTEG"):
                    continue
        return True
    # Generisch INT_LT / INTEG_LT am Overhead
    if "INT_LT" in compact or "INTEG_LT" in compact or "INTLT_INTEG" in compact:
        if "ANN" in compact or "EMER" in compact or "PED" in compact:
            return False
        # Nur reine Integ-/Panel-Quellen, keine EXT/Signs
        if "EXT_" in compact:
            return False
        return True
    return False


def source_priority(name: str) -> int:
    key = (name or "").upper()
    for i, token in enumerate(_SOURCE_PRIORITY):
        if token in key:
            return len(_SOURCE_PRIORITY) - i
    return 0


def describe_mapping(name: str, raw: float, mapped: int) -> str:
    return (
        f"[SIMVAR DETECTED] Quelle: {name} | Rohwert: {raw} -> Mapping: {mapped}"
    )
