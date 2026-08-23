"""ACP-Encoder / Poti → Lautstärke-Ziele (Fenix LVar oder Windows-App)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

VolumeKind = Literal["fenix_lvar", "windows_app", "swr", "none"]

# Hardware-Encoder am Pedestal-ACP (FeltyPaede)
ACP_ENCODER_IDS: tuple[str, ...] = tuple(f"ENC{index}" for index in range(1, 16))

# Standard-Bezeichnung am Panel (zur Anzeige in den Einstellungen)
ACP_ENCODER_HARDWARE_LABELS: dict[str, str] = {
    "ENC1": "VHF1",
    "ENC2": "VHF2",
    "ENC3": "VHF3",
    "ENC4": "HF1",
    "ENC5": "HF2",
    "ENC6": "INT",
    "ENC7": "CAB",
    "ENC8": "PA",
    "ENC9": "NAV1",
    "ENC10": "NAV2",
    "ENC11": "MKR",
    "ENC12": "ILS",
    "ENC13": "ADF1",
    "ENC14": "ADF2",
    "ENC15": "BFO",
}

# Feltypaede ACP: Volume-Poti = MUX-Kanal (nicht ENC-Rotation).
ACP_MUX_CHANNEL_TO_ENCODER: dict[int, str] = {
    1: "ENC1",
    2: "ENC2",
    3: "ENC3",
    4: "ENC4",
    5: "ENC5",
    6: "ENC6",
    7: "ENC7",
    # MUX8 = MLS → kein Encoder-Router-Ziel; acp.json schreibt A_ASP_MLS_VOLUME direkt.
    9: "ENC13",
    10: "ENC14",
    11: "ENC9",
    12: "ENC10",
    13: "ENC11",
    14: "ENC12",
    15: "ENC8",
}

DEFAULT_ENCODER_TARGETS: dict[str, str] = {
    "ENC1": "vhf1",
    "ENC2": "vhf2",
    "ENC3": "vhf3",
    "ENC4": "hf1",
    "ENC5": "hf2",
    "ENC6": "int",
    "ENC7": "swr",
    "ENC8": "pa",
    "ENC9": "nav1",
    "ENC10": "nav2",
    "ENC11": "mkr",
    "ENC12": "ils",
    "ENC13": "adf1",
    "ENC14": "adf2",
    "ENC15": "bfo",
}

FENIX_VOLUME_STEP = 0.05
WINDOWS_VOLUME_STEP = 0.05


@dataclass(frozen=True)
class VolumeTarget:
    target_id: str
    label: str
    kind: VolumeKind
    lvar: str = ""
    app_patterns: tuple[str, ...] = ()
    process_patterns: tuple[str, ...] = ()


VOLUME_TARGETS: dict[str, VolumeTarget] = {
    "none": VolumeTarget("none", "— (deaktiviert)", "none"),
    "vhf1": VolumeTarget("vhf1", "VHF1 (ACP)", "fenix_lvar", lvar="A_ASP_VHF_1_VOLUME"),
    "vhf2": VolumeTarget("vhf2", "VHF2 (ACP)", "fenix_lvar", lvar="A_ASP_VHF_2_VOLUME"),
    "vhf3": VolumeTarget("vhf3", "VHF3 (ACP)", "fenix_lvar", lvar="A_ASP_VHF_3_VOLUME"),
    "hf1": VolumeTarget("hf1", "HF1 (ACP)", "fenix_lvar", lvar="A_ASP_HF_1_VOLUME"),
    "hf2": VolumeTarget("hf2", "HF2 (ACP)", "fenix_lvar", lvar="A_ASP_HF_2_VOLUME"),
    "int": VolumeTarget("int", "INT (ACP)", "fenix_lvar", lvar="A_ASP_INT_VOLUME"),
    "cab": VolumeTarget("cab", "CAB (ACP)", "fenix_lvar", lvar="A_ASP_CAB_VOLUME"),
    "swr": VolumeTarget("swr", "Crew Ansagen", "swr"),
    "pa": VolumeTarget("pa", "PA (ACP)", "fenix_lvar", lvar="A_ASP_PA_VOLUME"),
    "nav1": VolumeTarget("nav1", "NAV1 (ACP)", "fenix_lvar", lvar="A_ASP_NAV_1_VOLUME"),
    "nav2": VolumeTarget("nav2", "NAV2 (ACP)", "fenix_lvar", lvar="A_ASP_NAV_2_VOLUME"),
    "mkr": VolumeTarget("mkr", "MKR (ACP)", "fenix_lvar", lvar="A_ASP_MKR_VOLUME"),
    "ils": VolumeTarget("ils", "ILS (ACP)", "fenix_lvar", lvar="A_ASP_ILS_VOLUME"),
    "adf1": VolumeTarget("adf1", "ADF1 (ACP)", "fenix_lvar", lvar="A_ASP_ADF_1_VOLUME"),
    "adf2": VolumeTarget("adf2", "ADF2 (ACP)", "fenix_lvar", lvar="A_ASP_ADF_2_VOLUME"),
    "bfo": VolumeTarget("bfo", "BFO (ACP)", "fenix_lvar", lvar="A_ASP_BFO_VOLUME"),
    "msfs": VolumeTarget(
        "msfs",
        "MSFS",
        "windows_app",
        app_patterns=("flightsimulator",),
        process_patterns=("flightsimulator.exe", "flightsimulator2024.exe"),
    ),
    "gsx": VolumeTarget(
        "gsx",
        "GSX",
        "windows_app",
        app_patterns=("couatl", "gsx", "fsl", "flightsimulator"),
        process_patterns=(
            "couatl",
            "gsx",
            "fsl",
            "flightsimulator.exe",
            "flightsimulator2024.exe",
        ),
    ),
    "live_atc": VolumeTarget(
        "live_atc",
        "Live ATC",
        "windows_app",
        app_patterns=(
            "pilotedge",
            "beyondatc",
            "sayintentions",
            "oncourse",
            "chatter",
            "fs-atc",
            "fsatc",
            "atc chatter",
        ),
        process_patterns=(
            "pilotedge",
            "beyondatc",
            "sayintentions",
            "oncourse",
            "chatter",
            "fsatcchatter",
            "fs-atc-chatter",
            "fs-atc",
            "fsatc",
        ),
    ),
    "chatter": VolumeTarget(
        "chatter",
        "Chatter",
        "windows_app",
        app_patterns=(
            "discord",
            "teamspeak",
            "ts3",
            "mumble",
            "fs-atc",
            "fsatc",
            "atc chatter",
        ),
        process_patterns=(
            "discord",
            "teamspeak",
            "ts3",
            "mumble",
            "fsatcchatter",
            "fs-atc-chatter",
            "fs-atc",
            "fsatc",
        ),
    ),
    "ivao": VolumeTarget(
        "ivao",
        "IVAO",
        "windows_app",
        app_patterns=("ivao", "altorouter", "pilotcore"),
        process_patterns=("ivao", "altorouter", "pilotcore"),
    ),
    "vatsim": VolumeTarget(
        "vatsim",
        "VATSIM",
        "windows_app",
        app_patterns=("vpilot", "xpilot", "vatsim"),
        process_patterns=("vpilot", "xpilot", "vatsim"),
    ),
    "tower": VolumeTarget(
        "tower",
        "Tower / PF3",
        "windows_app",
        app_patterns=("activesky", "hoppie", "pf3", "ivac"),
        process_patterns=("activesky", "hoppie", "pf3", "ivac"),
    ),
}

# Reihenfolge im Aufklapp-Menü — zuerst Windows/Voice, dann Fenix-ACP.
VOLUME_TARGET_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "windows",
        ("msfs", "gsx", "live_atc", "chatter", "ivao", "vatsim"),
    ),
    (
        "announcements",
        ("swr",),
    ),
    (
        "acp",
        (
            "vhf1",
            "vhf2",
            "vhf3",
            "hf1",
            "hf2",
            "int",
            "cab",
            "pa",
            "nav1",
            "nav2",
            "mkr",
            "ils",
            "adf1",
            "adf2",
            "bfo",
        ),
    ),
    (
        "other",
        ("tower", "none"),
    ),
)

VOLUME_TARGET_ORDER: tuple[str, ...] = tuple(
    target_id
    for _group, ids in VOLUME_TARGET_GROUPS
    for target_id in ids
)


def mux_hardware_to_encoder_id(hardware_name: str) -> str | None:
    """ACP1-MUX:7 → ENC7 (Sound-Tab-Zuordnung für Hardware-Potis)."""
    name = (hardware_name or "").strip().upper()
    if not name or "MUX2" in name:
        return None
    channel_text = ""
    if ":" in name:
        channel_text = name.rsplit(":", 1)[-1]
    elif name.startswith("MUX"):
        channel_text = name[3:]
    if not channel_text.isdigit():
        return None
    return ACP_MUX_CHANNEL_TO_ENCODER.get(int(channel_text))


def normalize_encoder_id(name: str) -> str | None:
    upper = (name or "").strip().upper()
    if upper.startswith("ENC") and upper[3:].isdigit():
        return f"ENC{int(upper[3:])}"
    return None


def resolve_target(target_id: str | None) -> VolumeTarget | None:
    if not target_id:
        return None
    key = str(target_id).strip().lower()
    if key == "chat":
        key = "chatter"
    target = VOLUME_TARGETS.get(key)
    if target is not None:
        return target
    return None


def fenix_volume_lvar_for_module(lvar: str, module_name: str = "") -> str:
    """Captain ACP → A_ASP_* ; First Officer ACP → A_ASP2_*."""
    key = (lvar or "").strip()
    if not key:
        return key
    short = key.removeprefix("L:")
    if (module_name or "").strip().upper() == "ACP-FO":
        if short.startswith("A_ASP2_"):
            return short
        if short.startswith("A_ASP_"):
            return short.replace("A_ASP_", "A_ASP2_", 1)
    return short


def build_fenix_volume_encoder_action(lvar: str, *, brighter: bool) -> str:
    step = FENIX_VOLUME_STEP
    if brighter:
        return (
            f"MSFS2020CustomInputAction | (L:{lvar}) {step} + 1 min (>L:{lvar})"
        )
    return f"MSFS2020CustomInputAction | (L:{lvar}) {step} - 0 max (>L:{lvar})"


def encoder_target_label(enc_id: str, target_id: str | None) -> str:
    hardware = ACP_ENCODER_HARDWARE_LABELS.get(enc_id, enc_id)
    target = resolve_target(target_id) or resolve_target(DEFAULT_ENCODER_TARGETS.get(enc_id))
    if target is None or target.kind == "none":
        return f"{hardware} → —"
    return f"{hardware} → {target.label}"
