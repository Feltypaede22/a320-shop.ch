"""WinWing FCU / EFIS USB-Konstanten (VID 0x4098)."""

from __future__ import annotations

from dataclasses import dataclass

WINWING_VID = 0x4098

WINWING_FCU_PID_SOLO = 0xBB10
WINWING_FCU_PID_EFIS_L = 0xBC1D
WINWING_FCU_PID_EFIS_R = 0xBC1E
WINWING_FCU_PID_EFIS_BOTH = 0xBA01

FCU_PRODUCT_IDS: dict[int, str] = {
    WINWING_FCU_PID_SOLO: "FCU",
    WINWING_FCU_PID_EFIS_L: "FCU + EFIS-L",
    WINWING_FCU_PID_EFIS_R: "FCU + EFIS-R",
    WINWING_FCU_PID_EFIS_BOTH: "FCU + EFIS-L/R",
}

# Rolle wie beim MCDU (CAPTAIN / CO-PILOT) — abgeleitet vom WinWing PID.
FCU_ROLE_BY_PID: dict[int, str] = {
    WINWING_FCU_PID_SOLO: "CAPTAIN",
    WINWING_FCU_PID_EFIS_L: "CAPTAIN",
    WINWING_FCU_PID_EFIS_R: "CO-PILOT",
    WINWING_FCU_PID_EFIS_BOTH: "CAPTAIN + CO-PILOT",
}

SPLASH_DURATION_S = 3.0
DEFAULT_FCU_SPLASH = ("   ", "   ", "FENIX", "A320")

FCU_LED_NAMES: dict[int, str] = {
    0: "BACKLIGHT",
    1: "SCREEN",
    3: "LOC",
    5: "AP1",
    7: "AP2",
    9: "A/THR",
    11: "EXPED",
    13: "APPR",
    17: "FLAG",
    30: "EXPED_Y",
}

EFIS_LED_OFFSETS: dict[str, dict[int, str]] = {
    "R": {
        0: "BACKLIGHT",
        1: "SCREEN",
        2: "FLAG",
        3: "FD",
        4: "LS",
        5: "CSTR",
        6: "WPT",
        7: "VOR.D",
        8: "NDB",
        9: "ARPT",
    },
    "L": {
        0: "BACKLIGHT",
        1: "SCREEN",
        2: "FLAG",
        3: "FD",
        4: "LS",
        5: "CSTR",
        6: "WPT",
        7: "VOR.D",
        8: "NDB",
        9: "ARPT",
    },
}


@dataclass(frozen=True)
class FcuDeviceProfile:
    pid: int
    label: str
    has_fcu: bool = True
    has_efis_l: bool = False
    has_efis_r: bool = False


FCU_DEVICE_PROFILES: dict[int, FcuDeviceProfile] = {
    WINWING_FCU_PID_SOLO: FcuDeviceProfile(WINWING_FCU_PID_SOLO, "FCU"),
    WINWING_FCU_PID_EFIS_L: FcuDeviceProfile(
        WINWING_FCU_PID_EFIS_L, "FCU + EFIS-L", has_efis_l=True
    ),
    WINWING_FCU_PID_EFIS_R: FcuDeviceProfile(
        WINWING_FCU_PID_EFIS_R, "FCU + EFIS-R", has_efis_r=True
    ),
    WINWING_FCU_PID_EFIS_BOTH: FcuDeviceProfile(
        WINWING_FCU_PID_EFIS_BOTH,
        "FCU + EFIS-L/R",
        has_efis_l=True,
        has_efis_r=True,
    ),
}
