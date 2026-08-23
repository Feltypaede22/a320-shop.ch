"""Panel-Lanes → MobiFlight Command-Channel.

In-Process-Queues bleiben getrennt (ACP-Potis vs RMP-Encoder vs TCAS), aber
der WASM-Write geht bei diesem Rig nur über ``PanelHubRmp.Command`` — die
anderen MF-Clients meldeten OK ohne Fenix-Effekt.
"""
from __future__ import annotations

MF_LANES: tuple[str, ...] = ("tcas", "rmp", "acp", "other")

# Max. Einträge pro Lane (älteste werden verworfen).
MF_LANE_MAX: dict[str, int] = {
    "tcas": 80,
    "rmp": 96,
    "acp": 160,
    "other": 64,
}

# Einziger Client, der Calculator-Sets zuverlässig in Fenix ausführt.
_WRITE_CLIENT = "PanelHubRmp"

MF_LANE_CLIENT: dict[str, str] = {
    "rmp": _WRITE_CLIENT,
    "acp": _WRITE_CLIENT,
    "tcas": _WRITE_CLIENT,
    "other": _WRITE_CLIENT,
}

MF_LVARS_CLIENT = _WRITE_CLIENT
MF_LVARS_LANE = "rmp"
MF_WRITE_CLIENT = "PanelHub"

# Explizite Lane für send_mf_command wenn keiner Infer-Text passt.
FORCE_WRITE_LANE = "rmp"


def normalize_lane(lane: str | None) -> str:
    key = (lane or "other").strip().lower()
    return key if key in MF_LANE_MAX else "other"


def lane_client_name(lane: str | None) -> str:
    return MF_LANE_CLIENT.get(normalize_lane(lane), _WRITE_CLIENT)


def all_write_client_names() -> tuple[str, ...]:
    return tuple(dict.fromkeys(MF_LANE_CLIENT[lane] for lane in MF_LANES))


def write_channels_label() -> str:
    return f"{_WRITE_CLIENT}.Command (alle Panels)"


def infer_mf_lane(text: str, *, explicit: str | None = None) -> str:
    """Queue-Lane für Fairness — WASM-CDA ist trotzdem immer PanelHubRmp."""
    if explicit:
        return normalize_lane(explicit)
    upper = (text or "").upper()
    if not upper:
        return "other"
    if any(
        token in upper
        for token in (
            "S_PED_ATC",
            "N_PED_ATC",
            "I_PED_ATC",
            "XPDR",
            "TCAS",
            "TRANSPONDER",
            "FENIX_PANEL_XPNDR",
            "XPNDR_SET",
        )
    ):
        return "tcas"
    if any(
        token in upper
        for token in (
            "E_PED_RMP",
            "N_PED_RMP",
            "S_PED_RMP",
            "I_PED_RMP",
            "PED_RMP",
            "PED-RMP",
        )
    ):
        return "rmp"
    if any(
        token in upper
        for token in (
            "PED_ACP",
            "PED-ACP",
            "ASP1",
            "ASP2",
            "A_ASP",
            "S_ASP",
            "I_ASP",
            "ACP1",
            "ACP2",
        )
    ):
        return "acp"
    return "other"
