"""WinWing FCU / EFIS keys → Fenix A320 (FSUIPC CalcCode / LVars).

Fenix FCU-Tasten werden über L:S_FCU_* und L:E_FCU_* LVars gesteuert,
nicht über generische A320_Neo H:Events. Die CalcCodes stammen aus
FSUIPC7 events.txt (FNX320_* Presets).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class FcuActionMode(str, Enum):
    CALC = "calc"           # FSUIPC CalcCode bei Druck
    CALC_HOLD = "calc_hold" # CalcCode bei Druck + Loslassen (EFIS-Tasten)
    HEVENT = "hevent"       # H:Event (Fallback)
    GRAPHQL = "graphql"     # Fenix EFB system.switches (selten)
    HOLD = "hold"           # LVar 1/0 halten (Fallback)
    PULSE = "pulse"         # LVar-Puls (Fallback)


@dataclass(frozen=True)
class FcuBinding:
    action: str
    mode: FcuActionMode = FcuActionMode.CALC
    release_action: str = ""
    fsuipc_event: str = ""
    fsuipc_release_event: str = ""
    graphql_switch: str = ""


def _btn(
    calc: str,
    *,
    event: str = "",
    gql: str = "",
) -> FcuBinding:
    return FcuBinding(calc, fsuipc_event=event, graphql_switch=gql)


def _hold(
    press_calc: str,
    release_calc: str,
    *,
    press_event: str = "",
    release_event: str = "",
    gql: str = "",
) -> FcuBinding:
    return FcuBinding(
        press_calc,
        FcuActionMode.CALC_HOLD,
        release_calc,
        fsuipc_event=press_event,
        fsuipc_release_event=release_event,
        graphql_switch=gql,
    )


# Abwärtskompatibilität
FcuLvarMode = FcuActionMode


@dataclass(frozen=True)
class FcuLvarBinding:
    lvar: str
    mode: FcuLvarMode = FcuLvarMode.CALC

    @property
    def action(self) -> str:
        return self.lvar


# Haupttabelle: WinWing-Button → FSUIPC FNX320-Event + LVar CalcCode (+ GraphQL)
WINWING_TO_FENIX: dict[str, FcuBinding] = {

    # ── FCU Drucktasten ───────────────────────────────────────────────────────
    "FcuSpdMach":      _btn("(L:S_FCU_SPD_MACH) ++ (>L:S_FCU_SPD_MACH)", event="FNX320_FCU_SPD_MACH_PUSH", gql="S_FCU_SPD_MACH"),
    "FcuLoc":          _btn("(L:S_FCU_LOC) ++ (>L:S_FCU_LOC)", event="FNX320_FCU_LOC_PUSH", gql="S_FCU_LOC"),
    "FcuHdgTrkVsFpa":  _btn("(L:S_FCU_HDGVS_TRKFPA) ++ (>L:S_FCU_HDGVS_TRKFPA)", event="FNX320_FCU_TRK_FPA_PUSH", gql="S_FCU_HDGVS_TRKFPA"),
    "FcuAp1":          _btn("(L:S_FCU_AP1) ++ (>L:S_FCU_AP1)", event="FNX320_FCU_AP1_PUSH", gql="S_FCU_AP1"),
    "FcuAp2":          _btn("(L:S_FCU_AP2) ++ (>L:S_FCU_AP2)", event="FNX320_FCU_AP2_PUSH", gql="S_FCU_AP2"),
    "FcuAThr":         _btn("(L:S_FCU_ATHR) ++ (>L:S_FCU_ATHR)", event="FNX320_FCU_ATHR_PUSH", gql="S_FCU_ATHR"),
    "FcuExped":        _btn("(L:S_FCU_EXPED) ++ (>L:S_FCU_EXPED)", event="FNX320_FCU_EXPED_PUSH", gql="S_FCU_EXPED"),
    "FcuMetricAlt":    _btn("(L:S_FCU_METRIC_ALT) ++ (>L:S_FCU_METRIC_ALT)", event="FNX320_FCU_METRIC_ALT_PUSH", gql="S_FCU_METRIC_ALT"),
    "FcuAppr":         _btn("(L:S_FCU_APPR) ++ (>L:S_FCU_APPR)", event="FNX320_FCU_APPR_PUSH", gql="S_FCU_APPR"),

    # ── Geschwindigkeitsknopf ──────────────────────────────────────────────────
    "FcuSpdDec":       _btn("(L:E_FCU_SPEED) -- (>L:E_FCU_SPEED)", event="FNX320_FCU_SPEED_KNOB_DEC"),
    "FcuSpdInc":       _btn("(L:E_FCU_SPEED) ++ (>L:E_FCU_SPEED)", event="FNX320_FCU_SPEED_KNOB_INC"),
    "FcuSpdPush":      _btn("(L:S_FCU_SPEED) -- (>L:S_FCU_SPEED)", event="FNX320_FCU_SPEED_KNOB_PUSH"),
    "FcuSpdPull":      _btn("(L:S_FCU_SPEED) ++ (>L:S_FCU_SPEED)", event="FNX320_FCU_SPEED_KNOB_PULL"),

    # ── Kursknopf ────────────────────────────────────────────────────────────
    "FcuHdgDec":       _btn("(L:E_FCU_HEADING) -- (>L:E_FCU_HEADING)", event="FNX320_FCU_HEADING_KNOB_DEC"),
    "FcuHdgInc":       _btn("(L:E_FCU_HEADING) ++ (>L:E_FCU_HEADING)", event="FNX320_FCU_HEADING_KNOB_INC"),
    "FcuHdgPush":      _btn("(L:S_FCU_HEADING) -- (>L:S_FCU_HEADING)", event="FNX320_FCU_HEADING_KNOB_PUSH"),
    "FcuHdgPull":      _btn("(L:S_FCU_HEADING) ++ (>L:S_FCU_HEADING)", event="FNX320_FCU_HEADING_KNOB_PULL"),

    # ── Höhenknopf ───────────────────────────────────────────────────────────
    "FcuAltDec":       _btn("(L:E_FCU_ALTITUDE) -- (>L:E_FCU_ALTITUDE)", event="FNX320_FCU_ALTITUDE_KNOB_DEC"),
    "FcuAltInc":       _btn("(L:E_FCU_ALTITUDE) ++ (>L:E_FCU_ALTITUDE)", event="FNX320_FCU_ALTITUDE_KNOB_INC"),
    "FcuAltPush":      _btn("(L:S_FCU_ALTITUDE) -- (>L:S_FCU_ALTITUDE)", event="FNX320_FCU_ALTITUDE_KNOB_PUSH"),
    "FcuAltPull":      _btn("(L:S_FCU_ALTITUDE) ++ (>L:S_FCU_ALTITUDE)", event="FNX320_FCU_ALTITUDE_KNOB_PULL"),
    "FcuAlt100":       _btn("0 (>L:S_FCU_ALTITUDE_SCALE)", event="FNX320_FCU_ALTITUDE_SCALE_100", gql="S_FCU_ALT_INCREMENT"),
    "FcuAlt1000":      _btn("1 (>L:S_FCU_ALTITUDE_SCALE)", event="FNX320_FCU_ALTITUDE_SCALE_1000"),

    # ── VS/FPA-Knopf ─────────────────────────────────────────────────────────
    "FcuVsDec":        _btn("(L:E_FCU_VS) -- (>L:E_FCU_VS)", event="FNX320_FCU_VS_KNOB_DEC"),
    "FcuVsInc":        _btn("(L:E_FCU_VS) ++ (>L:E_FCU_VS)", event="FNX320_FCU_VS_KNOB_INC"),
    "FcuVsPush":       _btn("(L:S_FCU_VERTICAL_SPEED) -- (>L:S_FCU_VERTICAL_SPEED)", event="FNX320_FCU_VS_KNOB_PUSH"),
    "FcuVsPull":       _btn("(L:S_FCU_VERTICAL_SPEED) ++ (>L:S_FCU_VERTICAL_SPEED)", event="FNX320_FCU_VS_KNOB_PULL"),

    # ── EFIS LINKS (Captain) ─────────────────────────────────────────────────
    "LeftFd":          _hold("1 (>L:S_FCU_EFIS1_FD)", "0 (>L:S_FCU_EFIS1_FD)", press_event="FNX320_EFIS_1_FD_Button_Press", release_event="FNX320_EFIS_1_FD_Button_Release", gql="S_FCU_EFIS1_FD"),
    "LeftLs":          _hold("1 (>L:S_FCU_EFIS1_LS)", "0 (>L:S_FCU_EFIS1_LS)", press_event="FNX320_EFIS_1_LS_Button_Press", release_event="FNX320_EFIS_1_LS_Button_Release", gql="S_FCU_EFIS1_LS"),
    "LeftCstr":        _hold("1 (>L:S_FCU_EFIS1_CSTR)", "0 (>L:S_FCU_EFIS1_CSTR)", press_event="FNX320_EFIS_1_CSTR_Button_Press", release_event="FNX320_EFIS_1_CSTR_Button_Release"),
    "LeftWpt":         _hold("1 (>L:S_FCU_EFIS1_WPT)", "0 (>L:S_FCU_EFIS1_WPT)", press_event="FNX320_EFIS_1_WPT_Button_Press", release_event="FNX320_EFIS_1_WPT_Button_Release"),
    "LeftVorD":        _hold("1 (>L:S_FCU_EFIS1_VORD)", "0 (>L:S_FCU_EFIS1_VORD)", press_event="FNX320_EFIS_1_VORD_Button_Press", release_event="FNX320_EFIS_1_VORD_Button_Release"),
    "LeftNdb":         _hold("1 (>L:S_FCU_EFIS1_NDB)", "0 (>L:S_FCU_EFIS1_NDB)", press_event="FNX320_EFIS_1_NDB_Button_Press", release_event="FNX320_EFIS_1_NDB_Button_Release"),
    "LeftArpt":        _hold("1 (>L:S_FCU_EFIS1_ARPT)", "0 (>L:S_FCU_EFIS1_ARPT)", press_event="FNX320_EFIS_1_ARPT_Button_Press", release_event="FNX320_EFIS_1_ARPT_Button_Release"),

    "LeftBaroPush":    _btn("(L:S_FCU_EFIS1_BARO_STD) -- (>L:S_FCU_EFIS1_BARO_STD)", event="FNX320_EFIS_L_Baro_Knob_Push"),
    "LeftBaroPull":    _btn("(L:S_FCU_EFIS1_BARO_STD) ++ (>L:S_FCU_EFIS1_BARO_STD)", event="FNX320_EFIS_L_Baro_Knob_Pull"),
    "LeftBaroDec":     _btn("(L:E_FCU_EFIS1_BARO) -- (>L:E_FCU_EFIS1_BARO)", event="FNX320_EFIS_L_BARO_KNOB_DEC"),
    "LeftBaroInc":     _btn("(L:E_FCU_EFIS1_BARO) ++ (>L:E_FCU_EFIS1_BARO)", event="FNX320_EFIS_L_BARO_KNOB_INC"),
    "LeftInHg":        _btn("0 (>L:S_FCU_EFIS1_BARO_MODE)", event="FNX320_EFIS_L_BARO_MODE_INHG"),
    "LeftHPa":         _btn("1 (>L:S_FCU_EFIS1_BARO_MODE)", event="FNX320_EFIS_L_BARO_MODE_HPA"),

    "LeftModeLs":      _btn("0 (>L:S_FCU_EFIS1_ND_MODE)", event="FNX320_EFIS_L_ND_MODE_LS"),
    "LeftModeVor":     _btn("1 (>L:S_FCU_EFIS1_ND_MODE)", event="FNX320_EFIS_L_ND_MODE_VOR"),
    "LeftModeNav":     _btn("2 (>L:S_FCU_EFIS1_ND_MODE)", event="FNX320_EFIS_L_ND_MODE_NAV"),
    "LeftModeArc":     _btn("3 (>L:S_FCU_EFIS1_ND_MODE)", event="FNX320_EFIS_L_ND_MODE_ARC"),
    "LeftModePlan":    _btn("4 (>L:S_FCU_EFIS1_ND_MODE)", event="FNX320_EFIS_L_ND_MODE_PLAN"),

    "LeftRange10":     _btn("0 (>L:S_FCU_EFIS1_ND_ZOOM)", event="FNX320_EFIS_L_ND_RANGE_10"),
    "LeftRange20":     _btn("1 (>L:S_FCU_EFIS1_ND_ZOOM)", event="FNX320_EFIS_L_ND_RANGE_20"),
    "LeftRange40":     _btn("2 (>L:S_FCU_EFIS1_ND_ZOOM)", event="FNX320_EFIS_L_ND_RANGE_40"),
    "LeftRange80":     _btn("3 (>L:S_FCU_EFIS1_ND_ZOOM)", event="FNX320_EFIS_L_ND_RANGE_80"),
    "LeftRange160":    _btn("4 (>L:S_FCU_EFIS1_ND_ZOOM)", event="FNX320_EFIS_L_ND_RANGE_160"),
    "LeftRange320":    _btn("5 (>L:S_FCU_EFIS1_ND_ZOOM)", event="FNX320_EFIS_L_ND_RANGE_320"),

    "LeftNeedle1Adf":  _btn("0 (>L:S_FCU_EFIS1_NAV1)", event="FNX320_EFIS_1_NAV_1_SWITCH_ADF"),
    "LeftNeedle1Off":  _btn("1 (>L:S_FCU_EFIS1_NAV1)", event="FNX320_EFIS_1_NAV_1_SWITCH_OFF"),
    "LeftNeedle1Vor":  _btn("2 (>L:S_FCU_EFIS1_NAV1)", event="FNX320_EFIS_1_NAV_1_SWITCH_VOR"),
    "LeftNeedle2Adf":  _btn("0 (>L:S_FCU_EFIS1_NAV2)", event="FNX320_EFIS_1_NAV_2_SWITCH_ADF"),
    "LeftNeedle2Off":  _btn("1 (>L:S_FCU_EFIS1_NAV2)", event="FNX320_EFIS_1_NAV_2_SWITCH_OFF"),
    "LeftNeedle2Vor":  _btn("2 (>L:S_FCU_EFIS1_NAV2)", event="FNX320_EFIS_1_NAV_2_SWITCH_VOR"),

    # ── EFIS RECHTS (First Officer) ────────────────────────────────────────────
    "RightFd":         _hold("1 (>L:S_FCU_EFIS2_FD)", "0 (>L:S_FCU_EFIS2_FD)", press_event="FNX320_EFIS_2_FD_Button_Press", release_event="FNX320_EFIS_2_FD_Button_Release", gql="S_FCU_EFIS2_FD"),
    "RightLs":         _hold("1 (>L:S_FCU_EFIS2_LS)", "0 (>L:S_FCU_EFIS2_LS)", press_event="FNX320_EFIS_2_LS_Button_Press", release_event="FNX320_EFIS_2_LS_Button_Release", gql="S_FCU_EFIS2_LS"),
    "RightCstr":       _hold("1 (>L:S_FCU_EFIS2_CSTR)", "0 (>L:S_FCU_EFIS2_CSTR)", press_event="FNX320_EFIS_2_CSTR_Button_Press", release_event="FNX320_EFIS_2_CSTR_Button_Release"),
    "RightWpt":        _hold("1 (>L:S_FCU_EFIS2_WPT)", "0 (>L:S_FCU_EFIS2_WPT)", press_event="FNX320_EFIS_2_WPT_Button_Press", release_event="FNX320_EFIS_2_WPT_Button_Release"),
    "RightVorD":       _hold("1 (>L:S_FCU_EFIS2_VORD)", "0 (>L:S_FCU_EFIS2_VORD)", press_event="FNX320_EFIS_2_VORD_Button_Press", release_event="FNX320_EFIS_2_VORD_Button_Release"),
    "RightNdb":        _hold("1 (>L:S_FCU_EFIS2_NDB)", "0 (>L:S_FCU_EFIS2_NDB)", press_event="FNX320_EFIS_2_NDB_Button_Press", release_event="FNX320_EFIS_2_NDB_Button_Release"),
    "RightArpt":       _hold("1 (>L:S_FCU_EFIS2_ARPT)", "0 (>L:S_FCU_EFIS2_ARPT)", press_event="FNX320_EFIS_2_ARPT_Button_Press", release_event="FNX320_EFIS_2_ARPT_Button_Release"),

    "RightBaroPush":   _btn("(L:S_FCU_EFIS2_BARO_STD) -- (>L:S_FCU_EFIS2_BARO_STD)", event="FNX320_EFIS_R_Baro_Knob_Push"),
    "RightBaroPull":   _btn("(L:S_FCU_EFIS2_BARO_STD) ++ (>L:S_FCU_EFIS2_BARO_STD)", event="FNX320_EFIS_R_Baro_Knob_Pull"),
    "RightBaroDec":    _btn("(L:E_FCU_EFIS2_BARO) -- (>L:E_FCU_EFIS2_BARO)", event="FNX320_EFIS_R_BARO_KNOB_DEC"),
    "RightBaroInc":    _btn("(L:E_FCU_EFIS2_BARO) ++ (>L:E_FCU_EFIS2_BARO)", event="FNX320_EFIS_R_BARO_KNOB_INC"),
    "RightInHg":       _btn("0 (>L:S_FCU_EFIS2_BARO_MODE)", event="FNX320_EFIS_R_BARO_MODE_INHG"),
    "RightHPa":        _btn("1 (>L:S_FCU_EFIS2_BARO_MODE)", event="FNX320_EFIS_R_BARO_MODE_HPA"),

    "RightModeLs":     _btn("0 (>L:S_FCU_EFIS2_ND_MODE)", event="FNX320_EFIS_R_ND_MODE_LS"),
    "RightModeVor":    _btn("1 (>L:S_FCU_EFIS2_ND_MODE)", event="FNX320_EFIS_R_ND_MODE_VOR"),
    "RightModeNav":    _btn("2 (>L:S_FCU_EFIS2_ND_MODE)", event="FNX320_EFIS_R_ND_MODE_NAV"),
    "RightModeArc":    _btn("3 (>L:S_FCU_EFIS2_ND_MODE)", event="FNX320_EFIS_R_ND_MODE_ARC"),
    "RightModePlan":   _btn("4 (>L:S_FCU_EFIS2_ND_MODE)", event="FNX320_EFIS_R_ND_MODE_PLAN"),

    "RightRange10":    _btn("0 (>L:S_FCU_EFIS2_ND_ZOOM)", event="FNX320_EFIS_R_ND_RANGE_10"),
    "RightRange20":    _btn("1 (>L:S_FCU_EFIS2_ND_ZOOM)", event="FNX320_EFIS_R_ND_RANGE_20"),
    "RightRange40":    _btn("2 (>L:S_FCU_EFIS2_ND_ZOOM)", event="FNX320_EFIS_R_ND_RANGE_40"),
    "RightRange80":    _btn("3 (>L:S_FCU_EFIS2_ND_ZOOM)", event="FNX320_EFIS_R_ND_RANGE_80"),
    "RightRange160":   _btn("4 (>L:S_FCU_EFIS2_ND_ZOOM)", event="FNX320_EFIS_R_ND_RANGE_160"),
    "RightRange320":   _btn("5 (>L:S_FCU_EFIS2_ND_ZOOM)", event="FNX320_EFIS_R_ND_RANGE_320"),

    "RightNeedle1Adf": _btn("0 (>L:S_FCU_EFIS2_NAV1)", event="FNX320_EFIS_2_NAV_1_SWITCH_ADF"),
    "RightNeedle1Off": _btn("1 (>L:S_FCU_EFIS2_NAV1)", event="FNX320_EFIS_2_NAV_1_SWITCH_OFF"),
    "RightNeedle1Vor": _btn("2 (>L:S_FCU_EFIS2_NAV1)", event="FNX320_EFIS_2_NAV_1_SWITCH_VOR"),
    "RightNeedle2Adf": _btn("0 (>L:S_FCU_EFIS2_NAV2)", event="FNX320_EFIS_2_NAV_2_SWITCH_ADF"),
    "RightNeedle2Off": _btn("1 (>L:S_FCU_EFIS2_NAV2)", event="FNX320_EFIS_2_NAV_2_SWITCH_OFF"),
    "RightNeedle2Vor": _btn("2 (>L:S_FCU_EFIS2_NAV2)", event="FNX320_EFIS_2_NAV_2_SWITCH_VOR"),
}


def binding_for_button(button_name: str) -> FcuBinding | None:
    return WINWING_TO_FENIX.get(button_name.strip())
