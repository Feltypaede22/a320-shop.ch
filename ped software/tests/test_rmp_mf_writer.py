from unittest.mock import MagicMock, patch

from app.services import rmp_mf_writer as rmw


def test_fenix_rmp_xfer_uses_calc() -> None:
    svc = MagicMock()
    svc.is_connected = True
    svc.send_mf_command.return_value = True
    with patch.object(rmw, "pump_fenix_settle"):
        with patch.object(rmw.WasmInterfaceService, "instance", return_value=svc):
            ok = rmw.fenix_rmp_xfer("S_PED_RMP1_XFER", sim_backend=None)
    assert ok is True
    svc.send_mf_command.assert_called()
    assert "++" in svc.send_mf_command.call_args[0][0]


def test_fenix_rmp_s_ped_xfer_uses_calc() -> None:
    svc = MagicMock()
    svc.is_connected = True
    svc.send_mf_command.return_value = True
    with patch.object(rmw, "_write_lvar_direct", return_value=False):
        with patch.object(rmw, "pump_fenix_settle"):
            with patch.object(rmw.WasmInterfaceService, "instance", return_value=svc):
                ok = rmw.fenix_rmp_increment(
                    "S_PED_RMP1_XFER", sim_backend=None
                )
    assert ok is True
    svc.send_mf_command.assert_called_with(
        "MF.SimVars.Set.1 (L:S_PED_RMP1_XFER) ++ (>L:S_PED_RMP1_XFER)",
        settle_s=rmw.RMP_PULSE_SETTLE_S,
        lane="rmp",
    )


def test_fenix_rmp_bvar_names() -> None:
    pair = rmw._fenix_rmp_bvar_inc_dec("L:E_PED_RMP1_OUTER", 1)
    assert pair is not None
    bvar, rpn = pair
    assert bvar == "B:FNX320_Input_Knob_PushPull_E_PED_RMP1_OUTER_Knob_Inc"
    assert "Knob_Inc" in rpn


def test_fenix_rmp_encoder_tick_uses_e_ped_and_verifies_stdby() -> None:
    rmw._ped_rmp_enc_track.clear()
    rmw._rmp_enc_method_cache.clear()
    with patch.object(rmw, "_read_e_ped_counter", return_value=3):
        with patch.object(rmw, "_read_hz_lvar", side_effect=[118835, 117835]):
            with patch.object(rmw, "_send_one_mf", return_value=True):
                with patch.object(rmw, "pump_fenix_settle"):
                    ok = rmw.fenix_rmp_encoder_tick("E_PED_RMP1_OUTER", -1)
    assert ok == 1


def test_fenix_rmp_encoder_tick_batches_e_ped_steps() -> None:
    rmw._ped_rmp_enc_track.clear()
    rmw._rmp_enc_method_cache.clear()
    with patch.object(rmw, "_read_e_ped_counter", return_value=0):
        with patch.object(
            rmw,
            "_read_hz_lvar",
            side_effect=[
                118835,
                119835,
                119835,
                120835,
                120835,
                121835,
            ],
        ):
            with patch.object(rmw, "_send_one_mf", return_value=True) as send:
                with patch.object(rmw, "pump_fenix_settle"):
                    ok = rmw.fenix_rmp_encoder_tick("E_PED_RMP1_OUTER", 3, max_steps=3)
    assert ok == 3
    assert send.call_count == 3


def test_fenix_rmp_encoder_tick_rejects_overshoot() -> None:
    rmw._ped_rmp_enc_track.clear()
    rmw._rmp_enc_method_cache.clear()
    with patch.object(rmw, "_read_e_ped_counter", return_value=0):
        with patch.object(rmw, "_read_hz_lvar", side_effect=[118850, 122850, 118850, 122850]):
            with patch.object(rmw, "_send_one_mf", return_value=True) as send:
                with patch.object(rmw, "pump_fenix_settle"):
                    ok = rmw.fenix_rmp_encoder_tick("E_PED_RMP1_OUTER", 1)
    assert ok == 0
    assert send.call_count == 2


def test_fenix_rmp_encoder_tick_outer_mhz_snap() -> None:
    rmw._ped_rmp_enc_track.clear()
    rmw._rmp_enc_method_cache.clear()
    with patch.object(rmw, "_read_e_ped_counter", return_value=0):
        with patch.object(rmw, "_read_hz_lvar", side_effect=[122850, 123000]):
            with patch.object(rmw, "_send_one_mf", return_value=True):
                with patch.object(rmw, "pump_fenix_settle"):
                    ok = rmw.fenix_rmp_encoder_tick("E_PED_RMP1_OUTER", 1)
    assert ok == 1


def test_fenix_rmp_encoder_tick_falls_back_to_bvar() -> None:
    rmw._ped_rmp_enc_track.clear()
    rmw._rmp_enc_method_cache.clear()
    with patch.object(rmw, "_read_e_ped_counter", return_value=0):
        with patch.object(rmw, "_read_hz_lvar", side_effect=[118835, 118835, 118835, 119835]):
            with patch.object(rmw, "_send_one_mf", return_value=True) as send:
                with patch.object(rmw, "pump_fenix_settle"):
                    ok = rmw.fenix_rmp_encoder_tick("E_PED_RMP1_OUTER", 1)
    assert ok == 1
    assert send.call_count == 2


def test_fenix_rmp_encoder_tick_fails_without_stdby_change() -> None:
    rmw._ped_rmp_enc_track.clear()
    rmw._rmp_enc_method_cache.clear()
    with patch.object(rmw, "_read_e_ped_counter", return_value=0):
        with patch.object(rmw, "_read_hz_lvar", return_value=118835):
            with patch.object(rmw, "_send_one_mf", return_value=True):
                with patch.object(rmw, "pump_fenix_settle"):
                    ok = rmw.fenix_rmp_encoder_tick("E_PED_RMP1_OUTER", 1)
    assert ok == 0


def test_fenix_rmp_encoder_tick_fails_when_mf_offline() -> None:
    rmw._ped_rmp_enc_track.clear()
    rmw._rmp_enc_method_cache.clear()
    with patch.object(rmw, "_read_e_ped_counter", return_value=0):
        with patch.object(rmw, "_read_hz_lvar", return_value=118835):
            with patch.object(rmw, "_send_one_mf", return_value=False):
                ok = rmw.fenix_rmp_encoder_tick("E_PED_RMP1_OUTER", 1)
    assert ok == 0
