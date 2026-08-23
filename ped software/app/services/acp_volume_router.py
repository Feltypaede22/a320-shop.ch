"""ACP-Encoder → konfigurierbare Lautstärke-Ziele."""

from __future__ import annotations

import time

from app.services.acp_diagnostics import acp_diag_store
from app.services.settings_manager import SettingsManager
from app.services.volume_targets import (
    DEFAULT_ENCODER_TARGETS,
    FENIX_VOLUME_STEP,
    WINDOWS_VOLUME_STEP,
    VolumeTarget,
    mux_hardware_to_encoder_id,
    normalize_encoder_id,
    resolve_target,
)
from app.services.windows_app_volume import (
    get_app_volume_status,
    set_matching_apps_volume,
    step_matching_apps,
)

_WINDOWS_ANALOG_MIN_INTERVAL_SEC = 0.03
_WINDOWS_ANALOG_MIN_DELTA = 0.015
_WINDOWS_ENCODER_MIN_INTERVAL_SEC = 0.004
_SWR_ANALOG_MIN_INTERVAL_SEC = 0.03
_SWR_ANALOG_MIN_DELTA = 0.02
_SWR_ENCODER_MIN_INTERVAL_SEC = 0.006
_last_windows_analog: dict[str, tuple[float, float]] = {}
_last_windows_encoder: dict[str, float] = {}
_last_swr_analog: dict[str, tuple[float, float]] = {}
_last_swr_encoder: dict[str, float] = {}
_last_live_atc_int_level: dict[str, float] = {}
_last_live_atc_int_at: dict[str, float] = {}
_last_live_atc_int_bucket: dict[str, int] = {}
_last_live_atc_edge_sync_at: dict[str, float] = {}


def _source_from_module(module_name: str) -> str:
    return "ACP-FO" if (module_name or "").strip().upper() == "ACP-FO" else "ACP"


def _profile_params(settings: SettingsManager, source: str) -> tuple[float, float, float, float, float, float]:
    profile = settings.acp_response_profile(source)
    if profile == "fast":
        return 0.015, 0.006, 0.003, 0.015, 0.008, 0.004
    return (
        _WINDOWS_ANALOG_MIN_INTERVAL_SEC,
        _WINDOWS_ANALOG_MIN_DELTA,
        _WINDOWS_ENCODER_MIN_INTERVAL_SEC,
        _SWR_ANALOG_MIN_INTERVAL_SEC,
        _SWR_ANALOG_MIN_DELTA,
        _SWR_ENCODER_MIN_INTERVAL_SEC,
    )


def resolve_encoder_target_id(
    settings: SettingsManager,
    encoder_id: str,
    *,
    module_name: str = "",
) -> str:
    mapped = settings.acp_encoder_volume_target(encoder_id, module_name)
    enc = str(encoder_id or "").strip().upper()
    if enc != "ENC6" and str(mapped or "").strip().lower() in {"live_atc", "chatter"}:
        mapped = ""
    if mapped and mapped != "none":
        return mapped
    # Keep ACP volume controls operational even when legacy settings stored "none".
    # ENC7 remains fixed to SWR via SettingsManager.
    fallback = DEFAULT_ENCODER_TARGETS.get(encoder_id, "none")
    if fallback:
        return fallback
    return DEFAULT_ENCODER_TARGETS.get(encoder_id, "none")


def resolve_encoder_target(
    settings: SettingsManager,
    hardware_name: str,
    *,
    module_name: str = "",
) -> VolumeTarget | None:
    encoder_id = normalize_encoder_id(hardware_name)
    if encoder_id is None:
        encoder_id = mux_hardware_to_encoder_id(hardware_name)
    if encoder_id is None:
        return None
    target_id = resolve_encoder_target_id(settings, encoder_id, module_name=module_name)
    return resolve_target(target_id)


def _format_step_label(label: str, volume: float | None) -> str:
    if volume is None:
        return label
    return f"{label} {int(round(volume * 100))}%"


def _should_apply_windows_analog(key_id: str, level: float, *, min_interval: float, min_delta: float) -> bool:
    now = time.monotonic()
    previous = _last_windows_analog.get(key_id)
    if previous is not None:
        last_at, last_level = previous
        if (now - last_at) < min_interval:
            return False
        if abs(level - last_level) < min_delta:
            return False
    _last_windows_analog[key_id] = (now, level)
    return True


def _should_apply_windows_encoder(key_id: str, *, min_interval: float) -> bool:
    now = time.monotonic()
    last = _last_windows_encoder.get(key_id, 0.0)
    if (now - last) < min_interval:
        return False
    _last_windows_encoder[key_id] = now
    return True


def _should_apply_swr_analog(key_id: str, level: float, *, min_interval: float, min_delta: float) -> bool:
    now = time.monotonic()
    previous = _last_swr_analog.get(key_id)
    if previous is not None:
        last_at, last_level = previous
        if (now - last_at) < min_interval:
            return False
        if abs(level - last_level) < min_delta:
            return False
    _last_swr_analog[key_id] = (now, level)
    return True


def _should_apply_swr_encoder(key_id: str, *, min_interval: float) -> bool:
    now = time.monotonic()
    last = _last_swr_encoder.get(key_id, 0.0)
    if (now - last) < min_interval:
        return False
    _last_swr_encoder[key_id] = now
    return True


def apply_volume_step(
    settings: SettingsManager,
    hardware_name: str,
    direction: int,
    *,
    lvars,
    hevents,
    sim_backend,
    module_name: str = "",
    board_id: str = "",
) -> tuple[bool, str] | None:
    """None = Mapping aus acp.json verwenden. Sonst (ok, Anzeige-Label)."""
    source = _source_from_module(module_name)
    win_ai, win_ad, win_ei, swr_ai, swr_ad, swr_ei = _profile_params(settings, source)
    target = resolve_encoder_target(settings, hardware_name, module_name=module_name)
    if target is None or target.kind == "none":
        return None

    delta_sign = 1 if direction > 0 else -1
    encoder_id = normalize_encoder_id(hardware_name)
    if encoder_id is None:
        encoder_id = mux_hardware_to_encoder_id(hardware_name)

    # User request: only INT (ENC6) on Live ATC should use joystick style up/down.
    if target.target_id == "live_atc" and encoder_id == "ENC6":
        from app.services.live_atc_joystick import send_live_atc_int_step

        ok = send_live_atc_int_step(source, volume_up=delta_sign > 0)
        acp_diag_store().record_event(
            source=source,
            board_id=board_id,
            encoder_id=encoder_id,
            direction=delta_sign,
            target=target.target_id,
            result="routed" if ok else "blocked:joystick_unavailable",
        )
        # Keep simulator INT path active (fallback mapping), only add joystick event.
        return None

    if target.kind == "fenix_lvar":
        from app.services.volume_targets import fenix_volume_lvar_for_module

        short = fenix_volume_lvar_for_module(target.lvar, module_name)
        lvar_key = short if short.startswith("L:") else f"L:{short}"
        current = lvars.get_fast(lvar_key, max_age=0.0) if lvars is not None else None
        if current is None:
            from app.services.sim_backend.wasm_push import lvar_cache_get

            cached = lvar_cache_get(lvar_key, max_age=0.15)
            current = cached
        base = float(current) if current is not None else 0.0
        new_value = max(0.0, min(1.0, base + delta_sign * FENIX_VOLUME_STEP))
        from app.services.wasm_interface_service import WasmInterfaceService

        iface = WasmInterfaceService.instance()
        if iface.is_connected:
            ok = bool(
                iface.set_lvar(lvar_key, new_value, coalesce=True, lane="acp")
            )
        elif lvars is not None:
            ok = lvars.set(lvar_key, new_value)
        else:
            ok = False
        if not ok and sim_backend is not None:
            from app.services.volume_targets import build_fenix_volume_encoder_action

            action = build_fenix_volume_encoder_action(short, brighter=delta_sign > 0)
            ok = _send_calc_action(sim_backend, action)
        return ok, _format_step_label(target.label, new_value if ok else base)

    if target.kind == "windows_app":
        enc_key = (
            f"{(board_id or '').strip().upper()}:{(module_name or '').strip().upper()}:{encoder_id or hardware_name}"
        )
        if not _should_apply_windows_encoder(enc_key, min_interval=win_ei):
            acp_diag_store().record_event(
                source=source,
                board_id=board_id,
                encoder_id=str(encoder_id or hardware_name),
                direction=delta_sign,
                target=target.target_id,
                result="blocked:min_interval",
            )
            if settings.acp_encoder_hard_lock(str(encoder_id or ""), source):
                return True, ""
            return None
        if not settings.acp_windows_audio_priority(source):
            return None
        ok, new_volume = step_matching_apps(
            target.app_patterns,
            delta_sign * WINDOWS_VOLUME_STEP,
            process_patterns=target.process_patterns,
        )
        if not ok:
            # Fallback: manche Windows-Sessions liefern keinen stabilen Prozessnamen.
            ok, new_volume = step_matching_apps(
                target.app_patterns,
                delta_sign * WINDOWS_VOLUME_STEP,
                process_patterns=(),
            )
        if not ok:
            status = get_app_volume_status(
                target.app_patterns,
                process_patterns=target.process_patterns,
            )
            if not status.running:
                status = get_app_volume_status(target.app_patterns, process_patterns=())
            if status.running and not status.audio_sessions:
                # App-Prozess läuft, aber (noch) keine Audio-Session:
                # nicht hart blockieren, sondern auf Sim-LVar-Fallback gehen.
                if settings.acp_encoder_hard_lock(str(encoder_id or ""), source):
                    return False, target.label
                return None
            if not status.running:
                # Kein passender Windows-Audioprozess aktiv:
                # auf Standard-acp.json/Fenix-LVar-Pfad zurueckfallen.
                if settings.acp_encoder_hard_lock(str(encoder_id or ""), source):
                    return False, target.label
                return None
            acp_diag_store().record_event(
                source=source,
                board_id=board_id,
                encoder_id=str(encoder_id or hardware_name),
                direction=delta_sign,
                target=target.target_id,
                result="blocked:windows_not_running",
            )
            return False, target.label
        volume = new_volume
        acp_diag_store().record_event(
            source=source,
            board_id=board_id,
            encoder_id=str(encoder_id or hardware_name),
            direction=delta_sign,
            target=target.target_id,
            result="routed",
        )
        return ok, _format_step_label(target.label, volume)

    if target.kind == "swr":
        encoder_id = normalize_encoder_id(hardware_name)
        if encoder_id is None:
            encoder_id = mux_hardware_to_encoder_id(hardware_name)
        enc_key = (
            f"{(board_id or '').strip().upper()}:{(module_name or '').strip().upper()}:{encoder_id or hardware_name}"
        )
        if not _should_apply_swr_encoder(enc_key, min_interval=swr_ei):
            acp_diag_store().record_event(
                source=source,
                board_id=board_id,
                encoder_id=str(encoder_id or hardware_name),
                direction=delta_sign,
                target=target.target_id,
                result="blocked:min_interval",
            )
            if settings.acp_encoder_hard_lock(str(encoder_id or ""), source):
                return True, ""
            return None
        from app.services.swr_volume_router import adjust_swr_volume, has_swr_service

        if not has_swr_service():
            acp_diag_store().record_event(
                source=source,
                board_id=board_id,
                encoder_id=str(encoder_id or hardware_name),
                direction=delta_sign,
                target=target.target_id,
                result="blocked:swr_unavailable",
            )
            # Crew Ansagen laeuft separat: CAB-LVar trotzdem schreiben, damit
            # die Ansagen-Lautstaerke über L:A_ASP_CAB_VOLUME folgt.
            if str(encoder_id or "").upper() == "ENC7":
                # Ohne SWR-Service: CAB-LVar immer setzen (ratio egal).
                key = _cab_lvar_for_module(module_name)
                current = lvars.get_fast(key, max_age=0.0) if lvars is not None else None
                base = float(current) if current is not None else 0.55
                new_value = max(
                    0.0,
                    min(1.0, base + (1 if delta_sign > 0 else -1) * FENIX_VOLUME_STEP),
                )
                if lvars is not None:
                    lvars.set(key, new_value)
                elif sim_backend is not None:
                    bare = key[2:] if key.upper().startswith("L:") else key
                    _send_calc_action(sim_backend, f"{new_value:g} (>L:{bare})")
                return True, target.label
            return None

        ok, _new_volume = adjust_swr_volume(delta_sign * WINDOWS_VOLUME_STEP)
        if not ok:
            return False, target.label
        if str(encoder_id or "").upper() == "ENC7":
            _dual_write_cab_step(
                settings,
                source=source,
                direction=delta_sign,
                lvars=lvars,
                sim_backend=sim_backend,
                module_name=module_name,
            )
        acp_diag_store().record_event(
            source=source,
            board_id=board_id,
            encoder_id=str(encoder_id or hardware_name),
            direction=delta_sign,
            target=target.target_id,
            written_lvar=_cab_lvar_for_module(module_name),
            result="sim_write",
        )
        if settings.acp_encoder_hard_lock(str(encoder_id or ""), source):
            return True, target.label
        # SWR follows CAB encoder, but simulator CAB volume must still be driven
        # by the original mapping action in acp_*.json.
        return None

    return None


def _write_fenix_cab_volume(
    *,
    level: float,
    lvars,
    sim_backend,
    module_name: str,
) -> bool:
    """CAB-Poti (ENC7/MUX7) → Fenix LVar — unabhängig von SWR-Hard-Lock."""
    key = _cab_lvar_for_module(module_name)
    cab_val = max(0.0, min(1.0, float(level)))
    if lvars is not None:
        return bool(lvars.set(key, cab_val))
    if sim_backend is not None:
        bare = key[2:] if key.upper().startswith("L:") else key
        return _send_calc_action(sim_backend, f"{cab_val:g} (>L:{bare})")
    return False


def apply_volume_analog(
    settings: SettingsManager,
    hardware_name: str,
    scaled: float,
    *,
    lvars,
    hevents,
    sim_backend,
    module_name: str = "",
    board_id: str = "",
) -> tuple[bool, str] | None:
    """Poti/MUX absolut (0..1). None = acp.json-Mapping verwenden."""
    source = _source_from_module(module_name)
    win_ai, win_ad, _win_ei, swr_ai, swr_ad, _swr_ei = _profile_params(settings, source)
    encoder_id = mux_hardware_to_encoder_id(hardware_name)
    if encoder_id is None:
        return None

    target_id = resolve_encoder_target_id(settings, encoder_id, module_name=module_name)
    target = resolve_target(target_id)
    if target is None:
        return None
    if target.kind == "none":
        return None
    if target.kind == "fenix_lvar":
        # Fenix-Poti weiter über schnellen acp.json/calc-Pfad — nicht doppelt blockieren.
        return None

    level = max(0.0, min(1.0, float(scaled)))
    level = _apply_calibration(settings, source, encoder_id, level)
    key_id = (
        f"{(board_id or '').strip().upper()}:{(module_name or '').strip().upper()}:{encoder_id}"
    )

    if target.target_id == "live_atc" and encoder_id == "ENC6":
        sent = _send_live_atc_int_from_analog(
            source=source,
            key_id=key_id,
            level=level,
            board_id=board_id,
            encoder_id=encoder_id,
            target_id=target.target_id,
        )
        _ = sent
        # Keep simulator INT path active (fallback mapping), only add joystick event.
        return None

    if target.kind == "windows_app":
        if not _should_apply_windows_analog(key_id, level, min_interval=win_ai, min_delta=win_ad):
            acp_diag_store().record_event(
                source=source,
                board_id=board_id,
                encoder_id=encoder_id,
                raw_value=int(round(level * 1023)),
                target=target.target_id,
                result="blocked:min_interval",
            )
            if settings.acp_encoder_hard_lock(encoder_id, source):
                return True, ""
            return None
        if not settings.acp_windows_audio_priority(source):
            return None
        ok, new_volume = set_matching_apps_volume(
            target.app_patterns,
            level,
            process_patterns=target.process_patterns,
        )
        if not ok:
            ok, new_volume = set_matching_apps_volume(
                target.app_patterns,
                level,
                process_patterns=(),
            )
        if not ok:
            status = get_app_volume_status(
                target.app_patterns,
                process_patterns=target.process_patterns,
            )
            if not status.running:
                status = get_app_volume_status(target.app_patterns, process_patterns=())
            if status.running and not status.audio_sessions:
                if settings.acp_encoder_hard_lock(encoder_id, source):
                    return False, target.label
                return None
            if not status.running:
                # Kein passender Windows-Audioprozess aktiv:
                # auf Standard-acp.json/Fenix-LVar-Pfad zurueckfallen.
                if settings.acp_encoder_hard_lock(encoder_id, source):
                    return False, target.label
                return None
            return False, target.label
        volume = new_volume if new_volume is not None else level
        acp_diag_store().record_event(
            source=source,
            board_id=board_id,
            encoder_id=encoder_id,
            raw_value=int(round(level * 1023)),
            target=target.target_id,
            result="routed",
        )
        # Hard-Lock: nur Windows. Sonst Fenix-LVar aus acp.json weiter schreiben
        # (sonst wirkt z.B. HF2-Poti „tot“ im Sim wenn ENC5→GSX gemappt ist).
        if settings.acp_encoder_hard_lock(encoder_id, source):
            return True, _format_step_label(target.label, volume)
        return None

    if target.kind == "swr":
        if not _should_apply_swr_analog(key_id, level, min_interval=swr_ai, min_delta=swr_ad):
            acp_diag_store().record_event(
                source=source,
                board_id=board_id,
                encoder_id=encoder_id,
                raw_value=int(round(level * 1023)),
                target=target.target_id,
                result="blocked:min_interval",
            )
            if settings.acp_encoder_hard_lock(encoder_id, source):
                _write_fenix_cab_volume(
                    level=level,
                    lvars=lvars,
                    sim_backend=sim_backend,
                    module_name=module_name,
                )
                return True, ""
            return None
        from app.services.swr_volume_router import has_swr_service, set_swr_volume

        if not has_swr_service():
            acp_diag_store().record_event(
                source=source,
                board_id=board_id,
                encoder_id=encoder_id,
                raw_value=int(round(level * 1023)),
                target=target.target_id,
                result="blocked:swr_unavailable",
            )
            if encoder_id == "ENC7":
                _write_fenix_cab_volume(
                    level=level,
                    lvars=lvars,
                    sim_backend=sim_backend,
                    module_name=module_name,
                )
                return True, target.label
            return None

        if encoder_id == "ENC7":
            _write_fenix_cab_volume(
                level=level,
                lvars=lvars,
                sim_backend=sim_backend,
                module_name=module_name,
            )
        ok, _new_volume = set_swr_volume(level)
        if not ok:
            return False, target.label
        acp_diag_store().record_event(
            source=source,
            board_id=board_id,
            encoder_id=encoder_id,
            raw_value=int(round(level * 1023)),
            target=target.target_id,
            written_lvar=_cab_lvar_for_module(module_name),
            result="sim_write",
        )
        if settings.acp_encoder_hard_lock(encoder_id, source):
            return True, target.label
        # Keep SWR and allow fallback mapping to write CAB LVar in MSFS.
        return None

    return None


def _cab_lvar_for_module(module_name: str) -> str:
    return "L:A_ASP2_CAB_VOLUME" if (module_name or "").strip().upper() == "ACP-FO" else "L:A_ASP_CAB_VOLUME"


def _dual_write_cab_step(
    settings: SettingsManager,
    *,
    source: str,
    direction: int,
    lvars,
    sim_backend,
    module_name: str,
) -> None:
    ratio = settings.acp_dual_write_ratio(source)
    if ratio <= 0.0:
        return
    key = _cab_lvar_for_module(module_name)
    current = lvars.get_fast(key, max_age=0.0) if lvars is not None else None
    base = float(current) if current is not None else 0.0
    step = FENIX_VOLUME_STEP * ratio
    new_value = max(0.0, min(1.0, base + (1 if direction > 0 else -1) * step))
    if lvars is not None:
        lvars.set(key, new_value)
    elif sim_backend is not None:
        _send_calc_action(sim_backend, f"{new_value:g} (>L:{key[2:]})")


def _dual_write_cab_analog(
    settings: SettingsManager,
    *,
    source: str,
    level: float,
    lvars,
    module_name: str,
) -> None:
    ratio = settings.acp_dual_write_ratio(source)
    if ratio <= 0.0:
        return
    key = _cab_lvar_for_module(module_name)
    current = lvars.get_fast(key, max_age=0.0) if lvars is not None else None
    base = float(current) if current is not None else level
    blended = max(0.0, min(1.0, base + (level - base) * ratio))
    if lvars is not None:
        lvars.set(key, blended)


def _apply_calibration(settings: SettingsManager, source: str, encoder_id: str, level: float) -> float:
    min_v, max_v, center = settings.acp_encoder_calibration(encoder_id, source)
    if max_v <= min_v:
        return level
    clipped = max(min_v, min(max_v, level))
    if center <= min_v or center >= max_v:
        return (clipped - min_v) / (max_v - min_v)
    if clipped <= center:
        return 0.5 * (clipped - min_v) / (center - min_v)
    return 0.5 + 0.5 * (clipped - center) / (max_v - center)


def _send_calc_action(sim_backend, action: str) -> bool:
    if sim_backend is None or not action:
        return False
    send_calc = getattr(sim_backend, "send_calc_code", None)
    if send_calc is None:
        send_calc = getattr(sim_backend, "send_calc_action", None)
    if callable(send_calc):
        try:
            return bool(send_calc(action))
        except Exception:
            return False
    return False


def _send_live_atc_int_from_analog(
    *,
    source: str,
    key_id: str,
    level: float,
    board_id: str,
    encoder_id: str,
    target_id: str,
) -> bool:
    from app.services.live_atc_joystick import send_live_atc_int_step

    # Live Chatter usually has finer steps than Fenix INT.
    step_count = max(0, min(120, int(round(level * 120.0))))
    prev_bucket = _last_live_atc_int_bucket.get(key_id)
    _last_live_atc_int_bucket[key_id] = step_count if prev_bucket is None else prev_bucket
    _last_live_atc_int_level[key_id] = level
    if prev_bucket is None:
        return True
    diff = step_count - prev_bucket
    if diff == 0:
        return True
    now = time.monotonic()
    last_at = _last_live_atc_int_at.get(key_id, 0.0)
    if (now - last_at) < 0.012:
        return True
    # Drift-correct in larger chunks to reach end positions reliably.
    steps = max(1, min(10, abs(diff)))
    direction_up = diff > 0
    ok = True
    for _ in range(steps):
        if not send_live_atc_int_step(source, volume_up=direction_up):
            ok = False
            break
    if ok:
        _last_live_atc_int_at[key_id] = now
        moved = steps if direction_up else -steps
        current_bucket = max(0, min(120, prev_bucket + moved))
        _last_live_atc_int_bucket[key_id] = current_bucket
    else:
        current_bucket = prev_bucket

    # Hard edge sync: if INT is near absolute ends, push extra pulses to force min/max.
    edge_now = time.monotonic()
    last_edge = _last_live_atc_edge_sync_at.get(key_id, 0.0)
    if edge_now - last_edge >= 0.10:
        if level <= 0.02 and current_bucket > 0:
            extra = min(32, current_bucket)
            edge_ok = True
            for _ in range(extra):
                if not send_live_atc_int_step(source, volume_up=False):
                    edge_ok = False
                    break
            if edge_ok:
                _last_live_atc_int_bucket[key_id] = max(0, current_bucket - extra)
                _last_live_atc_edge_sync_at[key_id] = edge_now
        elif level >= 0.98 and current_bucket < 120:
            extra = min(32, 120 - current_bucket)
            edge_ok = True
            for _ in range(extra):
                if not send_live_atc_int_step(source, volume_up=True):
                    edge_ok = False
                    break
            if edge_ok:
                _last_live_atc_int_bucket[key_id] = min(120, current_bucket + extra)
                _last_live_atc_edge_sync_at[key_id] = edge_now

    acp_diag_store().record_event(
        source=source,
        board_id=board_id,
        encoder_id=encoder_id,
        raw_value=int(round(level * 1023)),
        direction=1 if direction_up else -1,
        target=target_id,
        result="routed" if ok else "blocked:joystick_unavailable",
    )
    return ok
