"""Fenix RMP LVARs — Captain (RMP1) und First Officer (RMP2)."""
from __future__ import annotations

from dataclasses import dataclass

RMP_FREQ_SENTINEL = 118000
RMP_DISPLAY_WIDTH = 7
RMP_DIGIT_COUNT = 7
# Fenix N_PED_RMP* — Encoder-Schrittweiten (Hz×1000 bzw. Grad im Course-Modus)
# VHF 8.33: Fenix N_PED_* in kHz → Innen oft 5 (118.005), Außen 1000 (1 MHz).
RMP_INNER_STEP_HZ = 5
RMP_OUTER_STEP_HZ = 1000
RMP_INNER_STEP_COURSE = 1
RMP_OUTER_STEP_COURSE = 10
RMP_FREQ_MIN_HZ = 108000
RMP_VOR_FREQ_MAX_HZ = 117975
RMP_VHF_FREQ_MIN_HZ = 118000
RMP_FREQ_MAX_HZ = 136975
RMP_STDBY_SIM_MATCH_TOLERANCE_HZ = 25


@dataclass(frozen=True)
class RmpChannel:
    key: str
    label: str
    switch_lvar: str
    indicator_lvar: str
    pulse: bool = False


@dataclass(frozen=True)
class RmpProfile:
    key: str
    title_key: str
    prefix: str

    @property
    def active_lvar(self) -> str:
        return f"L:N_{self.prefix}_ACTIVE"

    @property
    def standby_lvar(self) -> str:
        return f"L:N_{self.prefix}_STDBY"

    @property
    def power_lvar(self) -> str:
        return f"L:S_{self.prefix}_POWER"

    @property
    def xfer_lvar(self) -> str:
        return f"L:S_{self.prefix}_XFER"

    @property
    def inner_enc_lvar(self) -> str:
        return f"L:E_{self.prefix}_INNER"

    @property
    def outer_enc_lvar(self) -> str:
        return f"L:E_{self.prefix}_OUTER"

    @property
    def sel_indicator_lvar(self) -> str:
        return f"L:I_{self.prefix}_SEL"

    @property
    def channels(self) -> tuple[RmpChannel, ...]:
        p = self.prefix
        return (
            RmpChannel("VHF1", "VHF1", f"L:S_{p}_VHF1", f"L:I_{p}_VHF1"),
            RmpChannel("VHF2", "VHF2", f"L:S_{p}_VHF2", f"L:I_{p}_VHF2"),
            RmpChannel("VHF3", "VHF3", f"L:S_{p}_VHF3", f"L:I_{p}_VHF3"),
            RmpChannel("HF1", "HF1", f"L:S_{p}_HF1", f"L:I_{p}_HF1"),
            RmpChannel("HF2", "HF2", f"L:S_{p}_HF2", f"L:I_{p}_HF2"),
            RmpChannel("AM", "AM", f"L:S_{p}_AM", f"L:I_{p}_AM"),
            RmpChannel("NAV", "NAV", f"L:S_{p}_NAV", f"L:I_{p}_NAV"),
            RmpChannel("VOR", "VOR", f"L:S_{p}_VOR", f"L:I_{p}_VOR"),
            RmpChannel("ILS", "ILS", f"L:S_{p}_ILS", f"L:I_{p}_ILS", pulse=True),
            RmpChannel("MLS", "MLS", f"L:S_{p}_MLS", f"L:I_{p}_MLS"),
            RmpChannel("ADF", "ADF", f"L:S_{p}_ADF", f"L:I_{p}_ADF"),
        )


RMP_PROFILES: dict[str, RmpProfile] = {
    "captain": RmpProfile("captain", "rmp.slot.captain", "PED_RMP1"),
    "fo": RmpProfile("fo", "rmp.slot.fo", "PED_RMP2"),
}

DEFAULT_RMP_SLOT = "captain"


def get_rmp_profile(slot: str) -> RmpProfile:
    return RMP_PROFILES.get(slot, RMP_PROFILES[DEFAULT_RMP_SLOT])


def all_rmp_sync_lvar_names() -> set[str]:
    """Anzeige-LVARs — live mit MSFS synchronisieren (Frequenzen, LEDs)."""
    names: set[str] = set()
    for profile in RMP_PROFILES.values():
        names.update(
            (
                profile.active_lvar,
                profile.standby_lvar,
                profile.power_lvar,
                profile.sel_indicator_lvar,
            )
        )
        for channel in profile.channels:
            names.add(channel.indicator_lvar)
            if channel.key in ("ADF", "ILS", "MLS"):
                names.add(channel.switch_lvar)
    return names


def rmp_encoder_lvar_names() -> frozenset[str]:
    """Fenix E_PED_RMP* — Encoder-Zähler (für WASM-Subscribe + lokales Tracking)."""
    names: set[str] = set()
    for profile in RMP_PROFILES.values():
        names.add(profile.inner_enc_lvar)
        names.add(profile.outer_enc_lvar)
    return frozenset(names)


# Legacy aliases (Captain / RMP1)
_CAPTAIN = RMP_PROFILES["captain"]
RMP_LVAR_ACTIVE = _CAPTAIN.active_lvar
RMP_LVAR_STDBY = _CAPTAIN.standby_lvar
RMP_LVAR_POWER = _CAPTAIN.power_lvar
RMP_LVAR_XFER = _CAPTAIN.xfer_lvar
RMP_LVAR_INNER_ENC = _CAPTAIN.inner_enc_lvar
RMP_LVAR_OUTER_ENC = _CAPTAIN.outer_enc_lvar
RMP_IND_SEL = _CAPTAIN.sel_indicator_lvar
RMP_CHANNELS = _CAPTAIN.channels


def _pad_rmp_display(text: str) -> str:
    return text[:RMP_DISPLAY_WIDTH].ljust(RMP_DISPLAY_WIDTH)


def _format_rmp_frequency(value: int) -> str:
    whole = value // 1000
    fraction = value % 1000
    return _pad_rmp_display(f"{whole:03d}.{fraction:03d}")


def _format_rmp_course(value: int) -> str:
    """NAV-Kurs auf STBY — immer C-xxx (nie leeres C-/C-00, das wirkt wie Display aus)."""
    course = int(value) % 360
    if course < 0:
        course += 360
    return _pad_rmp_display(f"C-{course:03d}")


def format_active_frequency(raw: float | None) -> str:
    if raw is None:
        return _pad_rmp_display("---")
    value = rmp_normalize_freq_hz(raw)
    if value is None:
        value = int(round(float(raw)))
    if value == RMP_FREQ_SENTINEL:
        return _pad_rmp_display("dAtA")
    return _format_rmp_frequency(value)


def format_standby_frequency(raw: float | None, *, course_mode: bool = False) -> str:
    if raw is None:
        return _pad_rmp_display("---")
    value = rmp_normalize_freq_hz(raw)
    if value is None:
        value = int(round(float(raw)))
    if course_mode and rmp_is_course_value(value):
        return _format_rmp_course(value)
    return _format_rmp_frequency(value)


def format_rmp_display_from_mapping(
    raw: float,
    *,
    sentinel: int = RMP_FREQ_SENTINEL,
    sentinel_text: str = "dAtA",
    course_mode: bool = False,
) -> str:
    """Hardware-Format für Fenix Bridge / Serial-RMP (7 Zeichen, kein TCAS-4-Digit).

    course_mode muss der Caller setzen (nur bei echtem NAV). Kleine Werte 1..359
    ohne course_mode werden nicht mehr als C- formatiert — sonst VHF-Flackern.
    """
    value = rmp_normalize_freq_hz(raw)
    if value is None:
        value = int(round(float(raw)))
    if value == sentinel:
        return _pad_rmp_display(sentinel_text.strip() or "dAtA")
    if course_mode:
        return _format_rmp_course(value)
    return _format_rmp_frequency(value)


def rmp_is_course_value(value: int) -> bool:
    return 1 <= int(value) <= 359


def rmp_normalize_freq_hz(raw: float | int | None) -> int | None:
    """Fenix N_PED_* — kHz (126775), Hz (126775000) oder MHz (126.775) → kHz-Ganzzahl."""
    if raw is None:
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    if not (-1e12 < value < 1e12):
        return None
    rounded = int(round(value))
    magnitude = abs(value)
    abs_rounded = abs(rounded)

    # Fenix kHz: 108000 … 136975
    if 1000 <= abs_rounded <= 999999:
        return abs_rounded

    # Roh-Hz: 108000000 … 136975000
    if abs_rounded >= 1_000_000:
        return int(round(magnitude / 1000.0))

    # Course 1..359 (Ganzzahl)
    if 1 <= abs_rounded <= 359 and abs(value - rounded) < 1e-6:
        return abs_rounded

    # MHz mit Nachkommastellen: 126.775
    if 0 < magnitude < 1000 and abs(value - round(value)) > 1e-6:
        if 2.850 <= magnitude <= 136.975:
            return int(round(magnitude * 1000.0))

    # Ganze MHz: 118 → 118000 (Fenix nutzt selten 118.0 für Course)
    if 100.0 <= magnitude <= 136.975 and abs(value - round(value)) < 1e-6:
        return int(round(magnitude * 1000.0))

    return abs_rounded


def rmp_active_channel_kind(
    lvars,
    profile: RmpProfile | None,
    *,
    max_age: float = 0.5,
) -> str:
    """Aktiver RMP-Kanal — NAV/VOR vor VHF (108–117,975 MHz sonst an VHF kleben)."""
    if lvars is None or profile is None:
        return "unknown"
    for key in ("VOR", "NAV", "ILS", "MLS", "ADF", "AM"):
        ch = next((c for c in profile.channels if c.key == key), None)
        if ch is None:
            continue
        raw = lvars.get_fast(ch.indicator_lvar, max_age=max_age)
        if rmp_indicator_lit(raw):
            return "nav"
    for key in ("VHF1", "VHF2", "VHF3"):
        ch = next((c for c in profile.channels if c.key == key), None)
        if ch is None:
            continue
        raw = lvars.get_fast(ch.indicator_lvar, max_age=max_age)
        if rmp_indicator_lit(raw):
            return "vhf"
    for key in ("HF1", "HF2"):
        ch = next((c for c in profile.channels if c.key == key), None)
        if ch is None:
            continue
        raw = lvars.get_fast(ch.indicator_lvar, max_age=max_age)
        if rmp_indicator_lit(raw):
            return "hf"
    return "unknown"


def _rmp_is_com_band_hz(hz: int | None) -> bool:
    """True für VHF-COM (≥118.000), nicht Course 1..359."""
    if hz is None or rmp_is_course_value(hz):
        return False
    return int(hz) >= RMP_VHF_FREQ_MIN_HZ


def _rmp_is_nav_band_hz(hz: int | None) -> bool:
    if hz is None or rmp_is_course_value(hz):
        return False
    return RMP_FREQ_MIN_HZ <= int(hz) <= RMP_VOR_FREQ_MAX_HZ


def rmp_frequency_limits(
    lvars,
    profile: RmpProfile | None,
    *,
    max_age: float = 0.5,
) -> tuple[int, int]:
    """Fenix-Bandgrenzen wie Original-RMP: VHF nicht unter 118.000.

    Wichtig: ACT im COM-Band schlägt eine stale NAV-LED — sonst clamp’t die
    Optimistic-Anzeige STBY auf 117.975 und der Outer läuft bis 108.
    """
    kind = rmp_active_channel_kind(lvars, profile, max_age=max_age)
    act_hz: int | None = None
    stby_hz: int | None = None
    if lvars is not None and profile is not None:
        act_hz = rmp_normalize_freq_hz(
            lvars.get_fast(profile.active_lvar, max_age=max_age)
        )
        stby_hz = rmp_normalize_freq_hz(
            lvars.get_fast(profile.standby_lvar, max_age=max_age)
        )

    # Hard rule: Active (oder klarer STBY) im COM-Band → Floor 118.
    if kind != "hf" and (
        _rmp_is_com_band_hz(act_hz) or _rmp_is_com_band_hz(stby_hz)
    ):
        return RMP_VHF_FREQ_MIN_HZ, RMP_FREQ_MAX_HZ

    if kind == "unknown":
        if _rmp_is_nav_band_hz(act_hz) or _rmp_is_nav_band_hz(stby_hz):
            return RMP_FREQ_MIN_HZ, RMP_VOR_FREQ_MAX_HZ
        # Pedestal-RMP Default = COM (nie still unter 118 freigeben).
        return RMP_VHF_FREQ_MIN_HZ, RMP_FREQ_MAX_HZ

    if kind == "vhf":
        return RMP_VHF_FREQ_MIN_HZ, RMP_FREQ_MAX_HZ
    if kind == "nav":
        return RMP_FREQ_MIN_HZ, RMP_VOR_FREQ_MAX_HZ
    # HF: Fenix clamp’t selbst.
    return RMP_FREQ_MIN_HZ, RMP_FREQ_MAX_HZ


def rmp_step_display_value(
    current: int,
    *,
    inner: bool,
    delta_steps: int,
    min_hz: int | None = None,
    max_hz: int | None = None,
) -> int:
    """Lokaler Fenix-RMP-Schritt für optimistische Hardware-Anzeige."""
    if delta_steps == 0:
        return current
    if rmp_is_course_value(current):
        step = RMP_INNER_STEP_COURSE if inner else RMP_OUTER_STEP_COURSE
        next_val = int(current) + int(delta_steps) * step
        while next_val < 1:
            next_val += 360
        while next_val > 359:
            next_val -= 360
        return next_val
    step = RMP_INNER_STEP_HZ if inner else RMP_OUTER_STEP_HZ
    next_val = int(current) + int(delta_steps) * step
    lo = RMP_FREQ_MIN_HZ if min_hz is None else int(min_hz)
    hi = RMP_FREQ_MAX_HZ if max_hz is None else int(max_hz)
    if next_val < lo:
        return lo
    if next_val > hi:
        return hi
    return next_val


def rmp_switch_lit(raw: float | int | None) -> bool:
    """Fenix S_PED_RMP* — Schalter/Modus (ADF/ILS/MLS), nicht I_* Indikator."""
    if raw is None:
        return False
    try:
        return int(round(float(raw))) != 0
    except (TypeError, ValueError):
        return False


def rmp_indicator_lit(raw: float | int | None) -> bool:
    """Fenix I_PED_RMP* — nur exakt 1 = LED an (nicht jeder Wert > 0)."""
    if raw is None:
        return False
    try:
        return int(round(float(raw))) == 1
    except (TypeError, ValueError):
        return False
