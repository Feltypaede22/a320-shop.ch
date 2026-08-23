from app.services.maq_rmp_protocol import (
    RMP_ENCODER_HARDWARE,
    build_rmp_bl_command,
    build_rmp_disp_bl_command,
    build_rmp_panel_bl_command,
    parse_rmp_encoder_deltas,
)


def test_rt1_rt2_encoder_mapping_matches_firmware():
    assert RMP_ENCODER_HARDWARE[1] == "Freq_SEL"
    assert RMP_ENCODER_HARDWARE[2] == "Freq_SEL-B"


def test_parse_rmp_encoder_deltas():
    line = "IN1:00000000;IN2:00000000;RT1:2;RT2:-1;"
    deltas = parse_rmp_encoder_deltas(line)
    assert deltas["Freq_SEL"] == 1
    assert deltas["Freq_SEL-B"] == -1


def test_rmp_data_text_only_when_vhf3_lit():
    from app.services.fenix_bridge import FREQ_SENTINEL, _rmp_format_display_hz
    from app.services.rmp_lvars import RMP_PROFILES

    class _Lvars:
        def get_fast(self, key, max_age=0.0):
            if key.endswith("_VHF3"):
                return 0.0
            return None

    mapping = type("M", (), {"compare_if": "dAtA  ", "compare_else": ""})()
    profile = RMP_PROFILES["captain"]
    text = _rmp_format_display_hz(
        0, mapping, FREQ_SENTINEL, lvars=_Lvars(), profile=profile
    )
    assert "dAtA" not in text.replace(" ", "")
    assert "118" in text

    class _LvarsData(_Lvars):
        def get_fast(self, key, max_age=0.0):
            if key.endswith("_VHF3"):
                return 1.0
            return None

    text_data = _rmp_format_display_hz(
        0, mapping, FREQ_SENTINEL, lvars=_LvarsData(), profile=profile
    )
    assert "dAtA" in text_data.replace(" ", "")


def test_rmp_step_below_118mhz_not_blocked_by_sentinel():
    from app.services.rmp_lvars import (
        RMP_FREQ_MIN_HZ,
        RMP_FREQ_SENTINEL,
        RMP_INNER_STEP_HZ,
        rmp_step_display_value,
    )

    assert rmp_step_display_value(RMP_FREQ_SENTINEL, inner=True, delta_steps=-1) == (
        RMP_FREQ_SENTINEL - RMP_INNER_STEP_HZ
    )
    assert rmp_step_display_value(108025, inner=True, delta_steps=-1) == (
        108025 - RMP_INNER_STEP_HZ
    )


def test_rmp_normalize_mhz_scale():
    from app.services.rmp_lvars import rmp_normalize_freq_hz

    assert rmp_normalize_freq_hz(118000) == 118000
    assert rmp_normalize_freq_hz(118.025) == 118025
    assert rmp_normalize_freq_hz(126.775) == 126775
    assert rmp_normalize_freq_hz(126775000) == 126775
    assert rmp_normalize_freq_hz(118) == 118


def test_rmp_frequency_limits_vhf_floors_at_118():
    from app.services.rmp_lvars import (
        RMP_FREQ_MAX_HZ,
        RMP_FREQ_MIN_HZ,
        RMP_PROFILES,
        RMP_VHF_FREQ_MIN_HZ,
        RMP_VOR_FREQ_MAX_HZ,
        rmp_frequency_limits,
        rmp_step_display_value,
    )

    class _Lvars:
        def __init__(self, lit: dict[str, int]) -> None:
            self._lit = lit

        def get_fast(self, name: str, max_age: float = 0.5):
            return self._lit.get(name)

    profile = RMP_PROFILES["captain"]
    vhf = _Lvars({profile.channels[0].indicator_lvar: 1})  # VHF1
    lo, hi = rmp_frequency_limits(vhf, profile)
    assert lo == RMP_VHF_FREQ_MIN_HZ
    assert hi == RMP_FREQ_MAX_HZ

    nav = _Lvars({next(c.indicator_lvar for c in profile.channels if c.key == "VOR"): 1})
    lo_n, hi_n = rmp_frequency_limits(nav, profile)
    assert lo_n == RMP_FREQ_MIN_HZ
    assert hi_n == RMP_VOR_FREQ_MAX_HZ

    # Default ohne LVars: COM-Floor 118 (nicht 108).
    lo_u, hi_u = rmp_frequency_limits(None, None)
    assert lo_u == RMP_VHF_FREQ_MIN_HZ
    assert hi_u == RMP_FREQ_MAX_HZ

    # Stale NAV-LED + ACT noch COM → trotzdem Floor 118 (Log: 117.975-Bug).
    stale_nav = _Lvars(
        {
            next(c.indicator_lvar for c in profile.channels if c.key == "NAV"): 1,
            profile.active_lvar: 118835,
            profile.standby_lvar: 118840,
        }
    )
    lo_s, hi_s = rmp_frequency_limits(stale_nav, profile)
    assert lo_s == RMP_VHF_FREQ_MIN_HZ
    assert hi_s == RMP_FREQ_MAX_HZ
    assert (
        rmp_step_display_value(
            118840, inner=False, delta_steps=-1, min_hz=lo_s, max_hz=hi_s
        )
        == 118000
    )
    assert (
        rmp_step_display_value(
            118000, inner=False, delta_steps=-1, min_hz=lo_s, max_hz=hi_s
        )
        == 118000
    )


def test_rmp_standby_match_tolerance_not_25khz():
    from app.services.fenix_bridge import _rmp_standby_local_matches_sim

    assert _rmp_standby_local_matches_sim(117975, 118000)
    assert not _rmp_standby_local_matches_sim(117949, 118000)


def test_standby_118mhz_shows_frequency_not_data():
    from app.services.fenix_bridge import FREQ_SENTINEL, _rmp_format_display_hz
    from app.services.rmp_lvars import RMP_PROFILES

    mapping = type("M", (), {"compare_if": "dAtA  ", "compare_else": ""})()
    text = _rmp_format_display_hz(
        1,
        mapping,
        FREQ_SENTINEL,
        lvars=None,
        profile=RMP_PROFILES["captain"],
    )
    assert "118.000" in text
    assert "dAtA" not in text.replace(" ", "")


def test_parse_rmp_encoder_deltas_normalizes_to_one():
    line = "IN1:00000000;IN2:00000000;RT1:10;RT2:-7;"
    deltas = parse_rmp_encoder_deltas(line)
    assert deltas["Freq_SEL"] == 1
    assert deltas["Freq_SEL-B"] == -1


def test_panel_bl_and_disp_bl_are_separate_commands():
    panel = build_rmp_panel_bl_command(bl_pwm=128)
    disp = build_rmp_disp_bl_command(disp_bl=10)
    assert panel == "BL:128;\n"
    assert "{" not in panel
    assert disp == "DISP_BL:10;\n"
    combined = build_rmp_bl_command(bl_pwm=128)
    assert "BL:128;" in combined
    assert "DISP_BL:" in combined
    assert "{" not in combined


def test_rmp_led3_command_two_digit_format():
    from app.services.maq_rmp_protocol import build_rmp_led3_command

    assert build_rmp_led3_command(ils=False, mls=False) == "LED3:00;\n"
    assert build_rmp_led3_command(ils=True, mls=False) == "LED3:01;\n"
    assert build_rmp_led3_command(ils=False, mls=True) == "LED3:10;\n"
    assert build_rmp_led3_command(ils=True, mls=True) == "LED3:11;\n"


def test_rmp_dark_commands_keep_displays_optional():
    from app.services.maq_rmp_protocol import build_rmp_dark_commands, build_rmp_power_off_commands

    dark = build_rmp_dark_commands(clear_displays=False)
    assert "LED1:00000000" in dark
    assert "LED3:" in dark
    assert "BL:0" in dark
    assert "STATE:" not in dark
    assert "DSP1" not in dark
    full = build_rmp_dark_commands(clear_displays=True)
    assert "DSP1:" in full
    power = build_rmp_power_off_commands()[0]
    assert "STATE:00" in power
