"""Windows-Anwendungs-Lautstärke (IVAO, VATSIM, MSFS, …) — optional pycaw."""

from __future__ import annotations

import logging
import subprocess
import time
from dataclasses import dataclass

_log = logging.getLogger(__name__)

_PYCAW_READY: bool | None = None
_PYCAW_ERROR: str = ""
_PROCESS_CACHE: tuple[float, frozenset[str]] = (0.0, frozenset())
_PROCESS_CACHE_SEC = 5.0
_SESSION_CACHE: tuple[float, list] = (0.0, [])
_SESSION_CACHE_SEC = 5.0
_STATUS_CACHE: dict[tuple[tuple[str, ...], tuple[str, ...]], tuple[float, AppVolumeStatus]] = {}
_STATUS_CACHE_SEC = 3.0


def reset_pycaw_cache() -> None:
    global _PYCAW_READY, _PYCAW_ERROR
    _PYCAW_READY = None
    _PYCAW_ERROR = ""


def pycaw_error() -> str:
    return _PYCAW_ERROR


def pycaw_available(*, force_refresh: bool = False) -> bool:
    global _PYCAW_READY, _PYCAW_ERROR
    if force_refresh:
        reset_pycaw_cache()
    if _PYCAW_READY is True:
        return True
    try:
        from pycaw.pycaw import AudioUtilities, ISimpleAudioVolume  # noqa: F401

        _PYCAW_READY = True
        _PYCAW_ERROR = ""
    except Exception as exc:
        # False nicht dauerhaft cachen — nach pip install ohne Neustart sonst „immernoch“.
        _PYCAW_READY = None
        _PYCAW_ERROR = str(exc)
        _log.debug("pycaw nicht verfügbar: %s", exc)
        return False
    return _PYCAW_READY


def _norm_patterns(patterns: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(pattern.lower() for pattern in patterns if pattern)


def _compact_token(text: str) -> str:
    return "".join(ch for ch in str(text or "").lower() if ch.isalnum())


def _matches_any_pattern(text: str, patterns: tuple[str, ...]) -> bool:
    hay = str(text or "").lower()
    compact_hay = _compact_token(hay)
    for raw in patterns:
        pat = str(raw or "").lower().strip()
        if not pat:
            continue
        if pat in hay:
            return True
        compact_pat = _compact_token(pat)
        if compact_pat and compact_pat in compact_hay:
            return True
    return False


def _running_process_names() -> frozenset[str]:
    global _PROCESS_CACHE
    now = time.monotonic()
    if now - _PROCESS_CACHE[0] < _PROCESS_CACHE_SEC:
        return _PROCESS_CACHE[1]

    names: set[str] = set()
    try:
        completed = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            timeout=1,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        for line in completed.stdout.splitlines():
            if not line.startswith('"'):
                continue
            parts = line.split('"')
            if len(parts) >= 2:
                names.add(parts[1].lower())
    except Exception as exc:
        _log.debug("tasklist fehlgeschlagen: %s", exc)

    _PROCESS_CACHE = (now, frozenset(names))
    return _PROCESS_CACHE[1]


def invalidate_process_cache(*, clear_sessions: bool = True) -> None:
    global _PROCESS_CACHE, _SESSION_CACHE, _STATUS_CACHE
    _PROCESS_CACHE = (0.0, frozenset())
    if clear_sessions:
        _SESSION_CACHE = (0.0, [])
    _STATUS_CACHE.clear()


def _all_audio_sessions():
    global _SESSION_CACHE
    if not pycaw_available():
        return []
    now = time.monotonic()
    if now - _SESSION_CACHE[0] < _SESSION_CACHE_SEC:
        return _SESSION_CACHE[1]

    from pycaw.pycaw import AudioUtilities

    try:
        sessions = list(AudioUtilities.GetAllSessions())
    except Exception as exc:
        _log.debug("GetAllSessions fehlgeschlagen: %s", exc)
        sessions = []
    _SESSION_CACHE = (now, sessions)
    return sessions


@dataclass(frozen=True)
class AppVolumeStatus:
    running: bool
    process_names: tuple[str, ...]
    audio_sessions: tuple[str, ...]
    volume: float | None


def list_running_processes(
    app_patterns: tuple[str, ...],
    *,
    process_patterns: tuple[str, ...] = (),
) -> list[str]:
    patterns = _norm_patterns(process_patterns or app_patterns)
    if not patterns:
        return []
    matches = sorted(
        name
        for name in _running_process_names()
        if _matches_any_pattern(name, patterns)
    )
    return matches


def list_matching_sessions(
    app_patterns: tuple[str, ...],
    *,
    process_patterns: tuple[str, ...] = (),
) -> list[str]:
    patterns = _norm_patterns(app_patterns)
    proc_patterns = _norm_patterns(process_patterns or app_patterns)
    names: list[str] = []
    for session in _all_audio_sessions():
        if not _session_matches_patterns(session, patterns, proc_patterns):
            continue
        process = session.Process
        if process is not None:
            names.append(process.name() or "")
            continue
        try:
            display = session.DisplayName or session.Identifier or ""
        except Exception:
            display = ""
        if display:
            names.append(str(display))
    return sorted(set(name for name in names if name))


def get_app_volume_status(
    app_patterns: tuple[str, ...],
    *,
    process_patterns: tuple[str, ...] = (),
) -> AppVolumeStatus:
    cache_key = (app_patterns, process_patterns or app_patterns)
    now = time.monotonic()
    cached = _STATUS_CACHE.get(cache_key)
    if cached is not None and now - cached[0] < _STATUS_CACHE_SEC:
        return cached[1]

    processes = list_running_processes(app_patterns, process_patterns=process_patterns)
    sessions = list_matching_sessions(
        app_patterns,
        process_patterns=process_patterns,
    )
    volume = _read_matching_volume(
        app_patterns,
        process_patterns=process_patterns,
    )
    running = bool(processes or sessions)
    status = AppVolumeStatus(
        running=running,
        process_names=tuple(processes),
        audio_sessions=tuple(sessions),
        volume=volume,
    )
    _STATUS_CACHE[cache_key] = (now, status)
    return status


def _read_matching_volume(
    app_patterns: tuple[str, ...],
    *,
    process_patterns: tuple[str, ...] = (),
) -> float | None:
    if not pycaw_available():
        return None
    from pycaw.pycaw import ISimpleAudioVolume

    patterns = _norm_patterns(app_patterns)
    proc_patterns = _norm_patterns(process_patterns or app_patterns)
    values: list[float] = []
    for session in _iter_matching_sessions(patterns, process_patterns=proc_patterns):
        try:
            volume = session._ctl.QueryInterface(ISimpleAudioVolume)
            values.append(float(volume.GetMasterVolume()))
        except Exception:
            continue
    if not values:
        return None
    return max(0.0, min(1.0, sum(values) / len(values)))


def _iter_matching_sessions(
    patterns: tuple[str, ...],
    *,
    process_patterns: tuple[str, ...] = (),
):
    app_patterns = _norm_patterns(patterns)
    proc_patterns = _norm_patterns(process_patterns or patterns)
    for session in _all_audio_sessions():
        if _session_matches_patterns(session, app_patterns, proc_patterns):
            yield session


def _session_matches_patterns(
    session,
    app_patterns: tuple[str, ...],
    proc_patterns: tuple[str, ...],
) -> bool:
    process = session.Process
    if process is not None:
        proc_name = (process.name() or "").lower()
        if proc_patterns and _matches_any_pattern(proc_name, proc_patterns):
            return True
        if app_patterns and _matches_any_pattern(proc_name, app_patterns):
            return True
    for attr in ("Identifier", "InstanceIdentifier", "DisplayName"):
        try:
            value = getattr(session, attr, "") or ""
        except Exception:
            value = ""
        text = str(value).lower()
        if not text or text.startswith("@%"):
            continue
        if proc_patterns and _matches_any_pattern(text, proc_patterns):
            return True
        if app_patterns and _matches_any_pattern(text, app_patterns):
            return True
    return False


def step_matching_apps(
    app_patterns: tuple[str, ...],
    delta: float,
    *,
    process_patterns: tuple[str, ...] = (),
) -> tuple[bool, float | None]:
    """Wie CAB-Encoder: aktuellen Wert lesen, ±delta, auf 0..1 begrenzen."""
    if not app_patterns or abs(delta) < 1e-6:
        return False, None

    patterns = _norm_patterns(app_patterns)
    proc_patterns = _norm_patterns(process_patterns or app_patterns)
    matching = list(
        _iter_matching_sessions(patterns, process_patterns=proc_patterns)
    )
    if not matching:
        if not list_running_processes(
            app_patterns, process_patterns=process_patterns
        ):
            return False, None

    if not pycaw_available():
        _log.debug("pycaw nicht installiert — Windows-Lautstärke übersprungen")
        return False, None

    from pycaw.pycaw import ISimpleAudioVolume

    changed = False
    last_value: float | None = None
    for session in matching:
        try:
            volume = session._ctl.QueryInterface(ISimpleAudioVolume)
            current = float(volume.GetMasterVolume())
            new_value = max(0.0, min(1.0, current + float(delta)))
            volume.SetMasterVolume(new_value, None)
            changed = True
            last_value = new_value
        except Exception as exc:
            process = session.Process
            proc_name = process.name() if process is not None else "?"
            _log.debug("Windows-Lautstärke fehlgeschlagen (%s): %s", proc_name, exc)

    if changed:
        invalidate_process_cache(clear_sessions=False)
        return True, last_value
    return False, _read_matching_volume(app_patterns, process_patterns=process_patterns)


def set_matching_apps_volume(
    app_patterns: tuple[str, ...],
    level: float,
    *,
    process_patterns: tuple[str, ...] = (),
) -> tuple[bool, float | None]:
    """Poti absolut: skalierten Wert 0..1 auf passende Audio-Sessions setzen."""
    if not app_patterns:
        return False, None

    target_level = max(0.0, min(1.0, float(level)))
    patterns = _norm_patterns(app_patterns)
    proc_patterns = _norm_patterns(process_patterns or app_patterns)
    processes = list_running_processes(app_patterns, process_patterns=process_patterns)
    if not processes and not list_matching_sessions(
        app_patterns,
        process_patterns=process_patterns,
    ):
        return False, None

    if not pycaw_available():
        _log.debug("pycaw nicht installiert — Windows-Lautstärke übersprungen")
        return False, None

    from pycaw.pycaw import ISimpleAudioVolume

    changed = False
    last_value: float | None = None
    for session in _iter_matching_sessions(patterns, process_patterns=proc_patterns):
        try:
            volume = session._ctl.QueryInterface(ISimpleAudioVolume)
            volume.SetMasterVolume(target_level, None)
            changed = True
            last_value = target_level
        except Exception as exc:
            process = session.Process
            proc_name = process.name() if process is not None else "?"
            _log.debug("Windows-Lautstärke setzen fehlgeschlagen (%s): %s", proc_name, exc)

    if changed:
        invalidate_process_cache(clear_sessions=False)
        return True, last_value
    return False, None
