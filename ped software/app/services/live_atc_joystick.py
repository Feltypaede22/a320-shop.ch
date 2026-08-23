"""Optional vJoy output for Live ATC Chatter volume (INT only)."""

from __future__ import annotations

import logging
import threading

_log = logging.getLogger(__name__)

_device = None
_device_lock = threading.Lock()
_warned_unavailable = False

# Separate buttons per ACP side, so left/right never interfere.
_BUTTON_MAP = {
    # INT is global for Live ATC: same two bindings for left/right ACP.
    "up": 1,
    "down": 2,
}
_PULSE_HOLD_MS = 32.0


def _normalized_source(source: str) -> str:
    return "ACP-FO" if (source or "").strip().upper() == "ACP-FO" else "ACP"


def _get_device():
    global _device, _warned_unavailable
    with _device_lock:
        if _device is not None:
            return _device
        try:
            import pyvjoy  # type: ignore

            _device = pyvjoy.VJoyDevice(1)
            _warned_unavailable = False
            return _device
        except Exception as exc:
            if not _warned_unavailable:
                _warned_unavailable = True
                _log.warning(
                    "Live ATC Joystick nicht verfügbar (pyvjoy/vJoy fehlt?): %s",
                    exc,
                )
            return None


def _release_later(button: int, hold_ms: float) -> None:
    dev = _get_device()
    if dev is None:
        return

    def _release() -> None:
        try:
            dev.set_button(int(button), 0)
        except Exception:
            pass

    timer = threading.Timer(max(0.01, float(hold_ms) / 1000.0), _release)
    timer.daemon = True
    timer.start()


def send_live_atc_int_step(source: str, *, volume_up: bool) -> bool:
    """Tap a vJoy button for Live ATC volume up/down (INT only)."""
    dev = _get_device()
    if dev is None:
        return False
    _ = _normalized_source(source)
    key = "up" if volume_up else "down"
    button = _BUTTON_MAP.get(key)
    if not button:
        return False
    try:
        # Ensure a clean edge and avoid overlapping pulses.
        for btn in _BUTTON_MAP.values():
            dev.set_button(int(btn), 0)
        dev.set_button(int(button), 1)
        _release_later(int(button), hold_ms=_PULSE_HOLD_MS)
        return True
    except Exception as exc:
        _log.debug("Live ATC Joystick send failed: %s", exc)
        return False

