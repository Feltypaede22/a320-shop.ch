from __future__ import annotations

import json
import logging
import pathlib
import queue
import re
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    # Nur fuer Typannotationen (from __future__ import annotations oben macht
    # diese Annotationen zu Strings, die nie zur Laufzeit ausgewertet werden --
    # ohne diesen Block waren die Namen fuer Type-Checker/IDE aber "undefined").
    from app.services.hevent_client import HeventClient
    from app.services.lvar_client import LvarClient
    from app.services.simvar_client import SimVarClient

from PySide6.QtCore import QObject, QThread, Signal, Slot, Qt
from PySide6.QtWidgets import QApplication

from app.models.mapping import InputMapping, OutputMapping, ProjectConfig
from app.models.pcb import PcbBoard
from app.services.app_runtime import debug_event
from app.utils.qthread_utils import safe_release_qthread, wait_for_qthread_worker
from app.services.backend_hevent_client import BackendHeventClient
from app.services.backend_lvar_client import BackendLvarClient
from app.services.backend_simvar_client import BackendSimVarClient
from app.services.serial_devices import (
    acquire_port_ownership,
    clear_live_port_module,
    clear_stale_fenix_port_locks,
    com_port_attach_blocked,
    com_port_quarantine_remaining_s,
    ComPortAccessInfo,
    ComPortBusyError,
    current_port_owner,
    describe_com_port_access,
    guarded_flush,
    guarded_in_waiting,
    guarded_reset_input_buffer,
    guarded_write_flush,
    guarded_write_nowait,
    HardOpenTimeout,
    invalidate_com_port_access_cache,
    live_port_module,
    read_atc_firmware_mode_from_port,
    install_write_hard_timeout_guard,
    is_eeprom_hardware_serial,
    normalize_hardware_serial,
    normalize_panel_name,
    open_configured_serial_with_hard_timeout,
    panel_matches_board_module,
    quarantine_stuck_port,
    parse_hardware_serial_line,
    pro_micro_port_mode,
    release_port_ownership,
    safe_close_serial,
    set_live_port_identity,
)
from app.services.feltypaede_ecam_protocol import (
    is_feltypaede_ident_line,
    is_feltypaede_protocol_line,
    is_feltypaede_push_line,
    is_feltypaede_status_line,
    mask_to_led_command,
    parse_feltypaede_firmware_label,
    parse_ident_panel,
    parse_input_mask,
    parse_pot_values,
    pwm_device_to_led_key,
)
from app.services.maq_atc_protocol import (
    MAQ_ATC_DIRECT_BITS,
    MAQ_ATC_SHIFTER_BITS,
    build_maq_atc_command,
    is_maq_atc_ident_line,
    parse_maq_atc_firmware_label,
)
from app.services.maq_cpt_door_protocol import (
    CPT_DOOR_SWITCH_BITS,
    build_cpt_door_command,
    is_cpt_door_ident_line,
    is_cpt_door_status_line,
    cpt_door_bl_all_panels_mask,
    cpt_door_bl_bit_left,
    cpt_door_bl_bit_right,
    cpt_door_bl_flood_side_pcts,
    cpt_door_logical_analog_name,
    CPT_DOOR_BL_BIT_DOOR,
    CPT_DOOR_SWAP_BL_SR_LR,
    CPT_DOOR_SWAP_FLOOD_LR,
    parse_cpt_door_analog,
    parse_cpt_door_firmware_label,
    parse_cpt_door_input_mask,
)
from app.services.maq_rmp_protocol import (
    RMP_BIT_TO_HARDWARE,
    build_rmp_bl_command,
    build_rmp_panel_bl_command,
    build_rmp_disp_bl_command,
    build_rmp_dsp_command,
    build_rmp_led3_command,
    build_rmp_dark_commands,
    build_rmp_sr_json,
    build_rmp_state_command,
    is_rmp_maq_ident_line,
    is_rmp_maq_status_line,
    is_rmp_ident_line,
    coalesce_rmp_encoder_deltas,
    parse_rmp_encoder_deltas,
    parse_rmp_firmware_label,
    parse_rmp_input_mask,
    parse_rmp_pilot_seat,
    parse_rmp_seat_label,
    rmp_on_switch_is_on,
    RMP_ON_SWITCH_BIT,
)
from app.services.rmp_lvars import all_rmp_sync_lvar_names, get_rmp_profile, rmp_encoder_lvar_names
from app.services.settings_manager import SettingsManager
from app.services.distributed.master_hub import DistributedMasterHub
from app.services.sim_backend.shared import (
    acquire_shared_sim_backend,
    release_shared_sim_backend,
)

_log = logging.getLogger(__name__)

_BRIDGE_LOG_LEVELS = {
    "error": logging.ERROR,
    "warn": logging.WARNING,
    "warning": logging.WARNING,
    "ok": logging.INFO,
    "info": logging.INFO,
}


@Slot(str, str)
def _mirror_bridge_log(message: str, level: str = "info") -> None:
    # @Slot() ist HIER kein Stil-Detail: ohne explizite Signatur baut PySide6
    # beim ERSTEN Connect/Emit über eine QueuedConnection einen dynamischen
    # "Proxy" für dieses freie Python-Callable, dessen Signatur-Aufloesung durch
    # shibokensupport/signature/loader.py laeuft — genau der Code, der beim
    # gleichzeitigen Ausloesen von zwei Threads (z.B. Bridge-Worker + WASM-
    # Thread feuern beide log_message waehrend eines Reconnect-Bursts) mit
    # "Windows fatal exception: access violation" abstuerzen kann (siehe
    # crash_last.log). Mit @Slot(str, str) entsteht kein Proxy mehr, die
    # Signatur ist zur Import-Zeit fix — das Rennen faellt komplett weg.
    _log.log(_BRIDGE_LOG_LEVELS.get(level, logging.INFO), "[Bridge] %s", message)


RMP_MODULE_NAMES = frozenset({"RMP", "RMP-FO"})
ACP_MODULE_NAMES = frozenset({"ACP", "ACP-FO"})


def _is_rmp_module(name: str) -> bool:
    from app.services.serial_devices import canonical_module_name

    return canonical_module_name(name) in RMP_MODULE_NAMES


def _is_acp_module(name: str) -> bool:
    from app.services.serial_devices import canonical_module_name

    return canonical_module_name(name) in ACP_MODULE_NAMES


def _is_pedestal_busy_sensitive(name: str) -> bool:
    """RMP/ACP/WXR/TCAS: gleiche Busy-/Quarantäne-Behandlung (kein Reconnect-Sturm)."""
    return (
        _is_rmp_module(name)
        or _is_acp_module(name)
        or name in {"PED-WXR", "ATC-TCAS"}
    )


def _acp_runtime_prefix(module_name: str) -> str:
    from app.services.serial_devices import canonical_module_name

    return "ACP2" if canonical_module_name(module_name) == "ACP-FO" else "ACP1"


def _acp_mux_channel_from_resolved(resolved_name: str) -> int | None:
    upper = resolved_name.upper()
    if "MUX:" not in upper:
        return None
    try:
        tail = resolved_name.split("MUX:", 1)[1]
        return int(tail.split(":", 1)[0])
    except (ValueError, IndexError):
        return None


# EEPROM-SN → Sitz (pcbs.json — IDENT oft falsch auf beiden Boards).
_ACP_SN_FORCED_SEAT: dict[str, str] = {
    "ACP-C063046E": "CPT",
    "ACP-57CBBDB4": "FO",
}


def _normalize_acp_hardware_sn(serial: str) -> str:
    text = (serial or "").strip().upper()
    if not text:
        return ""
    if not text.startswith("ACP-") and text.startswith("ACP"):
        return text
    return text


def _parse_acp_ident_seat(line: str) -> str:
    """CPT/FO aus IDENT-Text — 'ACP 1 CPT' vs 'ACP 2 FO'."""
    upper = (line or "").upper()
    if "ACP 1" in upper or ("CPT" in upper and "ACP 2" not in upper and "FO" not in upper):
        return "CPT"
    if "ACP 2" in upper or " FO" in upper or upper.endswith("FO"):
        return "FO"
    if "CPT" in upper:
        return "CPT"
    if "FO" in upper or "FIRST OFFICER" in upper:
        return "FO"
    return ""


def _acp_normalize_runtime_device(module_name: str, device_name: str) -> str:
    text = (device_name or "").strip()
    if not text:
        return text
    want = _acp_runtime_prefix(module_name)
    other = "ACP1" if want == "ACP2" else "ACP2"
    if text.startswith(other + "-"):
        return want + text[len(other):]
    if text.startswith(other + ":"):
        return want + text[len(other):]
    upper = text.upper()
    # Bare firmware tokens (MUX5 / MUX:5 / IN:3) → ACP1-/ACP2- Mapping-Namen.
    if upper.startswith("MUX2:"):
        return f"{want}-MUX2:{text.split(':', 1)[1]}"
    if upper.startswith("MUX:"):
        return f"{want}-MUX:{text.split(':', 1)[1]}"
    if upper.startswith("MUX") and upper[3:].isdigit():
        return f"{want}-MUX:{upper[3:]}"
    if upper.startswith("IN:") or upper.startswith("OUT:"):
        return f"{want}-{text}"
    if text.startswith("ACP1-") or text.startswith("ACP2-"):
        return text
    return text

try:
    import serial
except ImportError:
    serial = None

try:
    import pyautogui
except ImportError:
    pyautogui = None

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes
else:
    ctypes = None
    wintypes = None

SPLASH_CLEAR_SECONDS = 0.0

ACP_GSX_HOTKEYS_DEFAULT: dict[str, tuple[str, tuple[str, ...], bool]] = {
    "PED-ACP1-VHF1": ("GSX-1", ("1",), False),
    "PED-ACP1-VHF2": ("GSX-2", ("2",), False),
    "PED-ACP1-VHF3": ("GSX-3", ("3",), False),
    "PED-ACP1-HF1": ("GSX-4", ("4",), False),
    "PED-ACP1-CAB": ("GSX-5", ("5",), False),
    "PED-ACP1-VOICE": ("GSX-6", ("6",), False),
    "PED-ACP1-HF2": ("GSX-7", ("7",), False),
    "PED-ACP1-PA": ("GSX-8", ("8",), False),
    "PED-ACP1-RESET": ("GSX-Zurueck", ("esc",), False),
}
ACP_GSX_CONFIG_PATH = pathlib.Path(__file__).resolve().parents[2] / "config" / "acp_gsx.json"


def _normalize_gsx_hotkey_key(key: str) -> str:
    """GSX nutzt Ziffernreihe 1–9 (ueber QWERTY), nicht Numpad."""
    cleaned = (key or "").strip().lower()
    if not cleaned:
        return ""
    if cleaned.startswith("numpad") and len(cleaned) == 7 and cleaned[6].isdigit():
        return cleaned[6]
    if cleaned.startswith("num") and len(cleaned) == 4 and cleaned[3].isdigit():
        return cleaned[3]
    return cleaned


def _load_acp_gsx_hotkeys() -> dict[str, tuple[str, tuple[str, ...], bool]]:
    """Lädt ACP→GSX-Hotkeys.

    - Keine Config-Datei → eingebaute Defaults.
    - Config mit ``"enabled": false`` → komplett aus (Tasten nur Fenix).
    - Config vorhanden → nur Einträge aus der Datei (Defaults werden NICHT
      gemischt — sonst bleiben GSX-Defaults aktiv, auch wenn die JSON „leer“ ist).
    """
    try:
        raw = json.loads(ACP_GSX_CONFIG_PATH.read_text(encoding="utf-8"))
    except OSError:
        raw = None
    except json.JSONDecodeError:
        return dict(ACP_GSX_HOTKEYS_DEFAULT)

    if raw is None:
        result = dict(ACP_GSX_HOTKEYS_DEFAULT)
    elif not isinstance(raw, dict):
        return dict(ACP_GSX_HOTKEYS_DEFAULT)
    elif raw.get("enabled") is False:
        return {}
    else:
        result = {}
        for mapping_name, spec in raw.items():
            if mapping_name.startswith("_") or mapping_name == "enabled":
                continue
            if not isinstance(mapping_name, str) or not isinstance(spec, dict):
                continue
            label = str(spec.get("label") or mapping_name).strip() or mapping_name
            hotkey_raw = spec.get("hotkey")
            if not isinstance(hotkey_raw, list):
                continue
            hotkey = tuple(
                normalized
                for key in hotkey_raw
                if (normalized := _normalize_gsx_hotkey_key(str(key)))
            )
            if not hotkey:
                continue
            require_ground = bool(spec.get("require_ground", False))
            result[mapping_name] = (label, hotkey, require_ground)

    for key, spec in list(result.items()):
        if not key.startswith("PED-ACP1-"):
            continue
        fo_key = "PED-ACP2-" + key[len("PED-ACP1-") :]
        result.setdefault(fo_key, spec)
    return result


def _is_acp_volume_action(action_upper: str) -> bool:
    upper = (action_upper or "").upper()
    return "VOLUME" in upper and ("A_ASP_" in upper or "A_ASP2_" in upper)


def _foreground_window_title() -> str:
    if sys.platform != "win32" or ctypes is None:
        return ""
    user32 = ctypes.windll.user32
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return ""
    length = user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    title = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, title, length + 1)
    return title.value.strip()


def _focus_desktop_window(*tokens: str) -> str:
    if sys.platform != "win32" or ctypes is None or wintypes is None:
        return _foreground_window_title()

    user32 = ctypes.windll.user32
    matches: list[tuple[int, int, str]] = []
    wanted = tuple(token.strip().lower() for token in tokens if token.strip())

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def _enum_proc(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        title = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, title, length + 1)
        value = title.value.strip()
        if not value:
            return True
        lower = value.lower()
        for idx, token in enumerate(wanted):
            if token in lower:
                matches.append((100 - idx, int(hwnd), value))
                break
        return True

    user32.EnumWindows(_enum_proc, 0)
    if not matches:
        return _foreground_window_title()

    matches.sort(key=lambda item: item[0], reverse=True)
    hwnd = matches[0][1]
    title = matches[0][2]
    try:
        user32.ShowWindow(hwnd, 9)
        if _force_foreground_hwnd(hwnd):
            time.sleep(0.06)
            fg_title = _foreground_window_title()
            return fg_title or title
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
    except Exception:
        pass
    time.sleep(0.05)
    return _foreground_window_title() or title


def _force_foreground_hwnd(hwnd: int) -> bool:
    """SetForegroundWindow aus Hintergrund-App — AttachThreadInput + Alt-Trick."""
    if sys.platform != "win32" or ctypes is None or wintypes is None or not hwnd:
        return False
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    if user32.GetForegroundWindow() == hwnd:
        return True
    SW_RESTORE = 9
    ASFW_ANY = -1
    try:
        user32.AllowSetForegroundWindow(ASFW_ANY)
    except Exception:
        pass
    fg = user32.GetForegroundWindow()
    pid = wintypes.DWORD()
    fg_tid = user32.GetWindowThreadProcessId(fg, ctypes.byref(pid)) if fg else 0
    target_tid = user32.GetWindowThreadProcessId(hwnd, ctypes.byref(wintypes.DWORD()))
    cur_tid = kernel32.GetCurrentThreadId()
    attached: list[tuple[int, int]] = []
    try:
        for tid in (fg_tid, target_tid):
            if tid and tid != cur_tid:
                if user32.AttachThreadInput(cur_tid, tid, True):
                    attached.append((cur_tid, tid))
        user32.ShowWindow(hwnd, SW_RESTORE)
        user32.BringWindowToTop(hwnd)
        # Kurz Alt — erlaubt Fokuswechsel unter Windows-Fokus-Stealing-Regeln.
        user32.keybd_event(0x12, 0, 0, 0)
        user32.SetForegroundWindow(hwnd)
        user32.keybd_event(0x12, 0, 0x0002, 0)
    finally:
        for a, b in reversed(attached):
            user32.AttachThreadInput(a, b, False)
    return user32.GetForegroundWindow() == hwnd


def _send_hotkey(keys: tuple[str, ...]) -> None:
    if not keys:
        return
    if sys.platform == "win32" and ctypes is not None:
        _send_windows_hotkey(keys)
        return
    if pyautogui is None:
        raise RuntimeError("pyautogui missing")
    pyautogui.FAILSAFE = False
    pyautogui.PAUSE = 0
    held: list[str] = []
    try:
        for key in keys[:-1]:
            pyautogui.keyDown(key)
            held.append(key)
        pyautogui.press(keys[-1])
    finally:
        for key in reversed(held):
            try:
                pyautogui.keyUp(key)
            except Exception:
                pass


def _send_windows_hotkey(keys: tuple[str, ...]) -> None:
    if ctypes is None:
        raise RuntimeError("ctypes unavailable")

    from ctypes import wintypes as wt

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    input_keyboard = 1
    key_up = 0x0002
    key_scancode = 0x0008
    key_hold_s = 0.075
    scan_map = {
        "esc": 0x01,
        "escape": 0x01,
        "1": 0x02,
        "2": 0x03,
        "3": 0x04,
        "4": 0x05,
        "5": 0x06,
        "6": 0x07,
        "7": 0x08,
        "8": 0x09,
        "9": 0x0A,
        "0": 0x0B,
        "backspace": 0x0E,
        "bksp": 0x0E,
        "q": 0x10,
        "w": 0x11,
        "e": 0x12,
        "r": 0x13,
        "t": 0x14,
        "y": 0x15,
        "u": 0x16,
        "i": 0x17,
        "o": 0x18,
        "p": 0x19,
        "a": 0x1E,
        "s": 0x1F,
        "d": 0x20,
        "f": 0x21,
        "g": 0x22,
        "h": 0x23,
        "j": 0x24,
        "k": 0x25,
        "l": 0x26,
        "z": 0x2C,
        "x": 0x2D,
        "c": 0x2E,
        "v": 0x2F,
        "b": 0x30,
        "n": 0x31,
        "m": 0x32,
        "shift": 0x2A,
        "ctrl": 0x1D,
        "control": 0x1D,
        "alt": 0x38,
        "f10": 0x44,
        "f11": 0x57,
        "f12": 0x58,
        "num0": 0x52,
        "num1": 0x4F,
        "num2": 0x50,
        "num3": 0x51,
        "num4": 0x4B,
        "num5": 0x4C,
        "num6": 0x4D,
        "num7": 0x47,
        "num8": 0x48,
        "num9": 0x49,
        "numpad0": 0x52,
        "numpad1": 0x4F,
        "numpad2": 0x50,
        "numpad3": 0x51,
        "numpad4": 0x4B,
        "numpad5": 0x4C,
        "numpad6": 0x4D,
        "numpad7": 0x47,
        "numpad8": 0x48,
        "numpad9": 0x49,
    }
    vk_map = {
        "backspace": 0x08,
        "bksp": 0x08,
        "esc": 0x1B,
        "escape": 0x1B,
        "ctrl": 0x11,
        "control": 0x11,
        "shift": 0x10,
        "alt": 0x12,
        "f12": 0x7B,
        "f11": 0x7A,
        "f10": 0x79,
        "1": 0x31,
        "2": 0x32,
        "3": 0x33,
        "4": 0x34,
        "5": 0x35,
        "6": 0x36,
        "7": 0x37,
        "8": 0x38,
        "9": 0x39,
        "0": 0x30,
        "num0": 0x60,
        "num1": 0x61,
        "num2": 0x62,
        "num3": 0x63,
        "num4": 0x64,
        "num5": 0x65,
        "num6": 0x66,
        "num7": 0x67,
        "num8": 0x68,
        "num9": 0x69,
        "numpad0": 0x60,
        "numpad1": 0x61,
        "numpad2": 0x62,
        "numpad3": 0x63,
        "numpad4": 0x64,
        "numpad5": 0x65,
        "numpad6": 0x66,
        "numpad7": 0x67,
        "numpad8": 0x68,
        "numpad9": 0x69,
    }

    ulong_ptr = wt.WPARAM

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", wt.LONG),
            ("dy", wt.LONG),
            ("mouseData", wt.DWORD),
            ("dwFlags", wt.DWORD),
            ("time", wt.DWORD),
            ("dwExtraInfo", ulong_ptr),
        ]

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wt.WORD),
            ("wScan", wt.WORD),
            ("dwFlags", wt.DWORD),
            ("time", wt.DWORD),
            ("dwExtraInfo", ulong_ptr),
        ]

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = [
            ("uMsg", wt.DWORD),
            ("wParamL", wt.WORD),
            ("wParamH", wt.WORD),
        ]

    class _INPUTUNION(ctypes.Union):
        _fields_ = [
            ("mi", MOUSEINPUT),
            ("ki", KEYBDINPUT),
            ("hi", HARDWAREINPUT),
        ]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wt.DWORD), ("u", _INPUTUNION)]

    send_input = user32.SendInput
    send_input.argtypes = (ctypes.c_uint, ctypes.POINTER(INPUT), ctypes.c_int)
    send_input.restype = ctypes.c_uint

    def _scan_for(key: str) -> int:
        lookup = scan_map.get(key.lower())
        if lookup is not None:
            return lookup
        if len(key) == 1:
            return int(user32.MapVirtualKeyW(ord(key.upper()), 0))
        raise RuntimeError(f"unsupported hotkey: {key}")

    def _vk_for(key: str) -> int:
        lookup = vk_map.get(key.lower())
        if lookup is not None:
            return lookup
        if len(key) == 1:
            return ord(key.upper())
        raise RuntimeError(f"unsupported hotkey: {key}")

    def _send_scan(scan: int, *, is_key_up: bool) -> None:
        flags = key_scancode | (key_up if is_key_up else 0)
        event = INPUT(
            type=input_keyboard,
            u=_INPUTUNION(ki=KEYBDINPUT(0, scan, flags, 0, 0)),
        )
        ctypes.set_last_error(0)
        sent = send_input(1, ctypes.byref(event), ctypes.sizeof(INPUT))
        if sent != 1:
            raise RuntimeError(
                f"SendInput failed for scan={scan} up={is_key_up} "
                f"last_error={ctypes.get_last_error()}"
            )

    def _send_windows_hotkey_keybd_event() -> None:
        held_vks: list[int] = []
        try:
            for key in keys[:-1]:
                vk = _vk_for(key)
                scan = int(user32.MapVirtualKeyW(vk, 0))
                #region debug-point gsx-acp-buttons:windows-hotkey-fallback-hold
                debug_event(
                    "acp.gsx.hotkey.windows.fallback.hold",
                    key=str(key),
                    vk=int(vk),
                    scan=int(scan),
                )
                #endregion
                user32.keybd_event(vk, scan, 0, 0)
                held_vks.append(vk)

            last_vk = _vk_for(keys[-1])
            last_scan = int(user32.MapVirtualKeyW(last_vk, 0))
            #region debug-point gsx-acp-buttons:windows-hotkey-fallback-press
            debug_event(
                "acp.gsx.hotkey.windows.fallback.press",
                key=str(keys[-1]),
                vk=int(last_vk),
                scan=int(last_scan),
                hold_ms=int(key_hold_s * 1000),
            )
            #endregion
            user32.keybd_event(last_vk, last_scan, 0, 0)
            time.sleep(key_hold_s)
            user32.keybd_event(last_vk, last_scan, key_up, 0)
        finally:
            for vk in reversed(held_vks):
                scan = int(user32.MapVirtualKeyW(vk, 0))
                #region debug-point gsx-acp-buttons:windows-hotkey-fallback-release
                debug_event(
                    "acp.gsx.hotkey.windows.fallback.release",
                    vk=int(vk),
                    scan=int(scan),
                )
                #endregion
                user32.keybd_event(vk, scan, key_up, 0)

    #region debug-point gsx-acp-buttons:windows-hotkey-enter
    debug_event(
        "acp.gsx.hotkey.windows.enter",
        keys="|".join(keys),
        key_count=int(len(keys)),
        foreground=str(_foreground_window_title() or ""),
    )
    #endregion
    held: list[int] = []
    try:
        for key in keys[:-1]:
            scan = _scan_for(key)
            #region debug-point gsx-acp-buttons:windows-hotkey-hold
            debug_event(
                "acp.gsx.hotkey.windows.hold",
                key=str(key),
                vk=0,
                scan=int(scan),
                flags=int(key_scancode),
            )
            #endregion
            _send_scan(scan, is_key_up=False)
            held.append(scan)

        last_scan = _scan_for(keys[-1])
        #region debug-point gsx-acp-buttons:windows-hotkey-press
        debug_event(
            "acp.gsx.hotkey.windows.press",
            key=str(keys[-1]),
            vk=0,
            scan=int(last_scan),
            held_count=int(len(held)),
        )
        #endregion
        try:
            _send_scan(last_scan, is_key_up=False)
            time.sleep(key_hold_s)
            _send_scan(last_scan, is_key_up=True)
        except RuntimeError as exc:
            #region debug-point gsx-acp-buttons:windows-hotkey-fallback-enter
            debug_event(
                "acp.gsx.hotkey.windows.fallback.enter",
                keys="|".join(keys),
                reason=str(exc),
            )
            #endregion
            _send_windows_hotkey_keybd_event()
    finally:
        for scan in reversed(held):
            #region debug-point gsx-acp-buttons:windows-hotkey-release
            debug_event(
                "acp.gsx.hotkey.windows.release",
                vk=0,
                scan=int(scan),
                flags=int(key_scancode | key_up),
            )
            #endregion
            _send_scan(scan, is_key_up=True)


def _is_acp_gsx_mapping(mapping_name: str, gsx_hotkeys: dict[str, tuple[str, tuple[str, ...], bool]]) -> bool:
    return bool(mapping_name and mapping_name in gsx_hotkeys)


def _is_gsx_target_window(title: str) -> bool:
    lower = (title or "").strip().lower()
    return bool(lower) and (
        "microsoft flight simulator" in lower
        or "flight simulator" in lower
        or "gsx" in lower
    )


_GSX_FOCUS_TOKENS = (
    "Microsoft Flight Simulator",
    "Flight Simulator 2024",
    "Flight Simulator",
    "GSX",
)


class _MainThreadGsxFocusProxy(QObject):
    """Marshallt EnumWindows/AttachThreadInput/SetForegroundWindow auf den
    Main-/UI-Thread.

    Diese Win32-Fensterverwaltungs-APIs sind NICHT dafür gedacht, wiederholt
    aus einem Hintergrund-Thread aufgerufen zu werden, während Qt auf dem
    Main-Thread parallel seine eigene Fenster-/Message-Verwaltung macht:
    AttachThreadInput() verschmilzt die Input-Queues zweier Threads, und
    EnumWindows()/SetForegroundWindow() fassen globalen Desktop-Zustand an.
    Genau dieser Aufruf-Pfad (ACP-GSX-Hotkey → _ensure_gsx_target_window →
    EnumWindows/AttachThreadInput vom FenixBridgeWorker-Thread aus, nicht dem
    Main-Thread) passt zu den wiederholten, IDENTISCHEN python312.dll-Crash-
    Offsets in der Windows-Ereignisanzeige (0xc0000005, immer wieder derselbe
    Offset — ein klares Zeichen für einen deterministischen Bug statt
    zufälliger Hardware-Flakiness). Die eigentliche Win32-Arbeit läuft jetzt
    synchron auf dem Main-Thread (dort, wo auch Qt seine Fenster verwaltet);
    der Worker-Thread wartet mit Timeout auf das Ergebnis, damit ein
    hängender Fokus-Versuch nicht die ganze Bridge blockiert.
    """

    _request = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._call_lock = threading.Lock()
        self._tokens: tuple[str, ...] = ()
        self._result = ""
        self._done = threading.Event()
        self._request.connect(self._do_focus, Qt.ConnectionType.QueuedConnection)

    def focus(self, tokens: tuple[str, ...], *, timeout: float = 2.0) -> str:
        with self._call_lock:
            self._tokens = tokens
            self._done.clear()
            self._request.emit()
            if not self._done.wait(timeout):
                return ""
            return self._result

    def _do_focus(self) -> None:
        try:
            self._result = _focus_desktop_window(*self._tokens)
        except Exception:
            self._result = ""
        finally:
            self._done.set()


_GSX_FOCUS_PROXY: "_MainThreadGsxFocusProxy | None" = None
_GSX_FOCUS_PROXY_LOCK = threading.Lock()


def _get_gsx_focus_proxy() -> "_MainThreadGsxFocusProxy | None":
    """Singleton-Proxy erzeugen — MUSS beim ersten Aufruf auf dem Main-Thread
    passieren (z.B. beim Erzeugen von FenixBridge/FenixBridgeWorker), sonst
    hat das QObject die falsche Thread-Affinität und QueuedConnection landet
    nie im Event-Loop des Main-Threads."""
    global _GSX_FOCUS_PROXY
    app = QApplication.instance()
    if app is None or QThread.currentThread() is not app.thread():
        return _GSX_FOCUS_PROXY
    with _GSX_FOCUS_PROXY_LOCK:
        if _GSX_FOCUS_PROXY is None:
            _GSX_FOCUS_PROXY = _MainThreadGsxFocusProxy()
        return _GSX_FOCUS_PROXY


def _focus_desktop_window_safe(*tokens: str) -> str:
    """Wie _focus_desktop_window(), aber vom Main-Thread ausgeführt, falls
    der Aufrufer (z.B. FenixBridgeWorker) auf einem Hintergrund-Thread läuft."""
    app = QApplication.instance()
    if app is None or QThread.currentThread() is app.thread():
        return _focus_desktop_window(*tokens)
    proxy = _GSX_FOCUS_PROXY
    if proxy is None:
        # Proxy wurde noch nicht vom Main-Thread initialisiert — sicherer
        # Fallback: gar nicht fokussieren, statt riskant vom falschen
        # Thread aus EnumWindows/AttachThreadInput aufzurufen.
        return _foreground_window_title()
    return proxy.focus(tokens)


def _ensure_gsx_target_window() -> tuple[str, bool]:
    """Prüfen, ob MSFS/GSX im Vordergrund ist — falls nicht, aktiv dorthin fokussieren."""
    title = _foreground_window_title()
    if _is_gsx_target_window(title):
        return title, True
    focused_title = _focus_desktop_window_safe(*_GSX_FOCUS_TOKENS)
    if _is_gsx_target_window(focused_title):
        return focused_title, True
    return focused_title or title, False


ACP_GSX_LED_LVARS: dict[str, str] = {
    "PED-ACP1-VHF1": "L:I_ASP_VHF_1_SEND",
    "PED-ACP1-VHF2": "L:I_ASP_VHF_2_SEND",
    "PED-ACP1-VHF3": "L:I_ASP_VHF_3_SEND",
    "PED-ACP1-HF1": "L:I_ASP_HF_1_SEND",
    "PED-ACP1-HF2": "L:I_ASP_HF_2_SEND",
    "PED-ACP1-INT": "L:I_ASP_INT_SEND",
    "PED-ACP1-CAB": "L:I_ASP_CAB_SEND",
    "PED-ACP1-VOICE": "L:I_ASP_VOICE",
    "PED-ACP1-PA": "L:I_ASP_PA_SEND",
    "PED-ACP2-VHF1": "L:I_ASP2_VHF_1_SEND",
    "PED-ACP2-VHF2": "L:I_ASP2_VHF_2_SEND",
    "PED-ACP2-VHF3": "L:I_ASP2_VHF_3_SEND",
    "PED-ACP2-HF1": "L:I_ASP2_HF_1_SEND",
    "PED-ACP2-HF2": "L:I_ASP2_HF_2_SEND",
    "PED-ACP2-INT": "L:I_ASP2_INT_SEND",
    "PED-ACP2-CAB": "L:I_ASP2_CAB_SEND",
    "PED-ACP2-VOICE": "L:I_ASP2_VOICE",
    "PED-ACP2-PA": "L:I_ASP2_PA_SEND",
}

# Crew Ansagen ↔ linkes ACP (CPT): Firmware ACP1-IN:11 = PED-ACP1-PA.
# Bei aktivem Pax-Call leuchtet PA; Drücken bestätigt den Ruf.
CREW_ANSAGEN_PAX_CALL_LVAR = "L:CREW_ANSAGEN_PAX_CALL"
CREW_ANSAGEN_PAX_CALL_ACK_LVAR = "L:CREW_ANSAGEN_PAX_CALL_ACK"
ACP_CPT_PA_MAPPING = "PED-ACP1-PA"
ACP_CPT_PA_LED_LVAR = "L:I_ASP_PA_SEND"

ACP_ANNU_SUBSCRIBE_LVARS: tuple[str, ...] = tuple(
    dict.fromkeys(
        (
            *ACP_GSX_LED_LVARS.values(),
            "L:A_PED_LIGHTING_PEDESTAL",
            "L:S_OH_INT_LT_ANN_LT",
        )
    )
)

TCAS_SUBSCRIBE_LVARS: tuple[str, ...] = (
    "L:XPNDR_clr",
    "L:XPNDR_pos",
    "L:XPNDR_temp",
    "L:XPNDR_timeout",
    "L:XPNDR_act",
    "L:XPNDR_key",
    "L:N_FREQ_XPDR_SELECTED",
    "L:N_PED_XPDR_CHAR_DISPLAYED",
    "L:N_FREQ_STANDBY_XPDR_SELECTED",
    "(A:TRANSPONDER CODE:1, Number)",
    "L:FNX2PLD_xpdr",
    "L:TRANSPONDER CODE:1",
    "L:S_XPDR_OPERATION",
    "L:S_XPDR_ATC",
    "L:S_XPDR_ALTREPORTING",
    "L:S_XPDR_MODE",
    "L:S_XPDR_TCAS_MODE",
    "L:S_PED_ATC_0",
    "L:S_PED_ATC_1",
    "L:S_PED_ATC_2",
    "L:S_PED_ATC_3",
    "L:S_PED_ATC_4",
    "L:S_PED_ATC_5",
    "L:S_PED_ATC_6",
    "L:S_PED_ATC_7",
    "L:S_PED_ATC_CLR",
    "L:A_PED_LIGHTING_PEDESTAL",
    "L:A_OH_LIGHTING_OVD",
    "L:S_OH_INT_LT_ANN_LT",
    "L:A32NX_TRANSPONDER_MODE",
    "L:A32NX_TRANSPONDER_SYSTEM",
    "L:A32NX_TRANSPONDER_CODE",
    "L:A32NX_SWITCH_ATC_ALT",
    "L:A32NX_SWITCH_TCAS_Position",
    "L:A32NX_SWITCH_TCAS_TRAFFIC_POSITION",
    "L:A32NX_ELEC_AC_1_BUS_IS_POWERED",
    "L:A32NX_ELEC_AC_ESS_BUS_IS_POWERED",
    "L:A32NX_ELEC_AC_2_BUS_IS_POWERED",
    "L:B_ELEC_BUS_POWER_AC_1",
    "L:B_ELEC_BUS_POWER_AC_2",
    "L:B_ELEC_BUS_POWER_AC_ESS",
    "L:I_XPDR_FAIL",
)
TCAS_AC_BUS_LVARS: tuple[str, ...] = (
    "L:A32NX_ELEC_AC_1_BUS_IS_POWERED",
    "L:A32NX_ELEC_AC_ESS_BUS_IS_POWERED",
    "L:A32NX_ELEC_AC_2_BUS_IS_POWERED",
    "L:B_ELEC_BUS_POWER_AC_1",
    "L:B_ELEC_BUS_POWER_AC_2",
    "L:B_ELEC_BUS_POWER_AC_ESS",
)
TCAS_POWER_REEVAL_KEYS: frozenset[str] = frozenset(TCAS_AC_BUS_LVARS)
TCAS_ATC_FAIL_REEVAL_KEYS: frozenset[str] = frozenset({
    "L:I_XPDR_FAIL",
})
TCAS_INTEGRAL_LIGHT_LVARS: tuple[str, ...] = (
    "L:A_PED_LIGHTING_PEDESTAL",
    "L:A_OH_LIGHTING_OVD",
)
# Gemeinsame Fenix-LVars (EXT PWR / INT LT PED) — gelten für ALLE Pedestal-Panels,
# nicht nur ATC-TCAS. Panel-eigene LVars (I_PED_RMP*, I_ASP_*, I_XPDR_*) bleiben
# pro Mapping getrennt.
PEDESTAL_INT_LT_PED_LVAR = "L:A_PED_LIGHTING_PEDESTAL"
# CPT-DOOR + Flood/INTEG-Panel (Flachband): Backlight = INTEG MAIN (Sim + A1).
CPT_DOOR_BACKLIGHT_LVAR = "L:A_MIP_LIGHTING_INTEG_MAIN"
CPT_DOOR_BACKLIGHT_LVARS: tuple[str, ...] = (CPT_DOOR_BACKLIGHT_LVAR,)
CPT_DOOR_LIGHT_PUSH_KEYS: frozenset[str] = frozenset({
    "A_MIP_LIGHTING_INTEG_MAIN",
    "A_MIP_LIGHTING_FLOOD_MAIN",
    "A_MIP_LIGHTING_FLOOD_PEDESTAL",
})
CPT_DOOR_BACKLIGHT_PUSH_KEY = "A_MIP_LIGHTING_INTEG_MAIN"
CPT_DOOR_ADIRS_BIT = 5
CPT_DOOR_ANALOG_STABLE_COUNT = 1
CPT_DOOR_ANALOG_STABLE_DELTA = 90
CPT_DOOR_ANALOG_STABLE_MIN_SEC = 0.02
CPT_DOOR_BL_HYSTERESIS_PCT = 2.0
CPT_DOOR_BL_MIN_INTERVAL_SEC = 0.12
CPT_DOOR_ANALOG_MIN_DELTA = 2
CPT_DOOR_TCAS_SHIELD_SEC = 0.85
CPT_DOOR_HW_TRACK_DELTA = 30
CPT_DOOR_ANALOG_TRUST_LOW = 35
CPT_DOOR_ANALOG_TRUST_HIGH = 820
CPT_DOOR_FLOAT_BAND_LO = 170
CPT_DOOR_FLOAT_BAND_HI = 520
# Capt-Flood-Kette (Flachband): A0=MAIN links, A1=INTEG, A2=PED rechts (getrennte LVars).
CPT_DOOR_MIP_FLOOD_MAIN_LVAR = "L:A_MIP_LIGHTING_FLOOD_MAIN"
CPT_DOOR_MIP_FLOOD_PED_LVAR = "L:A_MIP_LIGHTING_FLOOD_PEDESTAL"
# Fenix INTEG Captain-Poti (A1): VC = INTEG MAIN, Pedestal-BL = INT LT PED.
CPT_DOOR_INTEG_PRIMARY_LVARS: tuple[str, ...] = (
    "L:A_MIP_LIGHTING_INTEG_MAIN",
    PEDESTAL_INT_LT_PED_LVAR,
)
CPT_DOOR_INTEG_PROBE_LVARS: tuple[str, ...] = (
    *CPT_DOOR_INTEG_PRIMARY_LVARS,
    "L:A_MIP_LIGHTING_INT_LT",
    "L:A_MIP_LIGHTING_INTEGRAL",
)
CPT_DOOR_INTEG_WRITE_LVARS = CPT_DOOR_INTEG_PRIMARY_LVARS
CPT_DOOR_ADIRS_GHOST_TOGGLES = 12
CPT_DOOR_ADIRS_GHOST_WINDOW_SEC = 2.5
CPT_DOOR_ADIRS_SUPPRESS_SEC = 12.0
CPT_DOOR_ADIRS_DEBOUNCE_SEC = 0.085
# Overhead INT LT "ANN LT"-Schalter. In TEST-Stellung sollen alle
# Annunciator/Panel-LEDs voll leuchten. Live-Beobachtung: BRT = 0, TEST != 0.
ANN_LT_TEST_LVAR = "L:S_OH_INT_LT_ANN_LT"
# MAX7219 — Segment-Helligkeit (unabhängig von Label-Backlight / INT LT)
TCAS_MAX7219_BRIGHTNESS = 12
TCAS_BACKLIGHT_PWM_A = 254.0
TCAS_BACKLIGHT_PWM_B = 2.5
TCAS_DISPLAY_REEVAL_KEYS: frozenset[str] = frozenset({
    "L:N_FREQ_XPDR_SELECTED",
    "L:N_FREQ_STANDBY_XPDR_SELECTED",
    "L:N_PED_XPDR_CHAR_DISPLAYED",
    "L:FNX2PLD_xpdr",
    "L:FNX2PLD_XPDR",
    "L:A32NX_TRANSPONDER_CODE",
    "L:XPNDR_CLR",
    "L:XPNDR_POS",
    "L:XPNDR_TEMP",
    "(A:TRANSPONDER CODE:1, NUMBER)",
})
TCAS_DISPLAY_LIVE_LVARS: frozenset[str] = TCAS_DISPLAY_REEVAL_KEYS
RMP_GOODBYE_LEFT = "Good  "
RMP_GOODBYE_RIGHT = " bye  "
RMP_GOODBYE_SECONDS = 2.5
ENCODER_ACTION_MIN_SECONDS = 0.05
ACP_ENCODER_ACTION_MIN_SECONDS = 0.002

PWM_OUTPUT_PINS = {
    "Backlight Brt",
    "Backlight_BRT",
    "Backlight_Brt",
    "Backlight-BRT",
    "ACP1-BLT-BRT",
    "ACP2-BLT-BRT",
    "Annunciator Brt",
    "Anunnciator Brt",
    "Annu_BRT",
    "Annu-BRT",
    "ACP1-ANNU",
    "ACP2-ANNU",
}

FREQ_SENTINEL = 118000

WXR_SELECTOR_DEVICES = frozenset({
    "MultiScan-MAN",
    "MultiScan-AUTO",
    "GCS-Auto",
    "SYS-1",
    "SYS-2",
})

WXR_GAIN_LVAR_MIN = -5.0
WXR_GAIN_LVAR_MAX = 4.0
ECAM_SWITCH_INDICATORS: dict[str, str] = {
    "HYD": "L:I_ECAM_HYD",
    "FUEL": "L:I_ECAM_FUEL",
    "COND": "L:I_ECAM_COND",
    "DOOR": "L:I_ECAM_DOOR",
}
ECAM_EXPECTED_FW = "1.4"
FELTYPAEDE_BIT_DEBOUNCE_SEC = 0.035
# Chrono GPIO (DATE/CHR/RST): Bounce sonst toggelt lokale Uhr mehrfach/s.
CHRONO_BTN_DEBOUNCE_SEC = 0.20
CHRONO_MOMENTARY_BITS = frozenset({0, 4, 7})  # DATE, CHR_CHR, CHR_RST
CHRONO_ET_BITS = frozenset({1, 5, 6})  # ET_RST, ET_RUN, ET_STP
# Live-Push Sim↔Panel (sonst bleiben N_/S_MIP_CLOCK_* tot).
CHRONO_LIVE_LVARS: tuple[str, ...] = (
    "L:N_MIP_CLOCK_CHR",
    "L:N_MIP_CLOCK_ET",
    "L:N_MIP_CLOCK_DATE",
    "L:S_MIP_CLOCK_CHR",
    "L:S_MIP_CLOCK_RST",
    "L:S_MIP_CLOCK_ET",
    "L:S_MIP_CLOCK_DATE",
    "(E:ZULU TIME, second)",
)
ACP_INPUT_GRACE_SEC = 0.08
ACP_BUTTON_DEBOUNCE_SEC = 0.06
ACP_BUTTON_BURST_WINDOW_SEC = 1.6
ACP_BUTTON_BURST_MAX = 12
ACP_BUTTON_BURST_SUPPRESS_SEC = 2.5
# ACP REQ wie andere Feltypaede-Panels (30 ms) — schnellere Taster/Encoder-Erfassung.
ACP_REQ_INTERVAL_SEC = 0.03
RMP_INPUT_GRACE_SEC = 0.05
RMP_BUTTON_DEBOUNCE_SEC = 0.050
RMP_BUTTON_MIN_HOLD_SEC = 0.50
RMP_CHANNEL_LED_HOLD_SEC = 2.5
RMP_CHANNEL_CONFIRM_TIMEOUT_SEC = 5.0
RMP_XFER_DISPLAY_GUARD_MIN_SEC = 0.50
RMP_XFER_DISPLAY_GUARD_MAX_SEC = 2.5
RMP_ENCODER_MIN_INTERVAL_SEC = 0.055
RMP_OUTER_ENCODER_MIN_INTERVAL_SEC = 0.11
RMP_INNER_ENCODER_MIN_INTERVAL_SEC = 0.065
RMP_OUTER_ENCODER_STEP_MAX = 1
RMP_OUTER_ENCODER_PENDING_MAX = 1
RMP_ENCODER_BOUNCE_SUPPRESS_SEC = 0.065
# ACP MUX: Schritt zwischen REQ-Frames oder Abstand zur letzten Sim-Position.
ACP_MUX_STEP_MIN_DELTA = 8
ACP_MUX_TOUCH_MIN_DELTA = 8
ACP_MUX_FORWARD_MIN_DELTA = 22
ACP_MUX_NOISE_RAW_LO = 155
ACP_MUX_NOISE_RAW_HI = 390
ACP_MUX_REAL_POT_DELTA = 45
ACP_MUX_IDLE_TRACK_MAX = 10
ACP_MUX_CONNECT_GUARD_SEC = 5.0
ACP_MUX_CONNECT_GUARD_DELTA = 38
ACP_MUX_BURST_MIN_DOMINANT = 22
ACP_MUX_BURST_DOMINANCE_RATIO = 2.5
ACP_MUX_MIN_INTERVAL_SEC = 0.05
ACP_LED_TX_QUIET_SEC = 0.10
ACP_MUX_PROBE_LOG_SEC = 12.0
# Dual-Ring Crosstalk: ein Dreh am Außenring liefert oft einen Geister-Tick innen
# (ENC-OUT und ENC-IN gleichzeitig → Frequenz bleibt stehen / zuckt nur).
RMP_ENCODER_CROSSTALK_LOCK_SEC = 0.07
RMP_ENCODER_BURST_WINDOW_SEC = 2.5
RMP_ENCODER_BURST_MAX = 120
RMP_ENCODER_BURST_SUPPRESS_SEC = 1.5
RMP_MODE_BUTTON_BITS = frozenset({8, 9, 10, 11, 12})
RMP_MODE_BUTTON_DEBOUNCE_SEC = 0.18
# MobiFlight BLT (Output 8–13) — Backlight-Platzhalter, keine Modus-Annuniatoren
RMP_BLT_SR_BITS = frozenset(range(8, 14))
RMP_DISPLAY_POLL_SEC = 0.065
RMP_DISPLAY_POLL_WITH_WASM_SEC = 0.08
RMP_ENCODER_STEP_MAX = 1
RMP_DISPLAY_READ_MAX_AGE = 0.0
RMP_DISPLAY_BURST_SEC = 0.8
# Kurz: ACP/TCAS nicht blockieren. Kein Catchup-Flood mehr.
# Nach Encoder-Tick lokale STBY halten — sonst pollt Fenix-Altwert zurück (Snapback).
RMP_ENCODER_EDIT_HOLD_SEC = 3.0
RMP_ENCODER_DISPLAY_MIN_SEC = 0.032
RMP_ENCODER_CONFIRM_TIMEOUT_SEC = 8.0
RMP_ENCODER_MAX_FAILS = 6
RMP_STDBY_DISPLAY_MODULE = 1
RMP_ADF_SR_BIT = 14
ACP_BL_SYNC_MIN_SEC = 0.04
RMP_ACP_ATTACH_SUPPRESS_SEC = 0.0
SIM_LOG_DEDUPE_SEC = 2.0
ECAM_CHAIN_GHOST_BITS: frozenset[int] = frozenset()
ECAM_CHAIN_GHOST_PAIR_SEC = 3.5
ECAM_CHAIN_GHOST_DEBOUNCE_SEC = 1.5
ECAM_CHAIN_GHOST_SUPPRESS_SEC = 20.0
ECAM_CHAIN_CROSSTALK_SEC = 0.22
ECAM_BUTTON_DEBOUNCE_SEC = 0.12
TCAS_BUTTON_DEBOUNCE_SEC = 0.28
# CLR prellt mechanisch oft nach (ein Druck -> zwei Press/Release-Zyklen),
# wodurch zwei Ziffern statt einer gelöscht wurden. 0.28 s fasst das Prellen
# zu einem Tastendruck zusammen, lässt aber bewusstes mehrfaches Tippen zu.
TCAS_CLR_DEBOUNCE_SEC = 0.28
TCAS_BUTTON_LATCH_TIMEOUT_SEC = 1.5
TCAS_DIGIT_DEBOUNCE_SEC = 0.14
TCAS_DISPLAY_OVERRIDE_SEC = 1.2
TCAS_FENIX_EDIT_HOLD_SEC = 12.0
TCAS_DISPLAY_COMMIT_HOLD_SEC = 0.55
TCAS_CLEARED_HOLD_SEC = 90.0
TCAS_ROTARY_DEBOUNCE_SEC = 0.07
TCAS_PEDESTAL_GHOST_SUPPRESS_SEC = 5.0
PEDESTAL_GHOST_SUPPRESS_SEC = TCAS_PEDESTAL_GHOST_SUPPRESS_SEC
# Panels sind eigenständig — kein Eingabe-/SR-Crosstalk zwischen Pedestal-Boards.
# Backlight: jedes Panel synchronisiert L:A_PED_LIGHTING_PEDESTAL nur auf seinen COM-Port.
RMP_TCAS_INPUT_SHIELD_SEC = 0.0
RMP_TCAS_CROSSTALK_SUPPRESS_SEC = 0.0
PEDESTAL_CROSSTALK_PANELS = frozenset({"RMP", "RMP-FO"})
PEDESTAL_AC_PANELS = frozenset({
    "ACP",
    "ACP-FO",
    "RMP",
    "RMP-FO",
    "PED-WXR",
    "ATC-TCAS",
    "CPT-DOOR",
    "PED-ECAM-SW",
    "PED-ENG-START",
    "SPEED-BRAKE",
    "FLOOD-LT",
    "MIP-HYD-PRS",
})
TCAS_SWITCH_DEBOUNCE_SEC = 0.30
# Flatter-/Oszillationserkennung für Positions-Schalter (z. B. XPDR System-Set):
# Zählt Flanken in einem Fenster; ab N Flanken gilt der Schalter als flatternd
# und Eingaben werden gefiltert, bis er ruhig ist.
TCAS_SWITCH_NOISE_WINDOW_SEC = 5.0
TCAS_SWITCH_NOISE_EDGES = 4
TCAS_SIM_MIN_GAP_SEC = 0.028
TCAS_SIM_CLR_GAP_SEC = 0.022
TCAS_SIM_DIGIT_GAP_SEC = 0.018
TCAS_SIM_ROTARY_GAP_SEC = 0.012
ECAM_PULSE_RELEASE_SEC = 0.12
ECAM_LED_HOLD_SEC = 1.2
FELTYPAEDE_REQ_INTERVAL_SEC = 0.03
# RMP: ohne periodisches REQ kommen nach dem ersten Status keine Encoder-/Tasten-
# Frames mehr (Firmware streamt nicht dauerhaft). ACP hat eigenes Intervall.
RMP_REQ_INTERVAL_SEC = 0.05
# Max. Serial-Zeilen pro Board pro Worker-Tick — verhindert, dass ein Panel
# (z. B. ACP-MUX-Spam) RMP/TCAS/WXR verzögert.
_SERIAL_LINES_PER_BOARD_PER_LOOP = 32
_SERIAL_MUX_LINES_PER_BOARD_PER_LOOP = 16
# Hartes Zeitbudget pro Serial-Tier pro Loop — eine Familie blockiert nicht den Rest.
_SERIAL_TIER_BUDGET_S: dict[int, float] = {
    0: 0.002,  # RMP
    1: 0.001,  # TCAS
    2: 0.001,  # ACP
    3: 0.001,  # Other
}
# Pedestal 0–17 (Momentary) + Switching-Panel (Ped Fenix Komplett.mfproj)
# ATT 20–22 | AIR 23 + 28 (CAPT=Mitte ohne Bit) | DMC 29–31 | ND 24–26 (Hardware-Verdrahtung)
# Fenix-LVars: 2=NORM, 1=CAPT, 0=FO/HDG — Werte nach Hardware-Label (ped_ecam_sw.json)
ECAM_BUTTON_ISR_BITS = frozenset(range(18))
ECAM_ROTARY_GROUPS: tuple[dict[str, object], ...] = (
    {
        "name": "ATT-HDG",
        "bits": (20, 21, 22),
        "lvar": "S_DISPLAY_ATT_HDG",
        "values": {20: 0.0, 21: 2.0, 22: 1.0},
        "middle_value": None,
        "cache": "ecam_att_hdg_value",
    },
    {
        "name": "AIR-DATA",
        "bits": (23, 28),
        "lvar": "S_DISPLAY_AIR_DATA",
        "values": {23: 2.0, 28: 0.0},
        "middle_value": 1.0,
        "cache": "ecam_air_data_value",
    },
    {
        "name": "EIS-DMC",
        "bits": (29, 30, 31),
        "lvar": "S_DISPLAY_EIS_DMC",
        "values": {29: 2.0, 30: 1.0, 31: 0.0},
        "middle_value": None,
        "cache": "ecam_eis_dmc_value",
    },
    {
        "name": "ECAM-ND",
        "bits": (24, 25, 26),
        "lvar": "S_DISPLAY_ECAM_ND_XFR",
        "values": {24: 2.0, 25: 1.0, 26: 0.0},
        "middle_value": None,
        "cache": "ecam_ecam_nd_value",
    },
)
ECAM_SWITCH_ISR_BITS = frozenset(
    bit for group in ECAM_ROTARY_GROUPS for bit in group["bits"]  # type: ignore[misc]
)
ECAM_SWITCH_MASK = sum(1 << bit for bit in ECAM_SWITCH_ISR_BITS)
ECAM_ROTARY_MASKS: dict[str, int] = {
    str(group["name"]): sum(1 << bit for bit in group["bits"])  # type: ignore[misc]
    for group in ECAM_ROTARY_GROUPS
}
ECAM_MAPPED_ISR_BITS = ECAM_BUTTON_ISR_BITS | ECAM_SWITCH_ISR_BITS
ECAM_HOLD_LVAR_PREFIXES = ("S_DISPLAY_",)

# Alle Panels die das Feltypaede-Seriell-Protokoll (LED1-4 / IN1-4 / BL / AN) verwenden
_FELTYPAEDE_PANELS = frozenset(
    {
        "PED-ECAM-SW",
        "PED-ENG-START",
        "SPEED-BRAKE",
        "FLOOD-LT",
        "ACP",
        "ACP-FO",
        "Chrono",
        "Autobrake",
    }
)
ECAM_DEFAULT_BL_PWM = 255
ECAM_DEFAULT_AN_PWM = 255
ECAM_AN_HOLD_PWM = 200
ECAM_MIN_BL_PWM = 1
# WXR: Mindesthelligkeit wenn LVAR=0 (Knopf aus oder LVAR nicht verfügbar)
WXR_BACKLIGHT_LINEAR_SCALE = 2.54   # 0–100 % → 1..254 (hoher Wert = heller, siehe FW ≥1.2)
WXR_DISCO_PWM = 50                  # Disco/Init: mittelhell (invertiert — niedrig = hell)
WXR_BL_SYNC_MIN_SEC = 0.05
WXR_BL_PCT_DELTA = 0.15
WXR_BL_PWM_DELTA = 2
WXR_BLT_ON_MIN_PCT = 0.8
WXR_BLT_OFF_MAX_PCT = 0.25
WXR_BL_HOLD_PERCENT = 100.0
WXR_BL_HOLD_MAX_SEC = 5.0
# Live-Probe: Fenix/MSFS nutzen je nach Version unterschiedliche Quellen
WXR_LIGHT_PROBE_TARGETS: tuple[str, ...] = (
    "(L:A_PED_LIGHTING_PEDESTAL, Number) 100 *",
    "(L:A_PED_LIGHTING_PEDESTAL, Number)",
    "(A:LIGHT POTENTIOMETER:15, Percent)",
    "(A:LIGHT POTENTIOMETER:85, Percent)",
    "(A:LIGHT POTENTIOMETER:86, Percent)",
)
WXR_LIGHT_PROBE_KEYS: frozenset[str] = frozenset(
    t.strip().upper() for t in WXR_LIGHT_PROBE_TARGETS
)
TCAS_OH_LIGHT_PROBE_TARGETS: tuple[str, ...] = (
    "(L:A_OH_LIGHTING_OVD, Number) 100 *",
    "(L:A_OH_LIGHTING_OVD, Number)",
)
TCAS_LIGHTING_SUBSCRIBE: tuple[str, ...] = (
    TCAS_INTEGRAL_LIGHT_LVARS
    + TCAS_OH_LIGHT_PROBE_TARGETS
    + WXR_LIGHT_PROBE_TARGETS
    + (
        "(L:A_PED_LIGHTING_PEDESTAL) 100 *",
        "(L:A_OH_LIGHTING_OVD) 100 *",
    )
)
TCAS_LIGHT_PUSH_KEYS: frozenset[str] = frozenset(
    name.strip().upper()
    for name in (
        *TCAS_INTEGRAL_LIGHT_LVARS,
        *TCAS_OH_LIGHT_PROBE_TARGETS,
        *WXR_LIGHT_PROBE_TARGETS,
        "(L:A_PED_LIGHTING_PEDESTAL) 100 *",
        "(L:A_OH_LIGHTING_OVD) 100 *",
    )
)
# Nur Display/Squawk + INT LT live — Beleuchtung nur Flag, Serial im Main-Loop.
TCAS_LIVE_LVARS: frozenset[str] = frozenset({
    "L:N_FREQ_XPDR_SELECTED",
    "L:N_FREQ_STANDBY_XPDR_SELECTED",
    "L:N_PED_XPDR_CHAR_DISPLAYED",
    "L:FNX2PLD_XPDR",
    "L:XPNDR_CLR",
    "L:XPNDR_POS",
    "L:XPNDR_TEMP",
    "(A:TRANSPONDER CODE:1, NUMBER)",
    "L:A_PED_LIGHTING_PEDESTAL",
    "L:A_OH_LIGHTING_OVD",
    "(L:A_PED_LIGHTING_PEDESTAL) 100 *",
    "(L:A_OH_LIGHTING_OVD) 100 *",
    "(A:LIGHT POTENTIOMETER:85, PERCENT)",
    "(A:LIGHT POTENTIOMETER:85, Percent)",
    "(A:LIGHT POTENTIOMETER:15, Percent)",
})
RMP_LIVE_LVARS: frozenset[str] = frozenset(
    {
        "L:N_PED_RMP1_ACTIVE",
        "L:N_PED_RMP1_STDBY",
        "L:N_PED_RMP2_ACTIVE",
        "L:N_PED_RMP2_STDBY",
    }
) | all_rmp_sync_lvar_names() | rmp_encoder_lvar_names()
TCAS_LIGHTING_LIVE: tuple[str, ...] = (
    "L:A_PED_LIGHTING_PEDESTAL",
    "L:A_OH_LIGHTING_OVD",
    "(A:LIGHT POTENTIOMETER:85, Percent)",
    "(A:LIGHT POTENTIOMETER:15, Percent)",
    "(A:LIGHT POTENTIOMETER:86, Percent)",
)
TCAS_BACKLIGHT_CONFIRM_MIN_PCT = 0.5
# CPT-DOOR Poti-Filter: Mitte (1..219) = Rauschen; 1023↔0-Flips unterdrücken.
CPT_DOOR_ANALOG_FLOAT_CEILING = 180
CPT_DOOR_ANALOG_MIN_HIGH = 250
CPT_DOOR_ANALOG_FLIP_MS = 0.09
CPT_DOOR_ANALOG_UNSTABLE_MAX_DELTA = 400
CPT_DOOR_ANALOG_WARN_DELAY_SEC = 2.0
# Keine ADC-Aenderung trotz laufendem Status → Flachband/Poti tot (nicht Software).
CPT_DOOR_ANALOG_DEAD_SPAN = 60
CPT_DOOR_ANALOG_DEAD_SEC = 20.0
CPT_DOOR_ANALOG_CHANNEL_LABELS: dict[str, str] = {
    "A0": "Main-Flood MAIN (links)",
    "A1": "INTEG (Mitte)",
    "A2": "Main-Flood PED (rechts)",
}
# Entspricht firmware DEFAULT_BACKLIGHT_PWM (Settings/LED-Test — hell sichtbar)
TCAS_BACKLIGHT_HOLD_PWM = 255
TCAS_BACKLIGHT_HOLD_MAX_SEC = 5.0
ACP_BL_HOLD_PWM = 75
ACP_AN_HOLD_PWM = 75
ACP_ANNU_LIT_PWM = 255
ACP_ANNU_BL_FLOOR = 100
ACP_ANNU_LED_KEEPALIVE_SEC = 0.2
HYD_FUEL_BACKLIGHT_DEVICE = "Backlight Brt"
HYD_FUEL_ANNUNCIATOR_DEVICE = "Annunciator Brt"
CHRONO_BACKLIGHT_DEVICE = "Backlight_Brt"
AUTOBRAKE_BACKLIGHT_DEVICE = "Backlight Brt"
AUTOBRAKE_ANNUNCIATOR_DEVICE = "Annunciator Brt"
ACP_BACKLIGHT_SR_BITS = 7
PEDESTAL_AC_DEBOUNCE_SEC = 0.25
RMP_BL_HOLD_PERCENT = 75.0
RMP_BL_SYNC_MIN_SEC = 0.05
RMP_BL_PCT_DELTA = 0.15
RMP_BL_PWM_DELTA = 2
RMP_BLT_ON_MIN_PCT = 0.8
RMP_BLT_OFF_MAX_PCT = 0.25
# MAX7219 — fest aus Hardware-Config (ohp_rmp1.json „brightness“: 11), nicht INT LT
RMP_MAX7219_BRIGHTNESS = 11
RMP_ONLINE_KEEPALIVE_SEC = 4.0
# RMP.ino BOOT_MESSAGE_DURATION_MS (5000) + Puffer — danach Anzeige erneut pushen
RMP_BOOT_RESYNC_DELAYS = (5.15,)
RMP_BOOT_MSG_CLEAR_SEC = RMP_BOOT_RESYNC_DELAYS[-1]
WXR_SELECTOR_DEBOUNCE_SEC = 0.32
WXR_GCS_APPLY_MIN_SEC = 0.45
BRIDGE_EXPECTED_PANEL_FW: dict[str, str] = {
    "RMP": "1.6",
    "RMP-FO": "1.6",
    "ACP": "2.1",
    "ACP-FO": "2.1",
    "ATC-TCAS": "2.21",
    "PED-WXR": "1.2",
}
# Fenix-Panels zuerst verbinden (Pico/Hyd-Fuel nicht als „erstes" Panel)
_BRIDGE_CONNECT_PRIORITY: dict[str, int] = {
    # Hyd Fuel should never be first: if COM4 stalls, it can delay all pedestal panels.
    "Hyd Fuel": 9,
    # ACP vor RMP — LED/MUX brauchen stabilen Pro-Micro-USB (RMP winerror 22 killt TX).
    "ACP": 1,
    "ACP-FO": 1,
    "ATC-TCAS": 2,
    "PED-WXR": 3,
    "RMP": 4,
    "RMP-FO": 4,
    "PED-ECAM-SW": 5,
    "FLOOD-LT": 6,
    "CPT-DOOR": 7,
    "MIP-HYD-PRS": 8,
    "Chrono": 8,
    "Autobrake": 8,
}
_ATTACH_STAGGER_SECONDS = 0.55
_MISSING_PORT_LOG_SEC = 30.0
_MISSING_PORT_ATTACH_DELAY = 3.0  # ECAM/WXR nicht sichtbar → 3s warten, nicht alle 50ms USB scannen
_MISSING_PORT_RETRY_SEC = 45.0
_MISSING_PORT_OFFLINE_RETRY_SECONDS = 10.0
_BOOTLOADER_RETRY_SECONDS = 4.0
_PORT_BUSY_RETRY_SECONDS = 3.0
_ACP_WXR_BUSY_RETRY_SECONDS = 0.6
_TCAS_BUSY_RETRY_SECONDS = 0.45
_HYD_FUEL_ATTACH_RETRY_SECONDS = 0.08
# Mindest-Quarantäne nach busy_external — muss >= serial_devices Busy-Cache sein.
_BUSY_EXTERNAL_FLOOR_S = 3.0
HYD_FUEL_ANNUNCIATOR_FIXED_PWM = 140
HYD_FUEL_BUTTON_RETRIGGER_SEC = 0.035
OHP_BRIDGE_MODULES = frozenset({"Hyd Fuel", "OHP-LIGHT", "OHP-AIR-COND"})
# Kein eigener COM — Potis/Backlight laufen über CPT-DOOR-Flachband (siehe flood_lt.json).
_VIRTUAL_BRIDGE_MODULES = frozenset({"FLOOD-LT"})


def _bridge_serial_board(board: PcbBoard) -> bool:
    if board.module_name in _VIRTUAL_BRIDGE_MODULES:
        return False
    if board.controller == "pro_micro":
        return True
    return board.controller == "pico" and board.module_name in OHP_BRIDGE_MODULES


def _bridge_connect_order(boards: list[PcbBoard]) -> list[PcbBoard]:
    def sort_key(board: PcbBoard) -> tuple[int, str]:
        priority = _BRIDGE_CONNECT_PRIORITY.get(board.module_name, 20)
        if board.controller != "pro_micro" and board.module_name not in OHP_BRIDGE_MODULES:
            priority += 30
        return (priority, board.serial_port or board.name)

    return sorted(boards, key=sort_key)


def _asp_indicator_lit(raw: float | int | None) -> bool:
    """Fenix I_ASP_* — positive Werte als LED an behandeln."""
    if raw is None:
        return False
    try:
        return float(raw) > 0.01
    except (TypeError, ValueError):
        return False


def _rmp_mobi_pwm_from_percent(percent: float) -> int:
    """Legacy MobiFlight 254-$*2.5 — nur Panels deren FW nochmal invertiert (WXR)."""
    pct = max(0.0, min(100.0, float(percent)))
    if pct <= TCAS_BACKLIGHT_CONFIRM_MIN_PCT:
        return 0
    return max(1, min(254, int(round(TCAS_BACKLIGHT_PWM_A - pct * TCAS_BACKLIGHT_PWM_B))))


def _ecam_pedestal_bl_pwm_from_percent(percent: float) -> int:
    """Feltypaede ECAM Pin 6 + U4/U7 — 0–100 % → 0–255 (hoch = hell vor OE-Invert)."""
    pct = max(0.0, min(100.0, float(percent)))
    if pct <= TCAS_BACKLIGHT_CONFIRM_MIN_PCT:
        return 0
    return max(ECAM_MIN_BL_PWM, min(255, int(round(pct * 2.55))))


def _rmp_panel_pwm_from_percent(percent: float) -> int:
    """RMP Desktop-FW: analogWrite(desired) ohne Invert — INT LT hoch = PWM hoch = hell."""
    pct = max(0.0, min(100.0, float(percent)))
    if pct <= TCAS_BACKLIGHT_CONFIRM_MIN_PCT:
        return 0
    return max(1, min(254, int(round(pct * 2.54))))


def _acp_pwm_from_percent(percent: float) -> int:
    """ACP Feltypaede BL/AN — active-high 0–255 (Firmware: analogWrite, 255 = hell)."""
    return _ecam_pedestal_bl_pwm_from_percent(percent)


def _rmp_hardware_display_text(text: str) -> str:
    """6 MAX7219-Digits + DP — volle XXX.XXX (126.775), kein Kürzen der Nachkommastellen."""
    raw = (text or "").strip()
    if raw.replace(" ", "") == "dAtA":
        return " dAtA  "[:7].ljust(7)
    if raw.startswith("C-"):
        return raw[:7].ljust(7)
    if "." in raw:
        whole, frac = raw.split(".", 1)
        whole = whole.strip().zfill(3)[-3:]
        frac = (frac + "000")[:3]
        return f"{whole}.{frac}"[:7].ljust(7)
    digits = "".join(ch for ch in raw if ch.isdigit())
    if len(digits) >= 4:
        whole = digits[:-3].zfill(3)[-3:]
        frac = digits[-3:].ljust(3, "0")[:3]
        return f"{whole}.{frac}"[:7].ljust(7)
    return raw[:7].ljust(7)


def _rmp_vhf3_data_active(
    lvars: LvarClient | None,
    profile,
) -> bool:
    """Fenix DATA-Modus — nur wenn VHF3-Annunciator an ist (nicht nur Wert 118000)."""
    from app.services.rmp_lvars import rmp_indicator_lit
    from app.services.sim_backend.wasm_push import lvar_cache_get

    if lvars is None or profile is None:
        return False
    if _ann_lt_test_active(lvars):
        return False
    key = f"L:I_{profile.prefix}_VHF3"
    raw = lvars.get_fast(key, max_age=0.0)
    if raw is None:
        raw = lvar_cache_get(key, max_age=1.0)
    return rmp_indicator_lit(raw)


def _rmp_standby_local_matches_sim(local: int, sim_hz: int) -> bool:
    from app.services.rmp_lvars import RMP_STDBY_SIM_MATCH_TOLERANCE_HZ

    return abs(int(sim_hz) - int(local)) <= int(RMP_STDBY_SIM_MATCH_TOLERANCE_HZ)


def _rmp_nav_course_display_allowed(lvars: LvarClient | None, profile) -> bool:
    """C-xxx nur bei exklusivem NAV — nie wenn VHF/HF auch/stattdessen aktiv.

    sticky VOR/NAV-LVar=1 + echte VHF-Taste erzeugte sonst C-/C-00-Flackern.
    """
    from app.services.rmp_lvars import rmp_active_channel_kind, rmp_indicator_lit

    if lvars is None or profile is None:
        return False
    kind = rmp_active_channel_kind(lvars, profile, max_age=1.0)
    if kind != "nav":
        return False
    # Defensiv: irgendein VHF/HF-Annunciator an → kein Course-Display.
    for key in ("VHF1", "VHF2", "VHF3", "HF1", "HF2"):
        ch = next((c for c in profile.channels if c.key == key), None)
        if ch is None:
            continue
        raw = lvars.get_fast(ch.indicator_lvar, max_age=1.0)
        if rmp_indicator_lit(raw):
            return False
    return True


def _rmp_format_display_hz(
    module: int,
    mapping: OutputMapping,
    hz: int,
    *,
    sentinel: int = FREQ_SENTINEL,
    lvars: LvarClient | None = None,
    profile=None,
) -> str | None:
    from app.services.rmp_lvars import (
        format_rmp_display_from_mapping,
        rmp_is_course_value,
    )

    nav_course = _rmp_nav_course_display_allowed(lvars, profile)
    # Kleine Werte (1..359) ohne exklusiven NAV-Kanal = Übergang/Müll —
    # nicht schreiben (sonst Flackern / Display „aus“).
    if rmp_is_course_value(int(hz)) and not nav_course:
        return None
    if int(hz) <= 0 and not nav_course:
        return None
    course_mode = module == RMP_STDBY_DISPLAY_MODULE and nav_course
    # STBY-Mapping compare_if ist "C-$" (Kurs-Template) — nie als DATA-Sentinel.
    raw_compare = (mapping.compare_if or "").strip()
    if raw_compare.startswith("C-"):
        sentinel_text = "dAtA"
    else:
        sentinel_text = raw_compare if raw_compare else "dAtA"
    use_sentinel = (
        module == 0
        and int(hz) == int(sentinel)
        and _rmp_vhf3_data_active(lvars, profile)
    )
    return format_rmp_display_from_mapping(
        float(hz),
        sentinel=sentinel if use_sentinel else -1,
        sentinel_text=sentinel_text,
        course_mode=course_mode,
    )


def _rmp_skip_channel_button_release(mapping: InputMapping) -> bool:
    """Fenix S_PED_RMP*: Release auf 0 würde LED blinken lassen — nur Press senden."""
    if not mapping.action_off or not mapping.action_on:
        return False
    if _normalized_action(mapping.action_on) == _normalized_action(mapping.action_off):
        return False
    target_on = _extract_write_lvar(_normalized_action(mapping.action_on))
    target_off = _extract_write_lvar(_normalized_action(mapping.action_off))
    if not target_on or target_on != target_off:
        return False
    upper = target_on.upper()
    if "_POWER" in upper or "XFER" in upper:
        return False
    on_lit = _extract_literal_value(_normalized_action(mapping.action_on))
    off_lit = _extract_literal_value(_normalized_action(mapping.action_off))
    return on_lit == 1.0 and off_lit == 0.0


ECAM_MIN_AN_PWM = 1
ECAM_STARTUP_DURATION_SEC = 3.0
ECAM_STARTUP_ALL_ON_SEC = 0.5
ECAM_STARTUP_STEP_SEC = 0.1
ECAM_STARTUP_END_OFF_SEC = 0.35
ECAM_PEDESTAL_LVAR = "A_PED_LIGHTING_PEDESTAL"
ECAM_ROTARY_STABLE_SEC = 0.08
ECAM_ROTARY_REAPPLY_SEC = 0.10
# 4× TLC5917 Daisy-Chain (Latch 2 / Clock 3 / Data 4)
# LED1 U2 bits 0–7   Korry oben (ENG, BLEED, …)
# LED2 U3 bits 8–13  Korry mitte (DOOR, WHEEL, …)
# LED3 U4 bits 16–23 Main-Panel-Backlight (PWM Helligkeit Pin 6)
# LED4 U7 bits 24–27 Switching-Backlight Extra-Board (4 Kanäle)
# Annu-Helligkeit Pin 5 PWM (OE U2+U3)
ECAM_SR_BIT_COUNT = 32
ECAM_KORRY_MASK = 0x3FFF
ECAM_MAIN_BACKLIGHT_MASK = 0x00FF0000
ECAM_SWITCHING_BACKLIGHT_MASK = 0x0F000000
ECAM_BACKLIGHT_MASK = ECAM_MAIN_BACKLIGHT_MASK | ECAM_SWITCHING_BACKLIGHT_MASK

# ISR-Bit (InputShifter / ExtPin) → LED Output-Bit (mfproj ECAM-OUT)
def _ecam_pwm_default(pin: str) -> int:
    if "ANNU" in (pin or "").upper():
        return ECAM_DEFAULT_AN_PWM
    return ECAM_DEFAULT_BL_PWM


def _ecam_clamp_pwm(pin: str, value: int | None) -> int:
    upper = (pin or "").upper()
    if "BACKLIGHT" in upper or "BL" in upper:
        return max(0, min(255, int(value))) if value is not None else ECAM_DEFAULT_BL_PWM
    if value is None:
        return _ecam_pwm_default(pin)
    clamped = max(0, min(255, int(value)))
    floor = ECAM_MIN_AN_PWM if "ANNU" in upper else ECAM_MIN_BL_PWM
    return max(floor, clamped)


ECAM_INPUT_LED_BITS: dict[int, int] = {
    0: 4,    # HYD
    1: 5,    # FUEL
    2: 7,    # COND
    3: 8,    # DOOR
    4: 0,    # ENG
    5: 1,    # BLD
    6: 2,    # PRS / CAB PRESS
    7: 3,    # ELEC
    9: 12,   # STS
    12: 9,   # WHEEL
    13: 10,  # FCTL
    15: 11,  # CLR RIGHT
    16: 13,  # CLR LEFT
    17: 6,   # APU
}

HARDWARE_NAME_ALIASES: dict[str, str] = {
    "CTRTKPump1": "CTKPump1",
    "CTRTKPump2": "CTKPump2",
    "XFeed": "X-Feed",
    "ENG1 Pump": "Eng1PumpGreen",
    "ENG2Pump": "Eng2PumpYellow",
    "ELECPump": "ElecPumpBlue",
    "ELEC2Pump": "ElecPumpYellow",
    "PTU": "HydPTU",
    "Rat Man": "HydRAT",
    # Chrono.mfmc — direkte GPIO-Pins (nicht ECAM-74HC165!):
    # Pin0=DATE,1=ET_RST,2=GPS_INT,3=GPS_GPS,4=CHR_CHR,5=ET_RUN,6=ET_STP,7=CHR_RST
    "InputShifter:0": "DATE",
    "InputShifter:1": "ET_RST",
    "InputShifter:2": "GPS_INT",
    "InputShifter:3": "GPS_GPS",
    "InputShifter:4": "CHR_CHR",
    "InputShifter:5": "ET_RUN",
    "InputShifter:6": "ET_STP",
    "InputShifter:7": "CHR_RST",
}

HYD_FUEL_SHIFTER_ALIASES: dict[str, str] = {
    # Hyd Fuel (Pico/Feltypaede ISR fallback):
    # Falls Firmware nur {"isr":...} liefert, diese Bit-Zuordnung auf
    # bestehende Mapping-Hardware-Namen auflösen.
    "InputShifter:0": "LTKPump1",
    "InputShifter:1": "LTKPump2",
    "InputShifter:2": "CTRTKPump1",
    "InputShifter:3": "CTRTKPump2",
    "InputShifter:4": "RTKPump1",
    "InputShifter:5": "RTKPump2",
    "InputShifter:6": "XFeed",
    "InputShifter:7": "ELECPump",
    "InputShifter:8": "ELEC2Pump",
    "InputShifter:9": "ENG1 Pump",
    "InputShifter:10": "ENG2Pump",
    "InputShifter:11": "PTU",
    "InputShifter:12": "Rat Man",
    "InputShifter:13": "ModeSel",
    # Hyd Fuel Mapping-Name ist ModeSel; Roh-Device „Mode Sel“ ebenfalls.
    "Mode Sel": "ModeSel",
}


@dataclass
class LvarOutputBinding:
    board_id: str
    kind: str  # led | pwm | display
    mapping: OutputMapping
    bit: int = 0
    display_module: int = 0


@dataclass
class BridgeState:
    running: bool = False
    msfs_connected: bool = False
    message: str = "Gestoppt"


def _wasm_interface_connected() -> bool:
    try:
        from app.services.wasm_interface_service import WasmInterfaceService

        return WasmInterfaceService.instance().is_connected
    except Exception:
        return False


@dataclass
class WxrSwitchState:
    multiscan_man: bool = False
    multiscan_auto: bool = False
    gcs_auto: bool = False
    sys1_on: bool = False
    sys2_on: bool = False
    last_multiscan: int | None = None
    last_gcs: int | None = None
    last_sys: int | None = None
    gcs_last_apply_at: float = 0.0
    selector_last_at: dict[str, float] = field(default_factory=dict)
    selector_hw_state: dict[str, bool] = field(default_factory=dict)
    gain_adc_min: int | None = None
    gain_adc_max: int | None = None


@dataclass
class SimWriteRequest:
    key: str
    action: object
    ok_label: str
    fail_label: str
    min_gap: float = 0.0
    ready_at: float = 0.0


@dataclass
class BoardRuntime:
    board_id: str
    module_name: str
    mapping: ProjectConfig
    input_index: dict[str, InputMapping] = field(default_factory=dict)
    led_mappings: list[tuple[int, OutputMapping]] = field(default_factory=list)
    pwm_outputs: list[OutputMapping] = field(default_factory=list)
    display_mappings: list[tuple[int, OutputMapping]] = field(default_factory=list)
    led_bit_state: dict[int, int] = field(default_factory=dict)
    sr_mask: int = 0
    led_cursor: int = 0
    display_cursor: int = 0
    last_output_values: dict[str, int] = field(default_factory=dict)
    last_display_text: dict[int, str] = field(default_factory=dict)
    tcas_squawk_cache: int | None = None
    # Zaehler fuer aufeinanderfolgende Serial-Write-Fehlschlaege (RMP/ACP) --
    # siehe _note_serial_write_failure(): EIN einzelner Write-Timeout ist bei
    # USB-Hubs mit vielen Panels normal (kurzer Bus-Jitter) und darf NICHT
    # sofort zum kompletten Disconnect fuehren, sonst reisst das den Port
    # immer wieder neu auf, bevor er sich stabilisieren kann. Wird bei JEDEM
    # erfolgreichen Write zurueckgesetzt -- erst mehrere FOLGENDE Fehlschlaege
    # ohne zwischenzeitlichen Erfolg heissen, dass der Port wirklich tot ist.
    serial_write_fail_count: int = 0
    # Nach COM-Open: Pro Micro bootet nach DTR — Write-Fails kurz ignorieren.
    serial_write_grace_until: float = 0.0
    tcas_maq_mode: bool = False
    tcas_panel_power_on: bool = True
    maq_atc_last_cmd: str = ""
    tcas_serial_opened_at: float = 0.0
    tcas_maq_boot_synced: bool = False
    tcas_clr_press_at: float = 0.0
    tcas_display_burst_until: float = 0.0
    tcas_display_dirty: bool = False
    tcas_display_stuck_boot: bool = False
    tcas_display_stuck_since: float = 0.0
    tcas_hw_ack_text: str = ""
    tcas_hw_ack_at: float = 0.0
    tcas_disp_pending_text: str = ""
    tcas_disp_reset_at: float = 0.0
    tcas_edit_char_count: int = -1
    tcas_edit_stby: int = 0
    tcas_disp_override: str | None = None
    tcas_disp_override_until: float = 0.0
    tcas_commit_hold_until: float = 0.0
    tcas_commit_last_at: float = 0.0
    tcas_code_locked_log_at: float = 0.0
    tcas_fenix_edit_until: float = 0.0
    tcas_user_cleared: bool = False
    tcas_clr_catchup_left: int = 0
    tcas_clr_catchup_next_at: float = 0.0
    tcas_button_latched: dict[str, bool] = field(default_factory=dict)
    tcas_button_latch_at: dict[str, float] = field(default_factory=dict)
    tcas_button_last_at: dict[str, float] = field(default_factory=dict)
    tcas_last_rotary_key: str = ""
    tcas_switch_state: dict[str, bool] = field(default_factory=dict)
    tcas_switch_last_at: dict[str, float] = field(default_factory=dict)
    tcas_switch_edges: dict[str, list[float]] = field(default_factory=dict)
    tcas_switch_noisy: dict[str, bool] = field(default_factory=dict)
    tcas_code_committed: bool = False
    tcas_ac_powered: bool | None = None
    tcas_sim_busy: bool = False
    tcas_bl_pwm_sent: int = -1
    tcas_sr_mask_sent: int = -1
    tcas_lighting_confirmed: bool = False
    tcas_last_light_pct: float = -1.0
    tcas_disp_bl_sent: int = -1
    tcas_bl_hold_logged: bool = False
    tcas_bl_hold_started_at: float = 0.0
    tcas_bl_hold_last_send: float = 0.0
    tcas_lighting_seen: bool = False
    tcas_msfs_flag_sent: int = -1
    tcas_fw_settings_active: bool = False
    splash_cleared: bool = False
    splash_clear_at: float = 0.0
    hardware_ready: bool = False
    disco_active: bool = False
    disco_started_at: float = 0.0
    disco_last_frame_at: float = 0.0
    disco_phase: int = 0
    rmp_power_on: bool | None = True
    rmp_goodbye_until: float = 0.0
    wxr_switches: WxrSwitchState = field(default_factory=WxrSwitchState)
    ecam_hw_test_until: float = 0.0
    ecam_startup_started_at: float = 0.0
    ecam_wasm_warned: bool = False
    ecam_button_last_at: dict[str, float] = field(default_factory=dict)
    ecam_firmware_version: str = ""
    ecam_isr_suspect: bool = False
    ecam_feltypaede_mode: bool = False
    ecam_push_mode: bool = False
    feltypaede_input_state: int = 0
    feltypaede_inputs_initialized: bool = False
    feltypaede_status_seen: bool = False
    serial_error_count: int = 0
    # Letzter erfolgreicher Serial-Empfang (Bytes). ACP spammt MUX dauernd —
    # lange Stille bei offenem Handle = Zombie-Port (FO tot ohne Disconnect).
    serial_last_rx_at: float = 0.0
    feltypaede_bit_last_at: dict[int, float] = field(default_factory=dict)
    feltypaede_idle_mask: int = 0
    feltypaede_idle_learned: bool = False
    feltypaede_idle_samples: int = 0
    feltypaede_bit_saw_low: dict[int, bool] = field(default_factory=dict)
    feltypaede_ghost_edge_at: dict[int, float] = field(default_factory=dict)
    feltypaede_ghost_suppress_until: float = 0.0
    feltypaede_ghost_warned: bool = False
    feltypaede_bl_pwm: int = 0
    speedbrake_pot_raw: int = -1
    speedbrake_pot_raw_instant: int = -1
    flaps_mux_raw: int = -1
    feltypaede_an_pwm: int = 0
    ecam_last_pwm_sent_at: float = 0.0
    ecam_lighting_seen: bool = False
    ecam_bl_hold_started_at: float = 0.0
    ecam_switches_initialized: bool = False
    ecam_last_sent_sr_mask: int = -1
    ecam_chain_press_bit: int = -1
    ecam_chain_press_at: float = 0.0
    ecam_att_hdg_value: int | None = None
    ecam_air_data_value: int | None = None
    ecam_eis_dmc_value: int | None = None
    ecam_ecam_nd_value: int | None = None
    ecam_switch_ghost_mask: int = 0
    ecam_led_hold_until: dict[int, float] = field(default_factory=dict)
    ecam_led_exclusive_bit: int = -1
    ecam_led_exclusive_until: float = 0.0
    ecam_korry_latched_bit: int = -1
    ecam_idle_stuck_button_bits: frozenset[int] = frozenset()
    ecam_rotary_stable_mask: dict[str, int] = field(default_factory=dict)
    ecam_rotary_stable_since: dict[str, float] = field(default_factory=dict)
    ecam_rotary_last_apply_at: dict[str, float] = field(default_factory=dict)
    cpt_door_lighting_seen: bool = False
    cpt_door_lighting_confirmed: bool = False
    cpt_door_ped_live: bool = False
    cpt_door_bl_hold_started_at: float = 0.0
    cpt_door_bl_hold_logged: bool = False
    cpt_door_bl_pwm_sent: int = -1
    cpt_door_last_light_pct: float = -1.0
    cpt_door_last_led1_sent: int = -1
    cpt_door_bl_smoothed_pct: float = -1.0
    cpt_door_bl_last_sync_at: float = 0.0
    cpt_door_hw_integ_pct: float = 0.0
    cpt_door_hw_flood_cpt_pct: float = 0.0
    cpt_door_hw_flood_ped_pct: float = 0.0
    cpt_door_hw_integ_at: float = 0.0
    cpt_door_adirs_suppress_until: float = 0.0
    cpt_door_adirs_ghost_logged: bool = False
    cpt_door_adirs_toggle_at: list[float] = field(default_factory=list)
    cpt_door_analog_logged: bool = False
    cpt_door_a1_wiring_warned: bool = False
    cpt_door_ribbon_wiring_warned: bool = False
    cpt_door_analog_first_at: float = 0.0
    cpt_door_analog_dead_warned: set[str] = field(default_factory=set)
    cpt_door_analog_ok_logged: set[str] = field(default_factory=set)
    wxr_backlight_init_done: bool = False
    wxr_light_last_pwm: int = -1
    wxr_last_bl_log_at: float = 0.0
    wxr_lighting_confirmed: bool = False
    wxr_lighting_seen: bool = False
    wxr_bl_hold_started_at: float = 0.0
    wxr_blt_sr_enabled: bool = False
    wxr_bl_last_sync_at: float = 0.0
    wxr_last_light_pct: float = -1.0
    acp_backlight_init_done: bool = False
    # ISR-Bits die beim Idle-Learn schon HIGH waren (Kett-Rauschen) — ignorieren.
    acp_idle_stuck_button_bits: frozenset[int] = frozenset()
    acp_led_sync_due_at: float = 0.0
    rmp_encoder_disp_last_at: dict[int, float] = field(default_factory=dict)
    acp_lighting_confirmed: bool = False
    acp_lighting_seen: bool = False
    acp_bl_pwm_sent: int = -1
    acp_an_pwm_sent: int = -1
    acp_bl_hold_started_at: float = 0.0
    acp_bl_hold_logged: bool = False
    acp_last_light_pct: float = -1.0
    acp_last_sr_mask_sent: int = -1
    acp_last_raw_line: str = ""
    acp_last_raw_line_at: float = 0.0
    acp_last_raw_repeat_count: int = 0
    acp_annu_local_until: dict[int, float] = field(default_factory=dict)
    acp_annu_exclusive_bit: int = -1
    acp_annu_exclusive_until: float = 0.0
    # Solange physische Taste gehalten wird, bleibt die ANNU-LED an.
    acp_annu_held_bit: int = -1
    acp_bl_last_sync_at: float = 0.0
    acp_mux_baselines_seeded: bool = False
    acp_connect_at: float = 0.0
    acp_ped_low_logged: bool = False
    acp_connect_hold_logged: bool = False
    acp_hw_revision: int = 1
    acp_bl_hold_deferred_at: float = 0.0
    chrono_disp_last_poll_at: float = 0.0
    rmp_backlight_init_done: bool = False
    rmp_lighting_confirmed: bool = False
    rmp_bl_hold_started_at: float = 0.0
    rmp_bl_pwm_sent: int = -1
    rmp_bl_last_sync_at: float = 0.0
    rmp_blt_sr_enabled: bool = False
    rmp_disp_bl_sent: int = -1
    rmp_last_light_pct: float = -1.0
    rmp_lighting_seen: bool = False
    rmp_bl_hold_logged: bool = False
    rmp_maq_mode: bool = False
    rmp_firmware_version: str = ""
    rmp_ident_retry_at: float = 0.0
    rmp_ident_wait_since: float = 0.0
    rmp_display_resync_at: float = 0.0
    rmp_display_resync_done: bool = False
    rmp_display_resync_base_at: float = 0.0
    rmp_display_resync_phase: int = 0
    rmp_last_external_sync_at: float = 0.0
    rmp_display_burst_until: float = 0.0
    rmp_hw_activity_until: float = 0.0
    rmp_encoder_edit_until: float = 0.0
    rmp_encoder_last_step_at: float = 0.0
    rmp_encoder_lock_hw: str = ""
    rmp_encoder_lock_until: float = 0.0
    rmp_local_hz: dict[int, int] = field(default_factory=dict)
    rmp_input_state: int = 0
    rmp_inputs_initialized: bool = False
    rmp_last_status_line: str = ""
    rmp_leds_synced: bool = False
    rmp_power_off_suppress_until: float = 0.0
    rmp_power_sim_sync_suppress_until: float = 0.0
    rmp_online_keepalive_at: float = 0.0
    input_suppress_until: float = 0.0
    button_edge_state: dict[str, bool] = field(default_factory=dict)
    button_last_at: dict[str, float] = field(default_factory=dict)
    button_burst_at: dict[str, list[float]] = field(default_factory=dict)
    button_burst_suppress_until: dict[str, float] = field(default_factory=dict)
    rmp_encoder_last_at: dict[str, float] = field(default_factory=dict)
    rmp_encoder_last_hw_delta: dict[str, int] = field(default_factory=dict)
    rmp_encoder_last_hw_at: dict[str, float] = field(default_factory=dict)
    # 2026-07-12: Ticks, die innerhalb von min_gap ankamen (siehe
    # _handle_rmp_maq_status_line) und deshalb NICHT sofort angewendet wurden --
    # werden NICHT verworfen (das kostete beim schnellen Drehen echte Detents
    # und war exakt das gemeldete "RMP dreht kurz, dann blockiert es"), sondern
    # hier gesammelt und beim naechsten erlaubten Tick fuer denselben Encoder
    # GESAMMELT (mehrere Schritte in einem Fenix-Write) nachgeholt.
    rmp_encoder_pending: dict[str, int] = field(default_factory=dict)
    rmp_encoder_fail_count: dict[str, int] = field(default_factory=dict)
    rmp_encoder_burst_at: list[float] = field(default_factory=list)
    # MF-Ticks die Fenix/STBY noch nicht bestätigt hat — Catchup nachsenden.
    rmp_encoder_debt: int = 0
    rmp_encoder_debt_action: str = ""
    rmp_encoder_catchup_at: float = 0.0
    rmp_standby_last_hz: int | None = None
    encoder_burst_suppress_until: float = 0.0
    encoder_burst_warned: bool = False
    rmp_mode_button_suppress_until: float = 0.0
    rmp_lvar_pulses: dict[str, tuple[float, bool]] = field(default_factory=dict)
    rmp_momentary_led: dict[str, bool] = field(default_factory=dict)
    rmp_momentary_until: dict[str, float] = field(default_factory=dict)
    rmp_channel_led_hold_until: float = 0.0
    rmp_pending_channel_bit: int | None = None
    rmp_pending_channel_until: float = 0.0
    rmp_xfer_resync_at: float = 0.0
    rmp_xfer_display_hold_since: float = 0.0
    rmp_xfer_display_hold_until: float = 0.0
    rmp_xfer_pre_active_hz: int | None = None
    rmp_xfer_pre_standby_hz: int | None = None
    rmp_xfer_expected_active_hz: int | None = None
    rmp_xfer_expected_standby_hz: int | None = None
    rmp_xfer_pinned_act_text: str = ""
    rmp_xfer_pinned_stby_text: str = ""

    @classmethod
    def create(cls, board: PcbBoard, mapping: ProjectConfig) -> BoardRuntime:
        runtime = cls(
            board_id=board.id,
            module_name=board.module_name,
            mapping=mapping,
            input_index=_build_input_index(mapping.inputs),
        )
        runtime._split_outputs()
        return runtime

    def _split_outputs(self) -> None:
        self.led_mappings.clear()
        self.pwm_outputs.clear()
        self.display_mappings.clear()
        for mapping in self.mapping.outputs:
            if not mapping.active:
                continue
            pin = mapping.pin or mapping.device or ""
            if pin.startswith("Display "):
                module = max(0, int(pin.split()[1]) - 1)
                self.display_mappings.append((module, mapping))
            elif pin.startswith("Output "):
                if "|" in pin:
                    for part in pin.split("|"):
                        part = part.strip()
                        if not part.startswith("Output "):
                            continue
                        bit = int(part.split()[1])
                        self.led_mappings.append((bit, mapping))
                        self.led_bit_state.setdefault(bit, 0)
                else:
                    bit = int(pin.split()[1])
                    self.led_mappings.append((bit, mapping))
                    self.led_bit_state.setdefault(bit, 0)
            elif mapping.device_type == "Output" or pin in PWM_OUTPUT_PINS:
                self.pwm_outputs.append(mapping)
            elif pin in {"MLS_SEL", "ILS_SEL"}:
                self.pwm_outputs.append(mapping)


class FenixBridgeWorker(QThread):
    log_message = Signal(str, str)
    state_changed = Signal(object)
    pcb_active_changed = Signal(str, bool)
    board_seat_changed = Signal(str, str, str)
    module_serial_changed = Signal(str, str)

    def __init__(
        self,
        boards: list[PcbBoard],
        mappings: dict[str, ProjectConfig],
        settings: SettingsManager | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._boards = boards
        self._mappings = mappings
        self._settings = settings or SettingsManager()
        self._running = False
        self._shutting_down = False
        self._sim_backend = None
        self._lvars: BackendLvarClient | None = None
        self._hevents: BackendHeventClient | None = None
        self._simvars: BackendSimVarClient | None = None
        self._runtimes: dict[str, BoardRuntime] = {}
        self._serial_ports: dict[str, object] = {}
        self._serial_buffers: dict[str, str] = {}
        self._rmp_last_display_write_at: dict[str, float] = {}
        self._leds_per_tick = 20
        self._last_encoder_at: dict[str, float] = {}
        self._last_mux_analog_value: dict[str, float] = {}
        self._last_mux_analog_raw: dict[str, int] = {}
        self._ecam_pending_releases: list[tuple[float, str, float]] = []
        self._acp_gsx_last_press_at: dict[str, float] = {}
        self._last_encoder_dir: dict[str, int] = {}
        self._unmapped_log_at: dict[str, float] = {}
        self._unmapped_logged: set[str] = set()
        # OHP-LIGHT: Man VS koppelt in Seatbelt-ISR — Bridge verwirft Seatbelt kurz.
        self._ohp_manvs_guard_until: float = 0.0
        self._ohp_seatbelt_press_at: float = 0.0
        self._port_busy_since: dict[str, float] = {}
        # Mehrere Boards gleichzeitig: WriteFile ERROR_BAD_COMMAND / Hub-Reset
        # → Ruhephase ohne Close/Reopen (sonst Windows-USB-„Doing“-Sturm).
        self._usb_bus_fail_at: dict[str, float] = {}
        self._usb_bus_calm_until: float = 0.0
        # board_id → monotonic: Writes/Fail-Zählung erst danach (Pro-Micro-Boot).
        self._serial_quiet_until: dict[str, float] = {}
        # winerror 22: Handle tot — nicht weiter schreiben, einmalig nach Hub-Ruhe reopen.
        self._serial_bus_dead: set[str] = set()
        self._serial_hub_freeze_until: float = 0.0
        self._serial_handshake_due_at: dict[str, float] = {}
        self._serial_bus_recover_at: dict[str, float] = {}
        self._serial_bus_dead_logged: set[str] = set()
        self._tcas_lvars_ready = False
        self._last_tcas_xpndr_poll = 0.0
        self._last_tcas_display_push = 0.0
        self._last_rmp_panel_activity_at = 0.0
        self._pedestal_crosstalk_at: dict[str, float] = {}
        self._pedestal_ac_power_state: bool | None = None
        self._pedestal_ac_debounce_value: bool | None = None
        self._pedestal_ac_debounce_at: float = 0.0
        self._fw_mismatch_logged: set[str] = set()
        self._last_tcas_disp_log: dict[str, str] = {}
        self._last_tcas_disp_log_at: dict[str, float] = {}
        self._sim_log_dedupe_at: dict[str, float] = {}
        self._last_feltypaede_req: dict[str, float] = {}
        # Letzter "VER;"-Poke pro ACP-Board (siehe _poll_feltypaede_serial_requests) --
        # getrennt von _last_feltypaede_req, weil VER viel seltener als REQ raus muss.
        self._last_acp_ver_poke: dict[str, float] = {}
        self._last_msfs_retry = 0.0
        self._wasm_upgrade_pending = False
        self._wasm_push_listener = None
        self._lvar_output_listener = None
        self._attach_lock = threading.Lock()
        self._pending_attach: list[tuple[PcbBoard, ProjectConfig | None]] = []
        self._pending_reconnect: list[tuple[PcbBoard, ProjectConfig | None]] = []
        self._attach_stagger_until: float = 0.0
        # AutoConnect darf Start-Boards nicht parallel erneut anhängen, solange
        # der Worker noch MSFS verbindet / den ersten COM-Open macht.
        self._startup_claim_until: float = 0.0
        self._startup_claimed_ids: frozenset[str] = frozenset()
        self._lvar_push_setup_at: float = 0.0
        self._lvar_push_setup_pending: bool = False
        self._output_push_ui_log_at: float = 0.0
        self._tcas_display_listener = None
        self._wasm_output_push_active = False
        self._lvar_output_bindings: dict[str, list[LvarOutputBinding]] = {}
        self._last_pedestal_usb_write_at: float = 0.0
        self._serial_bus_err_streak: dict[str, int] = {}
        self._acp_output_push_ui_at: float = 0.0
        self._acp_annu_keepalive_at: dict[str, float] = {}
        self._local_skip_modules: set[str] = set()
        self._acp_sidecar_led_hook = None
        self._acp_led_write_quiet_until: dict[str, float] = {}
        self._rmp_attach_backoff_until: dict[str, float] = {}
        self._acp_led_tx_logged_at: dict[str, float] = {}
        self._acp_mux_probe_logged_at: dict[str, float] = {}
        self._last_pot_send_at: dict[str, float] = {}
        self._last_pot_raw_sent: dict[str, int] = {}
        self._acp_volume_edge_latch: dict[str, str] = {}
        self._cpt_door_analog_peak: dict[str, int] = {}
        self._cpt_door_pedestal_bl_sync_at: float = 0.0
        self._cpt_door_float_warned: set[str] = set()
        self._cpt_door_unstable_warned: set[str] = set()
        self._cpt_door_analog_prev: dict[str, int] = {}
        self._cpt_door_analog_prev_at: dict[str, float] = {}
        self._cpt_door_analog_range: dict[str, tuple[int, int]] = {}
        self._cpt_door_analog_confirmed_range: dict[str, tuple[int, int]] = {}
        self._cpt_door_stable_buf: dict[str, list[tuple[int, float]]] = {}
        self._cpt_door_last_track_raw: dict[str, int] = {}
        self._cpt_door_warn_after: dict[str, float] = {}
        self._speedbrake_idle_raw: dict[str, int] = {}
        self._speedbrake_armed: dict[str, bool] = {}
        self._speedbrake_cal: dict[str, dict[str, float | int | bool]] = {}
        self._speedbrake_smooth: dict[str, float] = {}
        self._speedbrake_raw_hist: dict[str, deque[int]] = {}
        self._speedbrake_raw_live: dict[str, int] = {}
        self._speedbrake_retract_raw: dict[str, int] = {}
        self._speedbrake_full_raw: dict[str, int] = {}
        self._speedbrake_learn_buf: dict[str, list[int]] = {}
        self._speedbrake_autocal_saved: set[str] = set()
        self._speedbrake_cal_missing_logged: bool = False
        from app.services.speed_brake_cal import load_cal

        self._speed_brake_cal_file = load_cal()
        self._flaps_smooth: dict[str, float] = {}
        self._flaps_cal_missing_logged: bool = False
        from app.services.flaps_cal import load_cal as load_flaps_cal

        self._flaps_cal_file = load_flaps_cal()
        self._cpt_door_last_log_pct: float = -999.0
        self._cpt_door_serial_at: float = 0.0
        self._cpt_door_integ_write_fail_logged: bool = False
        self._rmp_last_log_pct: dict[str, float] = {}
        self._rmp_mobi_guard_done: bool = False
        self._distributed_hub: DistributedMasterHub | None = None
        self._distributed_events: list[tuple] = []
        self._distributed_events_lock = threading.Lock()
        self._rmp_last_log_at: dict[str, float] = {}
        self._wxr_light_samples: dict[str, float] = {}
        self._wxr_light_active_key: str | None = None
        self._wxr_last_log_pct: float = -999.0
        self._last_tcas_msfs_sync = 0.0
        self._tcas_bl_log_pct: dict[str, float] = {}
        self._acp_bl_log_pct: dict[str, float] = {}
        self._acp_annu_diag_logged_at: dict[str, float] = {}
        self._acp_debug_req_logged_at: dict[str, float] = {}
        self._acp_debug_read_logged_at: dict[str, float] = {}
        self._acp_debug_write_logged_at: dict[str, float] = {}
        self._acp_gsx_missing_logged = False
        self._acp_last_valid_event_at: dict[str, float] = {}
        self._acp_stall_recovered_at: dict[str, float] = {}
        self._acp_last_signature: dict[str, tuple[str, str, float]] = {}
        self._acp_mux_channel_seen_at: dict[str, float] = {}
        self._acp_mux_last_seen: dict[str, int] = {}
        self._acp_mux_step_history: dict[str, list[int]] = {}
        self._acp_input_rearm_at: dict[str, float] = {}
        self._port_owner_force_retry_at: dict[str, float] = {}
        # Erkennt "flappende" Boards (Hardware/USB steckt in einer Reset-/
        # Bootloop-Schleife, siehe _note_disconnect_flap()) -- wiederholte
        # Disconnects binnen kurzer Zeit fuer DASSELBE Board bekommen eine
        # progressiv laengere Quarantaene statt es alle paar hundert ms
        # erneut zu versuchen. Verhindert, dass ein einzelnes kaputtes/
        # instabiles Board (z.B. wiederholt browende ACP-Platine) die App
        # ueber Minuten mit Reconnect-Versuchen belastet.
        self._disconnect_flap_count: dict[str, int] = {}
        self._disconnect_flap_window_start: dict[str, float] = {}
        self._tcas_startup_resync_due_at: dict[str, float] = {}
        self._tcas_startup_resync_attempts: dict[str, int] = {}
        self._tcas_light_samples: dict[str, float] = {}
        self._serial_lock = threading.Lock()
        self._serial_read_rr_index: int = 0
        self._sim_write_queue: deque[str] = deque()
        self._sim_write_pending: dict[str, SimWriteRequest] = {}
        self._sim_write_pending_keys: set[str] = set()
        self._last_sim_write_at: float = 0.0
        self._tcas_flush_boards: set[str] = set()
        self._tcas_bl_dirty = False
        self._cpt_door_bl_dirty = False
        self._wxr_bl_dirty = False
        self._tcas_power_reeval: set[str] = set()
        self._tcas_atc_fail_dirty = False
        self._tcas_cmd_queue: deque[
            tuple[str, object, str, str]
        ] = deque()
        self._tcas_serial_pending: deque[tuple[str, str | bytes]] = deque()
        self._tcas_serial_coalesce: dict[tuple[str, str], str | bytes] = {}
        self._tcas_serial_flush_boards: set[str] = set()
        self._tcas_lvars_subscribed = False
        self._acp_gsx_hotkeys = _load_acp_gsx_hotkeys()
        self._last_tcas_keepalive = 0.0
        self._tcas_last_sim_at = 0.0
        self._tcas_sim_queue: deque[
            tuple[str, object, str, str, float | None, bool]
        ] = deque()

    def reload_speed_brake_cal(self) -> None:
        from app.services.speed_brake_cal import cal_summary, load_cal

        self._speed_brake_cal_file = load_cal()
        self._speedbrake_raw_hist.clear()
        self._speedbrake_raw_live.clear()
        self._speedbrake_cal_missing_logged = False
        self.log_message.emit(
            f"SPEED-BRAKE: Kalibrierung — {cal_summary(self._speed_brake_cal_file)}",
            "ok",
        )

    def reload_flaps_cal(self) -> None:
        from app.services.flaps_cal import cal_summary, load_cal

        self._flaps_cal_file = load_cal()
        self._flaps_smooth.clear()
        self._flaps_cal_missing_logged = False
        self.log_message.emit(
            f"FLAPS: Kalibrierung — {cal_summary(self._flaps_cal_file)}",
            "ok",
        )

    def _reset_speedbrake_learn(self, arm_key: str) -> None:
        self._speedbrake_smooth.pop(arm_key, None)
        self._speedbrake_raw_hist.pop(arm_key, None)
        self._speedbrake_raw_live.pop(arm_key, None)

    def _filter_speedbrake_raw(self, arm_key: str, raw_sb: int) -> int | None:
        from app.services.hall_cal import filter_hall_raw

        hist = self._speedbrake_raw_hist.setdefault(arm_key, deque(maxlen=9))
        filtered = filter_hall_raw(hist, int(raw_sb))
        if filtered is not None:
            self._speedbrake_raw_live[arm_key] = int(filtered)
        return filtered

    def _speedbrake_deployed_sim(self, board_id: str) -> float | None:
        for key, val in self._speedbrake_smooth.items():
            if key.startswith(f"{board_id}:"):
                return float(val)
        return None

    def _dedicated_speedbrake_active(self) -> bool:
        for rt in self._runtimes.values():
            if rt.module_name != "SPEED-BRAKE":
                continue
            if not rt.hardware_ready:
                continue
            if rt.feltypaede_status_seen or int(getattr(rt, "speedbrake_pot_raw", -1)) >= 0:
                return True
        return False

    def _resolve_speedbrake_sim(
        self, raw_sb: int, arm_key: str
    ) -> tuple[float | None, str, int, int]:
        from app.services.speed_brake_cal import cal_is_valid, cal_summary, map_raw_to_sim

        if cal_is_valid(self._speed_brake_cal_file):
            cal = self._speed_brake_cal_file
            val = map_raw_to_sim(raw_sb, cal)
            return (
                val,
                "file",
                int(cal.get("raw_retract") or 0),
                int(cal.get("raw_full") or 0),
            )

        if not self._speedbrake_cal_missing_logged:
            self._speedbrake_cal_missing_logged = True
            self.log_message.emit(
                "SPEED-BRAKE: Keine gültige Kalibrierung — "
                "Panel Hub → Tab „Speed Brake Kal.“: RETRACT + FULL speichern. "
                f"({cal_summary(self._speed_brake_cal_file)})",
                "warn",
            )
        return None, "none", 0, 0

    def _resolve_flaps_sim(self, raw: int) -> tuple[float | None, str, int, int]:
        from app.services.flaps_cal import cal_is_valid, cal_summary, map_raw_to_sim

        if cal_is_valid(self._flaps_cal_file):
            cal = self._flaps_cal_file
            val = map_raw_to_sim(raw, cal)
            return (
                val,
                "file",
                int(cal.get("raw_up") or 0),
                int(cal.get("raw_full") or 0),
            )

        if not self._flaps_cal_missing_logged:
            self._flaps_cal_missing_logged = True
            self.log_message.emit(
                "FLAPS: Keine gültige Kalibrierung — "
                "Panel Hub → Tab „Flaps Kal.“: UP + FULL speichern. "
                f"({cal_summary(self._flaps_cal_file)})",
                "warn",
            )
        return None, "none", 0, 0

    def _write_flaps_lvar(self, stable: float, action: str) -> bool:
        action_norm = _normalized_action(action)
        target = _extract_write_lvar(action_norm)
        if not target:
            return False
        calc = (
            f"{stable:g} (>L:{target[2:]})"
            if target.startswith("L:")
            else f"{stable:g} (>{target})"
        )
        ok = _send_calc_action(self._sim_backend, calc)
        if not ok:
            ok = self._set_fenix_lvar(target, stable, fast=True)
        return ok

    def _run_tcas_sim_now(
        self,
        board_id: str,
        action,
        *,
        ok_label: str,
        fail_label: str,
        min_gap: float | None = None,
        sync_rotary_leds: bool = False,
    ) -> None:
        runtime = self._runtimes.get(board_id)
        gap_s = TCAS_SIM_MIN_GAP_SEC if min_gap is None else min_gap
        now = time.monotonic()
        if gap_s > 0:
            gap = now - self._tcas_last_sim_at
            if gap < gap_s:
                time.sleep(gap_s - gap)
        try:
            ok = bool(action())
        except Exception:
            ok = False
        self._tcas_last_sim_at = time.monotonic()
        if ok:
            if runtime is not None:
                runtime.tcas_display_burst_until = max(
                    runtime.tcas_display_burst_until,
                    time.monotonic() + 1.0,
                )
                if runtime.tcas_disp_override:
                    runtime.tcas_disp_override_until = max(
                        runtime.tcas_disp_override_until,
                        time.monotonic() + TCAS_DISPLAY_OVERRIDE_SEC,
                    )
                else:
                    runtime.tcas_display_dirty = True
                if sync_rotary_leds:
                    self._sync_tcas_sr_leds(board_id, force=True)
            self.log_message.emit(ok_label, "ok")
        else:
            self.log_message.emit(fail_label, "warn")

    def _queue_sim_write(
        self,
        key: str,
        action,
        *,
        ok_label: str,
        fail_label: str,
        min_gap: float = 0.0,
        delay: float = 0.0,
    ) -> None:
        request = SimWriteRequest(
            key=key,
            action=action,
            ok_label=ok_label,
            fail_label=fail_label,
            min_gap=min_gap,
            ready_at=time.monotonic() + max(0.0, delay),
        )
        self._sim_write_pending[key] = request
        if key not in self._sim_write_pending_keys:
            self._sim_write_pending_keys.add(key)
            self._sim_write_queue.append(key)

    def _drain_sim_write_queue(self, *, max_items: int = 12) -> None:
        processed = 0
        while self._sim_write_queue and processed < max_items:
            key = self._sim_write_queue.popleft()
            request = self._sim_write_pending.get(key)
            if request is None:
                self._sim_write_pending_keys.discard(key)
                continue
            now = time.monotonic()
            if request.ready_at > now:
                self._sim_write_queue.append(key)
                break
            if request.min_gap > 0:
                gap = now - self._last_sim_write_at
                if gap < request.min_gap:
                    request.ready_at = now + (request.min_gap - gap)
                    self._sim_write_queue.append(key)
                    break
            self._sim_write_pending_keys.discard(key)
            self._sim_write_pending.pop(key, None)
            try:
                ok = bool(request.action())
            except Exception:
                ok = False
            self._last_sim_write_at = time.monotonic()
            self.log_message.emit(
                request.ok_label if ok else request.fail_label,
                "ok" if ok else "warn",
            )
            processed += 1

    def _tcas_accept_button(
        self, runtime: BoardRuntime, resolved_name: str, pressed: bool
    ) -> bool:
        """Flanke + Entprellung — kein Repeat solange Taste latched (Release fehlt)."""
        if self._tcas_suppress_hardware_inputs_due_to_rmp():
            return False
        now = time.monotonic()
        if not pressed:
            runtime.tcas_button_latched[resolved_name] = False
            return False
        if runtime.tcas_button_latched.get(resolved_name):
            latched_at = runtime.tcas_button_latch_at.get(resolved_name, 0.0)
            if now - latched_at < TCAS_BUTTON_LATCH_TIMEOUT_SEC:
                return False
            runtime.tcas_button_latched[resolved_name] = False
        last = runtime.tcas_button_last_at.get(resolved_name, 0.0)
        if now - last < TCAS_BUTTON_DEBOUNCE_SEC:
            return False
        runtime.tcas_button_latched[resolved_name] = True
        runtime.tcas_button_latch_at[resolved_name] = now
        runtime.tcas_button_last_at[resolved_name] = now
        return True

    def _tcas_accept_clr(self, runtime: BoardRuntime, resolved_name: str) -> bool:
        """CLR — nur Entprellung, kein Latch (schnelle Wiederholung erlaubt)."""
        if self._tcas_suppress_hardware_inputs_due_to_rmp():
            return False
        now = time.monotonic()
        last = runtime.tcas_button_last_at.get(resolved_name, 0.0)
        if now - last < TCAS_CLR_DEBOUNCE_SEC:
            return False
        runtime.tcas_button_latched[resolved_name] = False
        runtime.tcas_button_last_at[resolved_name] = now
        return True

    def _tcas_accept_rotary(self, runtime: BoardRuntime, resolved_name: str) -> bool:
        if self._tcas_suppress_hardware_inputs_due_to_rmp():
            return False
        now = time.monotonic()
        last = runtime.tcas_button_last_at.get(resolved_name, 0.0)
        if now - last < TCAS_ROTARY_DEBOUNCE_SEC:
            return False
        runtime.tcas_button_last_at[resolved_name] = now
        return True

    def _tcas_accept_digit(self, runtime: BoardRuntime, resolved_name: str) -> bool:
        if self._tcas_suppress_hardware_inputs_due_to_rmp():
            return False
        now = time.monotonic()
        last = runtime.tcas_button_last_at.get(resolved_name, 0.0)
        if now - last < TCAS_DIGIT_DEBOUNCE_SEC:
            return False
        runtime.tcas_button_latched[resolved_name] = False
        runtime.tcas_button_last_at[resolved_name] = now
        return True

    def _note_pedestal_crosstalk_activity(self, board_id: str) -> None:
        """Panels sind eigenständig — kein Crosstalk-Tracking mehr."""
        return

    def _note_rmp_panel_activity(self, board_id: str | None = None) -> None:
        return

    def _tcas_suppress_hardware_inputs_due_to_rmp(self) -> bool:
        return False

    def _tcas_suppress_hardware_inputs(self) -> bool:
        """Panels sind unabhängig — Eingänge nie blockieren."""
        return False

    def _tcas_suppress_due_to_pedestal_crosstalk(self) -> bool:
        return False

    def _pedestal_other_panel_recently_active(
        self, exclude_board_id: str, within: float
    ) -> bool:
        return False

    def _suppress_panel_inputs_due_to_crosstalk(self, board_id: str) -> bool:
        """Panels kommunizieren getrennt — kein Input-Blocking zwischen Boards."""
        return False

    def _pedestal_ac_powered(self) -> bool:
        if not self._lvars:
            return False
        return _pedestal_ac_bus_powered(self._lvars)

    @staticmethod
    def _normalize_fw_version(label: str) -> str:
        text = (label or "").strip().lower()
        if text.startswith("v"):
            text = text[1:]
        if text.startswith("maq "):
            text = text[4:]
        return text.split(",")[0].split()[0].strip()

    def _warn_unexpected_panel_firmware(
        self, board_id: str, module_name: str, fw_label: str
    ) -> None:
        if _is_rmp_module(module_name):
            runtime = self._runtimes.get(board_id)
            if runtime and runtime.rmp_maq_mode:
                return
        expected = BRIDGE_EXPECTED_PANEL_FW.get(module_name)
        if not expected or not fw_label:
            return
        got = self._normalize_fw_version(fw_label)
        want = self._normalize_fw_version(expected)
        if got == want:
            return
        got_parts = got.split(".")
        want_parts = want.split(".")
        if got_parts and want_parts and got_parts[0] == want_parts[0]:
            return
        key = f"{board_id}:{module_name}:{got}"
        if key in self._fw_mismatch_logged:
            return
        self._fw_mismatch_logged.add(key)
        level = "warn"
        if _is_acp_module(module_name) and got == "1.1" and want == "2.1":
            # ACP v1.1 läuft teils stabil weiter; Hinweis ja, aber ohne Warn-Spam im Live-Dialog.
            level = "info"
        self.log_message.emit(
            f"{module_name}: Firmware v{fw_label} erkannt — Bridge erwartet v{expected}. "
            "Bitte Tab „Firmware Flashen“ → Pro Micro → Build (pro Board genau eine "
            "aktuelle Hex, alte Versionen überschreiben).",
            level,
        )

    def _pedestal_ac_power_off(self, board_id: str) -> None:
        runtime = self._runtimes.get(board_id)
        if not runtime or board_id not in self._serial_ports:
            return
        if runtime.module_name == "ATC-TCAS":
            runtime.tcas_ac_powered = False
            self._tcas_power_off_hardware(board_id)
            return
        if _is_rmp_module(runtime.module_name):
            self._power_off_panel_hardware(board_id)
            return
        if _is_acp_module(runtime.module_name):
            runtime.acp_bl_pwm_sent = 0
            runtime.acp_an_pwm_sent = 0
            runtime.acp_lighting_confirmed = False
            runtime.acp_last_light_pct = 0.0
            runtime.feltypaede_bl_pwm = 0
            runtime.feltypaede_an_pwm = 0
            for bit in list(runtime.led_bit_state):
                runtime.led_bit_state[bit] = 0
            self._acp_send_bl_an(board_id, 0, 0)
            self._send_sr_mask(0, board_id)
            self._blank_displays(board_id)
            return
        if runtime.module_name == "PED-WXR":
            runtime.wxr_light_last_pwm = 0
            runtime.wxr_lighting_confirmed = False
            runtime.wxr_blt_sr_enabled = False
            runtime.wxr_backlight_init_done = False
            for bit, _ in runtime.led_mappings:
                runtime.led_bit_state[bit] = 0
            self._wxr_send_panel_backlight(board_id, pwm=0)
            return
        if runtime.module_name == "CPT-DOOR":
            runtime.cpt_door_bl_pwm_sent = 0
            runtime.cpt_door_lighting_confirmed = False
            runtime.cpt_door_bl_hold_started_at = 0.0
            self._shutdown_cpt_door_panel(board_id)
            self._flush_serial(board_id)
            return
        if runtime.module_name == "Chrono":
            runtime.last_output_values[CHRONO_BACKLIGHT_DEVICE] = 0
            self._send_device_pwm(CHRONO_BACKLIGHT_DEVICE, 0, board_id)
            return
        if runtime.module_name == "Autobrake":
            runtime.last_output_values[AUTOBRAKE_BACKLIGHT_DEVICE] = 0
            runtime.last_output_values[AUTOBRAKE_ANNUNCIATOR_DEVICE] = 0
            self._send_device_pwm(AUTOBRAKE_BACKLIGHT_DEVICE, 0, board_id)
            self._send_device_pwm(AUTOBRAKE_ANNUNCIATOR_DEVICE, 0, board_id)
            return
        self._power_off_panel_hardware(board_id)

    def _pedestal_ac_power_on(self, board_id: str) -> None:
        runtime = self._runtimes.get(board_id)
        if not runtime or board_id not in self._serial_ports or runtime.disco_active:
            return
        now = time.monotonic()
        if runtime.module_name == "ATC-TCAS":
            runtime.tcas_ac_powered = True
            self._tcas_serial_write_immediate(board_id, b'{"panel_power":1}\n')
            runtime.tcas_bl_hold_logged = False
            self._prime_tcas_hardware(board_id)
            runtime.tcas_display_burst_until = max(
                runtime.tcas_display_burst_until, now + 0.85
            )
            return
        if _is_rmp_module(runtime.module_name):
            if runtime.rmp_power_on is False:
                runtime.rmp_power_on = True
            runtime.rmp_leds_synced = True
            runtime.rmp_backlight_init_done = False
            self._rmp_send_host_online(board_id, online=True)
            self._rmp_init_backlight(board_id)
            if self._lvars:
                self._rmp_ensure_max7219_brightness(board_id, force=True)
                runtime.last_display_text.clear()
                self._refresh_all_outputs(board_id)
                self._refresh_all_displays(board_id, force=True)
            return
        if _is_acp_module(runtime.module_name):
            if not runtime.acp_backlight_init_done:
                self._acp_init_backlight(board_id)
            else:
                self._acp_sync_backlight(board_id, force=True)
            self._refresh_all_leds(board_id, force=True)
            return
        if runtime.module_name == "PED-WXR":
            runtime.wxr_backlight_init_done = True
            if self._lvars and _tcas_ac_bus_powered(self._lvars):
                pct = self._wxr_resolve_light_percent(board_id)
                if pct is not None and pct > TCAS_BACKLIGHT_CONFIRM_MIN_PCT:
                    runtime.wxr_lighting_confirmed = True
                    runtime.wxr_lighting_seen = True
                self._wxr_sync_backlight(board_id, force=True)
            return
        if runtime.module_name == "CPT-DOOR":
            self._sync_cpt_door_outputs(board_id, force=True)
            return
        if runtime.module_name == "PED-ECAM-SW":
            if not self._ecam_startup_active(runtime, now):
                self._apply_ecam_default_lighting(board_id)
            return
        if runtime.module_name == "Chrono":
            self._chrono_sync_backlight(board_id, force=True)
            return
        if runtime.module_name == "Autobrake":
            self._autobrake_sync_backlight(board_id, force=True)
            return
        self._wake_panel_hardware(board_id)

    def _poll_pedestal_ac_power(self) -> None:
        if not self._lvars:
            return

        now = time.monotonic()
        powered = _tcas_ac_bus_powered(self._lvars)
        if self._pedestal_ac_debounce_value is None:
            self._pedestal_ac_debounce_value = powered
            self._pedestal_ac_debounce_at = now
        elif self._pedestal_ac_debounce_value != powered:
            self._pedestal_ac_debounce_value = powered
            self._pedestal_ac_debounce_at = now
            return
        elif now - self._pedestal_ac_debounce_at < PEDESTAL_AC_DEBOUNCE_SEC:
            return

        previous = self._pedestal_ac_power_state
        if previous is not None and previous == powered:
            return

        self._pedestal_ac_power_state = powered
        for board_id in list(self._serial_ports.keys()):
            if powered:
                self._pedestal_ac_backlight_on(board_id)
            else:
                self._pedestal_ac_backlight_off(board_id)

        if previous is not None:
            if powered:
                self.log_message.emit(
                    "Pedestal: EXT PWR / AC-Strom an — Backlight aktiv.",
                    "ok",
                )
            else:
                self.log_message.emit(
                    "Pedestal: EXT PWR / AC-Strom aus — nur Backlight aus.",
                    "info",
                )

    def _pedestal_ac_backlight_off(self, board_id: str) -> None:
        """Nur Helligkeit — Displays/Tasten/Encoder bleiben aktiv."""
        runtime = self._runtimes.get(board_id)
        if not runtime or board_id not in self._serial_ports:
            return
        if runtime.module_name == "ATC-TCAS":
            runtime.tcas_ac_powered = False
            self._apply_tcas_backlight(board_id, force=True)
            return
        if _is_rmp_module(runtime.module_name):
            self._rmp_send_panel_backlight(board_id, pwm=0, blt_on=False)
            runtime.rmp_bl_pwm_sent = 0
            runtime.rmp_blt_sr_enabled = False
            self._rmp_ensure_max7219_brightness(board_id, visible=False)
            return
        if _is_acp_module(runtime.module_name):
            runtime.feltypaede_bl_pwm = 0
            runtime.feltypaede_an_pwm = 0
            runtime.acp_bl_pwm_sent = 0
            runtime.acp_an_pwm_sent = 0
            self._acp_set_backlight_enable_bits(runtime, enabled=False)
            self._acp_send_bl_an(board_id, 0, 0)
            return
        if runtime.module_name == "PED-WXR":
            runtime.wxr_light_last_pwm = 0
            runtime.wxr_blt_sr_enabled = False
            runtime.wxr_last_light_pct = 0.0
            self._wxr_send_panel_backlight(board_id, pwm=0)
            return
        if runtime.module_name == "CPT-DOOR":
            runtime.cpt_door_bl_pwm_sent = 0
            port = self._serial_ports.get(board_id)
            if port:
                payload = build_cpt_door_command(led1=0, led2=0, bl=0)
                try:
                    port.write(payload.encode("utf-8"))
                except (serial.SerialException, OSError):
                    pass
            return

    def _pedestal_ac_backlight_on(self, board_id: str) -> None:
        """Backlight wiederherstellen — Panel-Logik unverändert."""
        self._pedestal_ac_power_on(board_id)

    def _tcas_schedule_clr_catchup(self, runtime: BoardRuntime) -> None:
        if not runtime.tcas_user_cleared:
            return
        runtime.tcas_clr_catchup_left = max(runtime.tcas_clr_catchup_left, 3)
        runtime.tcas_clr_catchup_next_at = time.monotonic() + 0.08

    def _tcas_tick_clr_catchup(self, now: float) -> None:
        if self._tcas_sim_queue:
            return
        lvar = self._tcas_lvar_client()
        if lvar is None:
            return
        from app.services.tcas_commands import fenix_xpdr_is_blank, execute_tcas_clr_catchup

        for runtime in self._runtimes.values():
            if runtime.module_name != "ATC-TCAS" or runtime.tcas_clr_catchup_left <= 0:
                continue
            if now < runtime.tcas_clr_catchup_next_at:
                continue
            if fenix_xpdr_is_blank(lvar):
                runtime.tcas_clr_catchup_left = 0
                runtime.tcas_user_cleared = False
                continue
            execute_tcas_clr_catchup(lvar, self._sim_backend, max_pulses=1)
            runtime.tcas_clr_catchup_left -= 1
            runtime.tcas_clr_catchup_next_at = now + 0.12

    def _tcas_tick_commit_sync(self, now: float) -> None:
        """Nach 4. Ziffer Fenix/MSFS nachziehen bis Squawk stimmt."""
        lvar = self._tcas_lvar_client()
        if lvar is None:
            return
        from app.services.tcas_commands import commit_fenix_squawk, fenix_squawk_matches
        from app.services.tcas_lvars import is_valid_xpdr_code

        for runtime in self._runtimes.values():
            if runtime.module_name != "ATC-TCAS":
                continue
            code = runtime.tcas_squawk_cache
            if not is_valid_xpdr_code(code):
                continue
            if now > runtime.tcas_commit_hold_until:
                continue
            if fenix_squawk_matches(lvar, int(code)):
                runtime.tcas_disp_override = None
                runtime.tcas_edit_char_count = -1
                runtime.tcas_commit_hold_until = 0.0
                continue
            runtime.tcas_commit_hold_until = max(
                runtime.tcas_commit_hold_until, now + 2.0
            )
            if now - runtime.tcas_commit_last_at < 0.45:
                continue
            runtime.tcas_commit_last_at = now
            commit_fenix_squawk(lvar, int(code))

    def _tcas_extend_edit_hold(self, runtime: BoardRuntime) -> None:
        now = time.monotonic()
        hold_until = now + TCAS_FENIX_EDIT_HOLD_SEC
        runtime.tcas_fenix_edit_until = max(runtime.tcas_fenix_edit_until, hold_until)
        if runtime.tcas_disp_override:
            runtime.tcas_disp_override_until = max(
                runtime.tcas_disp_override_until, hold_until
            )

    def _tcas_sync_display_from_fenix(
        self, board_id: str, *, force: bool = False
    ) -> bool:
        """Anzeige aus Fenix-LVars — während Eingabe nie auf weniger Ziffern zurückfallen."""
        runtime = self._runtimes.get(board_id)
        if not runtime or board_id not in self._serial_ports or not self._lvars:
            return False
        from app.services.tcas_lvars import (
            FENIX_XPDR_CHAR_LVAR,
            FENIX_XPDR_STBY_LVAR,
            format_fenix_xpdr_display,
        )
        from app.services.wasm_interface_service import WasmInterfaceService

        get = self._lvars.get_fast
        svc = WasmInterfaceService.instance()
        text: str | None = None
        char = 0
        stby = 0
        for _ in range(3):
            if svc.is_connected:
                svc.run_pump(settle_s=0.03)
            text = format_fenix_xpdr_display(get, max_age=0.0, allow_partial=True)
            char_raw = get(FENIX_XPDR_CHAR_LVAR, max_age=0.0)
            stby_raw = get(FENIX_XPDR_STBY_LVAR, max_age=0.0)
            char = int(char_raw) if char_raw is not None else 0
            stby = int(stby_raw) if stby_raw is not None else 0
            if text is not None:
                break
            time.sleep(0.03)
        if text is None:
            text = "    "
        now = time.monotonic()
        local_char = runtime.tcas_edit_char_count
        if not force and 0 < local_char < 4:
            return False
        if (
            not force
            and local_char > 0
            and now < runtime.tcas_fenix_edit_until
            and char < local_char
        ):
            return False
        if (
            not force
            and runtime.tcas_commit_hold_until > now
            and runtime.tcas_disp_override
        ):
            return False
        runtime.tcas_edit_char_count = char
        runtime.tcas_edit_stby = stby
        runtime.tcas_disp_override = text
        if char > 0:
            runtime.tcas_fenix_edit_until = now + TCAS_FENIX_EDIT_HOLD_SEC
            runtime.tcas_disp_override_until = runtime.tcas_fenix_edit_until
        else:
            runtime.tcas_fenix_edit_until = 0.0
            runtime.tcas_disp_override_until = now + TCAS_DISPLAY_OVERRIDE_SEC
            active = int(get("L:N_FREQ_XPDR_SELECTED", max_age=0.0) or 0)
            if active > 0 and active != 8000:
                runtime.tcas_squawk_cache = active
            elif stby > 0 and stby != 8000:
                runtime.tcas_squawk_cache = stby
            else:
                runtime.tcas_squawk_cache = None
            runtime.tcas_edit_char_count = -1
        runtime.tcas_display_burst_until = max(
            runtime.tcas_display_burst_until, now + 1.0
        )
        if runtime.last_display_text.get(0) != text:
            runtime.last_display_text.pop(0, None)
            self._send_display(0, text, board_id, force_log=True)
        return True

    def _tcas_maybe_sync_display(self, board_id: str) -> None:
        """Fenix-Anzeige übernehmen wenn LVars sich geändert haben — nie während lokaler Eingabe downgraden."""
        lvar = self._tcas_lvar_client()
        if lvar is None:
            return
        runtime = self._runtimes.get(board_id)
        if runtime is not None and self._tcas_user_editing(runtime):
            self._tcas_extend_edit_hold(runtime)
            return
        from app.services.tcas_commands import (
            FENIX_XPDR_ACTIVE_LVAR,
            FENIX_XPDR_CHAR_LVAR,
            FENIX_XPDR_STBY_LVAR,
        )
        from app.services.tcas_mf_writer import pump_fenix_settle

        before = (
            lvar.get_fast(FENIX_XPDR_CHAR_LVAR, max_age=0.0),
            lvar.get_fast(FENIX_XPDR_STBY_LVAR, max_age=0.0),
            lvar.get_fast(FENIX_XPDR_ACTIVE_LVAR, max_age=0.0),
        )
        pump_fenix_settle(rounds=2, settle_s=0.03)
        after = (
            lvar.get_fast(FENIX_XPDR_CHAR_LVAR, max_age=0.0),
            lvar.get_fast(FENIX_XPDR_STBY_LVAR, max_age=0.0),
            lvar.get_fast(FENIX_XPDR_ACTIVE_LVAR, max_age=0.0),
        )
        if after != before:
            self._tcas_sync_display_from_fenix(board_id)
        elif runtime is not None:
            self._tcas_extend_edit_hold(runtime)

    def _tcas_apply_fenix_display(self, board_id: str) -> None:
        self._tcas_sync_display_from_fenix(board_id)

    def _enqueue_tcas_sim(
        self,
        board_id: str,
        action,
        *,
        ok_label: str,
        fail_label: str,
        replace_clr: bool = False,
        min_gap: float | None = None,
        sync_rotary_leds: bool = False,
    ) -> None:
        del replace_clr
        self._tcas_sim_queue.append(
            (board_id, action, ok_label, fail_label, min_gap, sync_rotary_leds)
        )

    def _drain_tcas_sim_queue(self, *, max_items: int = 5) -> None:
        processed = 0
        while self._tcas_sim_queue and processed < max_items:
            board_id, action, ok_label, fail_label, min_gap, sync_rotary_leds = (
                self._tcas_sim_queue.popleft()
            )
            gap = min_gap if processed == 0 else 0.0
            self._run_tcas_sim_now(
                board_id,
                action,
                ok_label=ok_label,
                fail_label=fail_label,
                min_gap=gap,
                sync_rotary_leds=sync_rotary_leds,
            )
            processed += 1

    def _tcas_squawk_from_runtime(self, runtime: BoardRuntime) -> int | None:
        from app.services.tcas_lvars import is_valid_xpdr_code

        cached = runtime.tcas_squawk_cache
        if is_valid_xpdr_code(cached):
            return int(cached)
        last = (runtime.last_display_text.get(0) or "").strip()
        if last.isdigit() and is_valid_xpdr_code(int(last)):
            return int(last)
        return None

    def _tcas_read_edit_state(self, runtime: BoardRuntime) -> tuple[int, int, int]:
        if runtime.tcas_edit_char_count >= 0:
            active = runtime.tcas_squawk_cache or runtime.tcas_edit_stby or 0
            return runtime.tcas_edit_char_count, runtime.tcas_edit_stby, int(active)

        code = self._tcas_squawk_from_runtime(runtime)
        if self._tcas_user_editing(runtime) and code is not None:
            return 4, code, code

        if not self._lvars:
            if code is not None:
                return 4, code, code
            return 0, 0, 0

        get = self._lvars.get_fast
        from app.services.tcas_lvars import (
            FENIX_XPDR_ACTIVE_LVAR,
            FENIX_XPDR_CHAR_LVAR,
            FENIX_XPDR_STBY_LVAR,
            is_valid_xpdr_code,
        )

        char_raw = get(FENIX_XPDR_CHAR_LVAR, max_age=999.0)
        char = int(char_raw) if char_raw is not None else 0
        stby = int(get(FENIX_XPDR_STBY_LVAR, max_age=999.0) or 0)
        active = int(get(FENIX_XPDR_ACTIVE_LVAR, max_age=999.0) or 0)

        if 1 <= char <= 3 and self._tcas_user_editing(runtime):
            return char, stby, active

        if code is not None:
            return 4, code, code
        if is_valid_xpdr_code(active):
            return 4, active, active
        if is_valid_xpdr_code(stby):
            return 4, stby, stby
        return 0, 0, active

    def _tcas_push_optimistic_display(
        self,
        board_id: str,
        text: str,
        *,
        char_count: int,
        stby: int,
    ) -> None:
        runtime = self._runtimes.get(board_id)
        if not runtime or board_id not in self._serial_ports:
            return
        runtime.tcas_edit_char_count = char_count
        runtime.tcas_edit_stby = stby
        runtime.tcas_disp_override = text
        now = time.monotonic()
        runtime.tcas_disp_override_until = now + TCAS_DISPLAY_OVERRIDE_SEC
        if 0 < char_count < 4:
            runtime.tcas_fenix_edit_until = now + TCAS_FENIX_EDIT_HOLD_SEC
            runtime.tcas_disp_override_until = runtime.tcas_fenix_edit_until
        if char_count >= 4:
            runtime.tcas_edit_char_count = -1
            runtime.tcas_squawk_cache = int(stby)
            runtime.tcas_commit_hold_until = now + 15.0
            runtime.tcas_commit_last_at = 0.0
            runtime.tcas_fenix_edit_until = now + 8.0
            runtime.tcas_disp_override_until = runtime.tcas_fenix_edit_until
        elif char_count <= 0:
            runtime.tcas_squawk_cache = None
            runtime.tcas_commit_hold_until = 0.0
            runtime.tcas_user_cleared = True
            runtime.tcas_fenix_edit_until = now + TCAS_CLEARED_HOLD_SEC
            runtime.tcas_disp_override_until = now + TCAS_CLEARED_HOLD_SEC
        else:
            runtime.tcas_commit_hold_until = now + TCAS_DISPLAY_COMMIT_HOLD_SEC
        runtime.tcas_display_burst_until = max(
            runtime.tcas_display_burst_until,
            time.monotonic() + 1.2,
        )
        runtime.last_display_text.pop(0, None)
        self._send_display(0, text, board_id, force_log=True)

    def _tcas_display_digits(self, runtime: BoardRuntime) -> str:
        from app.services.tcas_lvars import squawk_digits_from_display

        text = runtime.tcas_disp_override or runtime.last_display_text.get(0) or ""
        digits = squawk_digits_from_display(text)
        if digits:
            return digits
        return squawk_digits_from_display(None, code=runtime.tcas_squawk_cache)

    def _tcas_optimistic_on_press(self, board_id: str, resolved_name: str) -> None:
        from app.services.tcas_commands import tcas_key_for_hardware
        from app.services.tcas_lvars import (
            tcas_optimistic_after_clr,
            tcas_optimistic_after_digit,
        )

        runtime = self._runtimes.get(board_id)
        if not runtime or runtime.module_name != "ATC-TCAS":
            return
        if resolved_name != "CLR":
            runtime.tcas_user_cleared = False
        char, stby, active = self._tcas_read_edit_state(runtime)
        display_digits = self._tcas_display_digits(runtime)
        if not display_digits and char >= 4:
            display_digits = f"{int(stby or active):04d}"
        if resolved_name == "CLR":
            text, char, stby = tcas_optimistic_after_clr(
                char_count=char,
                stby=stby,
                active=active,
                display_digits=display_digits,
            )
            if char <= 0:
                # Alle 4 Ziffern gelöscht -> Eingabe wieder freigeben.
                runtime.tcas_code_committed = False
        else:
            key = tcas_key_for_hardware(resolved_name)
            if not key or not key.startswith("DIGIT_"):
                return
            try:
                digit = int(key.split("_", 1)[1])
            except ValueError:
                return
            text, char, stby = tcas_optimistic_after_digit(
                char_count=char,
                stby=stby,
                active=active,
                digit=digit,
                display_digits=display_digits,
            )
        self._tcas_push_optimistic_display(
            board_id, text, char_count=char, stby=stby
        )

    def _tcas_user_editing(self, runtime: BoardRuntime) -> bool:
        now = time.monotonic()
        if runtime.tcas_fenix_edit_until > now:
            return True
        # Teil-Eingabe (1–3 Ziffern): nie von Fenix-Squawk überschreiben.
        if 0 < runtime.tcas_edit_char_count < 4:
            return True
        override = (runtime.tcas_disp_override or "").strip().replace(" ", "")
        if override and len(override) < 4 and override.isdigit():
            return True
        return bool(
            runtime.tcas_disp_override
            and now < runtime.tcas_disp_override_until
        )

    def _tcas_try_clear_override(self, runtime: BoardRuntime) -> None:
        if not runtime.tcas_disp_override or not self._lvars:
            return
        if time.monotonic() < runtime.tcas_commit_hold_until:
            return
        from app.services.tcas_lvars import FENIX_XPDR_CHAR_LVAR

        get = self._lvars.get_fast
        if runtime.tcas_edit_char_count >= 0:
            char_raw = get(FENIX_XPDR_CHAR_LVAR, max_age=0.35)
            if char_raw is not None and int(char_raw) != runtime.tcas_edit_char_count:
                if not (runtime.tcas_edit_char_count >= 4 and int(char_raw) >= 4):
                    return
        sim_text = (
            _format_tcas_display(
                self._lvars,
                max_age=0.0,
                simvars=self._simvars,
                squawk_cache=runtime,
            )
            or ""
        )
        if sim_text == runtime.tcas_disp_override:
            runtime.tcas_disp_override = None
            runtime.tcas_edit_char_count = -1
            runtime.tcas_commit_hold_until = 0.0

    def _resolve_tcas_boot_display(self, runtime: BoardRuntime) -> str:
        if not self._lvars:
            return "    "
        freq = _read_tcas_squawk(self._lvars, self._simvars, 999.0)
        if freq is not None and freq > 0 and freq != 8000:
            runtime.tcas_squawk_cache = int(freq)
            return f"{int(freq):04d}"[-4:]
        return self._resolve_tcas_display_text(runtime, max_age=999.0)

    def _tcas_serial_slot(self, payload: str | bytes) -> tuple[str, str] | None:
        text = (
            payload.decode("utf-8", errors="replace")
            if isinstance(payload, bytes)
            else payload
        )
        if '"device"' in text:
            match = re.search(r'"device"\s*:\s*"([^"]+)"', text)
            if match:
                return ("device", match.group(1))
        if '"sr"' in text:
            return ("sr", "")
        return None

    def _tcas_serial_write_immediate(
        self, board_id: str, payload: str | bytes
    ) -> None:
        # 2026-07-12: guarded_write_nowait() statt blockierendem port.write()
        # -- gleicher Grund wie bei _acp_serial_write()/_rmp_optimistic_
        # encoder_display() weiter oben: dieser Aufruf laeuft im gemeinsamen
        # Bridge-Haupt-Thread, der auch RMP/ACP fuer alle anderen Boards
        # bedient. Ein blockierender Write haelt bei langsamerem USB-Link
        # ALLE Boards auf, nicht nur TCAS -- passt zum gemeldeten Verdacht
        # "wenn ich am ACP was mache geht's zum TCAS" (beide haengen am
        # selben Haupt-Loop, nicht an einer echten Logik-Kopplung).
        port = self._serial_ports.get(board_id)
        if not port:
            return
        runtime = self._runtimes.get(board_id)
        data = payload.encode("utf-8") if isinstance(payload, str) else payload
        self._diag_serial_tx(board_id, data)
        with self._serial_lock:
            try:
                guarded_write_nowait(port, data)
            except (serial.SerialException, OSError, PermissionError) as exc:
                self._note_serial_write_failure(board_id, runtime, exc)

    def _tcas_serial_write(
        self, board_id: str, payload: str | bytes, *, flush: bool = False
    ) -> None:
        slot = self._tcas_serial_slot(payload)
        with self._serial_lock:
            if slot is not None:
                self._tcas_serial_coalesce[(board_id, f"{slot[0]}:{slot[1]}")] = payload
            else:
                self._tcas_serial_pending.append((board_id, payload))
            if flush:
                self._tcas_serial_flush_boards.add(board_id)

    def _drain_tcas_serial(self, *, max_writes: int = 3) -> None:
        written: set[str] = set()
        count = 0
        while count < max_writes:
            with self._serial_lock:
                if self._tcas_serial_coalesce:
                    key, payload = self._tcas_serial_coalesce.popitem()
                    board_id = key[0]
                elif self._tcas_serial_pending:
                    board_id, payload = self._tcas_serial_pending.popleft()
                else:
                    # Queue leer: fuer alle ueber flush=True angeforderten Boards den
                    # tatsaechlichen seriellen Sendepuffer durchspuelen (port.flush()),
                    # statt den Wunsch nur zu vermerken und zu verwerfen -- sonst kann
                    # ein angeforderter Flush beliebig lange im OS-Sendepuffer haengen
                    # bleiben, bevor er wirklich an das Board rausgeht.
                    flush_targets = set(self._tcas_serial_flush_boards)
                    self._tcas_serial_flush_boards.clear()
                    for flush_board_id in flush_targets:
                        flush_port = self._serial_ports.get(flush_board_id)
                        if flush_port is None:
                            continue
                        try:
                            guarded_flush(flush_port)
                        except (serial.SerialException, OSError, PermissionError):
                            pass
                    break
            port = self._serial_ports.get(board_id)
            if not port:
                count += 1
                continue
            data = payload.encode("utf-8") if isinstance(payload, str) else payload
            with self._serial_lock:
                try:
                    # 2026-07-12: siehe _tcas_serial_write_immediate() oben --
                    # guarded_write_nowait() statt blockierendem port.write(),
                    # gleicher Shared-Main-Thread-Grund.
                    guarded_write_nowait(port, data)
                    written.add(board_id)
                except (serial.SerialException, OSError, PermissionError):
                    pass
            count += 1
        else:
            with self._serial_lock:
                self._tcas_serial_flush_boards.clear()
            return

    def _flush_tcas_serial_pending(self) -> None:
        budget = 8 if self._tcas_display_burst_active() else 5
        self._drain_tcas_serial(max_writes=budget)

    def _poll_tcas_serial_keepalive(self, now: float) -> None:
        """HOST_LINK_TIMEOUT_MS=4000 — leises msfs-Ping statt REQ (REQ → sendReady → LED-Blink)."""
        if now - self._last_tcas_keepalive < 2.0:
            return
        self._last_tcas_keepalive = now
        flag = 1 if self._msfs_online() else 0
        for board_id, runtime in self._runtimes.items():
            if runtime.module_name != "ATC-TCAS" or board_id not in self._serial_ports:
                continue
            if runtime.tcas_maq_mode:
                continue
            self._tcas_serial_write_immediate(board_id, f'{{"msfs":{flag}}}\n')
            if (
                runtime.splash_cleared
                and not runtime.tcas_fw_settings_active
                and not self._tcas_user_editing(runtime)
                and self._lvars
            ):
                hb_key = f"tcas:disp-hb:{board_id}"
                if now - self._unmapped_log_at.get(hb_key, 0.0) >= 8.0:
                    self._unmapped_log_at[hb_key] = now
                    text = self._resolve_tcas_display_text(runtime, max_age=0.0)
                    compact = (text or "").strip().replace(" ", "")
                    if compact and not self._is_tcas_boot_garbage_display(compact):
                        runtime.last_display_text.pop(0, None)
                        self._send_display(0, text, board_id, force_log=True)
                        self._tcas_serial_write_immediate(
                            board_id, b'{"panel_power":1}\n'
                        )

    def _process_tcas_deferred(self, now: float) -> None:
        if self._tcas_bl_dirty:
            self._tcas_bl_dirty = False
            self._poll_tcas_integral_backlight()
        if self._tcas_atc_fail_dirty:
            self._tcas_atc_fail_dirty = False
            self._poll_tcas_atc_fail_leds()
        if self._tcas_power_reeval:
            self._tcas_power_reeval.clear()
            self._poll_pedestal_ac_power()

    def _try_connect_msfs(self, state: BridgeState, *, quiet: bool = False) -> str:
        """Connect to MSFS. Returns backend name or empty string on failure."""
        #region debug-point B:bridge-connect-msfs
        debug_event(
            "fenix.bridge.connect_msfs.enter",
            quiet=bool(quiet),
            running=bool(self._running),
            has_backend=bool(self._sim_backend is not None),
            wasm_push_ready=bool(getattr(self._sim_backend, "wasm_lvars_ready", False)),
        )
        try:
            if not quiet:
                self.log_message.emit("Verbinde mit MSFS (wasm_interface.py)…", "info")
            self._sim_backend = acquire_shared_sim_backend(self._settings)
            self._lvars = BackendLvarClient(self._sim_backend)
            self._hevents = BackendHeventClient(self._sim_backend)
            self._simvars = BackendSimVarClient(self._sim_backend)
        except Exception as exc:
            debug_event(
                "fenix.bridge.connect_msfs.error",
                quiet=bool(quiet),
                error=str(exc),
            )
            self._sim_backend = None
            self._lvars = None
            self._hevents = None
            self._simvars = None
            if not quiet:
                self.log_message.emit(f"MSFS nicht erreichbar: {exc}", "error")
                self.log_message.emit(
                    "Serial-Panels werden trotzdem geöffnet — HW <<< im Log sichtbar, "
                    "Sim >>> sobald MSFS läuft.",
                    "warn",
                )
            state.msfs_connected = False
            return ""

        state.msfs_connected = True
        backend_name = getattr(self._sim_backend, "name", "unknown")
        debug_event(
            "fenix.bridge.connect_msfs.ok",
            quiet=bool(quiet),
            backend=str(backend_name),
            wasm_push_ready=bool(getattr(self._sim_backend, "wasm_lvars_ready", False)),
        )
        self.log_message.emit(f"MSFS/Fenix verbunden ({backend_name}).", "ok")
        has_ecam_panel = any(
            rt.module_name == "PED-ECAM-SW" for rt in self._runtimes.values()
        )
        if has_ecam_panel:
            route = ""
            if self._sim_backend is not None:
                route = getattr(self._sim_backend, "lvar_route", "")
            wasm_ok = (
                backend_name == "mobiflight_push"
                or self._fenix_wasm_live()
            )
            level = "ok" if wasm_ok else "warn"
            self.log_message.emit(
                f"PED-ECAM-SW: Sim-Weg = {route or backend_name} "
                f"(Fenix-LVars).",
                level,
            )
            if wasm_ok:
                self.log_message.emit(
                    "PED-ECAM-SW: Tasten/Pots → wasm_interface.py → MobiFlight-WASM.",
                    "info",
                )
            else:
                self.log_message.emit(
                    "PED-ECAM-SW: wasm_interface.py nicht verbunden — "
                    "MSFS starten (mobiflight-event-module).",
                    "warn",
                )
        if backend_name == "simconnect" and any(
            rt.module_name == "ATC-TCAS" for rt in self._runtimes.values()
        ):
            self.log_message.emit(
                "ATC-TCAS: SimConnect-Fallback — in Einstellungen "
                "„WASM (wasm_interface.py)“ wählen.",
                "warn",
            )
        if any(rt.module_name == "ATC-TCAS" for rt in self._runtimes.values()):
            self._subscribe_tcas_sim_lvars()
            self._log_atc_sim_status(backend_name)
        self._setup_output_lvar_push()
        self._setup_acp_annu_output_push()
        self._retry_ecam_switch_init()
        #endregion
        return backend_name

    def _retry_ecam_switch_init(self) -> None:
        """Rotary-Positionen erneut, wenn WASM erst nach Panel-Connect live wird."""
        if not self._lvars:
            return
        for board_id, runtime in self._runtimes.items():
            if runtime.module_name != "PED-ECAM-SW":
                continue
            if board_id not in self._serial_ports or not runtime.feltypaede_idle_learned:
                continue
            mask = int(runtime.feltypaede_idle_mask or runtime.feltypaede_input_state or 0)
            self._init_ecam_switch_positions(board_id, mask)

    def _log_atc_sim_status(self, backend_name: str) -> None:
        from app.services.wasm_interface_service import WasmInterfaceService

        iface_ok = WasmInterfaceService.instance().is_connected
        if iface_ok or backend_name == "mobiflight_push":
            self.log_message.emit(
                "ATC-TCAS: wasm_interface.py aktiv — Tasten/Display → MobiFlight-WASM.",
                "ok",
            )
            return
        self.log_message.emit(
            "ATC-TCAS: wasm_interface.py nicht verbunden — MSFS starten, "
            "mobiflight-event-module im Community-Ordner prüfen.",
            "error",
        )

    def queue_attach(
        self,
        boards: list[PcbBoard],
        mappings: dict[str, ProjectConfig],
    ) -> None:
        self._mappings.update(mappings)
        ordered = _bridge_connect_order(list(boards))
        with self._attach_lock:
            for board in ordered:
                if board.id in self._serial_ports:
                    continue
                if self._skip_local_usb_connect(board.module_name):
                    continue
                if any(pending_board.id == board.id for pending_board, _ in self._pending_attach):
                    continue
                mapping = self._mapping_for_board(board)
                self._pending_attach.append((board, mapping))

    def _mapping_for_board(self, board: PcbBoard) -> ProjectConfig | None:
        mapping = self._mappings.get(board.module_name)
        if mapping is not None:
            return mapping
        from app.services.serial_devices import canonical_module_name

        canonical = canonical_module_name(board.module_name)
        if canonical and canonical != board.module_name:
            return self._mappings.get(canonical)
        return None

    def pending_attach_board_ids(self) -> frozenset[str]:
        with self._attach_lock:
            ids = {board.id for board, _ in self._pending_attach}
        if self._startup_claim_until and time.monotonic() < self._startup_claim_until:
            ids |= set(self._startup_claimed_ids)
        return frozenset(ids)

    def _requeue_board_attach(self, board: PcbBoard, *, delay_s: float) -> None:
        mapping = self._mapping_for_board(board)
        with self._attach_lock:
            if not any(pending_board.id == board.id for pending_board, _ in self._pending_attach):
                self._pending_attach.insert(0, (board, mapping))
        self._attach_stagger_until = time.monotonic() + max(0.05, delay_s)

    def _blocked_access_with_stale_lock_recovery(
        self,
        runtime_board_id: str,
        runtime: BoardRuntime,
        port_name: str,
    ) -> ComPortAccessInfo | None:
        # Eigenes Ownership (vor Open gesetzt) ist KEIN Busy — sonst OHP/COM
        # „kurz belegt“-Schleife, während acquire_port_ownership schon hält.
        ohp = runtime.module_name in OHP_BRIDGE_MODULES
        blocked = com_port_attach_blocked(
            port_name,
            allow_owner="fenix_bridge",
            ignore_access_cache=ohp,
        )
        if blocked is None:
            return None
        if blocked.status != "busy_internal":
            # OHP: veralteter busy_external-Cache oft falsch nach Pico-Flash.
            if ohp and blocked.status == "busy_external":
                invalidate_com_port_access_cache(port_name)
                return None
            return blocked
        if runtime_board_id in self._serial_ports:
            return blocked
        owner = current_port_owner(port_name)
        live = live_port_module(port_name)
        msg = (blocked.message or "").lower()
        # Nur eigene Selbstblockade/Quarantäne — nie fremde Flash-/Diag-Locks.
        self_lock = (
            owner in {"", "fenix_bridge"}
            or live == runtime.module_name
            or "von fenix_bridge" in msg
            or "von fenix bridge" in msg
            or "freigegeben" in msg
            or "gehalten" in msg
        )
        if self_lock:
            # Quarantäne/Ghost-Live weg, Ownership für den kommenden Open neu setzen.
            clear_stale_fenix_port_locks(port_name)
            acquire_port_ownership(port_name, "fenix_bridge", force=True)
            invalidate_com_port_access_cache(port_name)
            blocked = com_port_attach_blocked(
                port_name,
                allow_owner="fenix_bridge",
                ignore_access_cache=True,
            )
            if blocked is None:
                return None
            if blocked.status == "busy_internal":
                fresh = (blocked.message or "").lower()
                if (
                    "von fenix_bridge" in fresh
                    or "von fenix bridge" in fresh
                    or "freigegeben" in fresh
                    or "gehalten" in fresh
                ):
                    return None
                return blocked
            if ohp and blocked.status == "busy_external":
                return None
            return None
        return blocked

    def _force_release_orphaned_com_port(self, port_name: str) -> bool:
        """Schließt Handles auf port_name, die nicht (mehr) einem Runtime gehören.

        Tritt auf, wenn Open ok war, Probe/Handshake aber Exception war und der
        Port nicht in ``_serial_ports`` landete — Windows meldet dann dauerhaft
        Zugriff verweigert (beobachtet: ATC-TCAS/COM53).
        """
        import gc

        want = (port_name or "").strip().upper()
        if not want:
            return False
        for _board_id, handle in list(self._serial_ports.items()):
            live = (getattr(handle, "port", None) or "").strip().upper()
            if live == want:
                # Eintrag existiert — kein Orphan (anderes Board hält den Port legal).
                return False
        freed = False
        # Geleakte pyserial-Objekte im Prozess finden (nicht in _serial_ports).
        try:
            for obj in gc.get_objects():
                try:
                    if serial is None or not isinstance(obj, serial.Serial):
                        continue
                    live = (getattr(obj, "port", None) or "").strip().upper()
                    if live != want or not getattr(obj, "is_open", False):
                        continue
                    safe_close_serial(obj)
                    freed = True
                except Exception:
                    continue
        except Exception:
            pass
        try:
            clear_live_port_module(port_name)
        except Exception:
            pass
        try:
            clear_stale_fenix_port_locks(port_name)
        except Exception:
            pass
        try:
            invalidate_com_port_access_cache(port_name)
        except Exception:
            pass
        # Nur True wenn wir wirklich geschlossen haben — Cache „available“
        # allein erzeugt sonst Ghost-OK-Spam ohne freien Port.
        return freed

    def _handle_com_port_busy(
        self,
        board: PcbBoard,
        runtime_board_id: str,
        runtime: BoardRuntime,
        port_name: str,
        access: ComPortAccessInfo,
        *,
        retry_s: float | None = None,
    ) -> None:
        delay = _PORT_BUSY_RETRY_SECONDS if retry_s is None else retry_s
        # ACP/WXR/TCAS: schneller Erst-Retry nur wenn Port NICHT in Quarantäne.
        # RMP nutzt den normalen 3s-Takt — alle vier teilen dieselbe
        # Quarantäne-Logik (kein Verlängern, Delay = Restzeit).
        fast_retry_module = (
            _is_acp_module(runtime.module_name)
            or runtime.module_name in {"PED-WXR", "ATC-TCAS"}
        )
        if (
            retry_s is None
            and fast_retry_module
        ):
            delay = (
                _TCAS_BUSY_RETRY_SECONDS
                if runtime.module_name == "ATC-TCAS"
                else _ACP_WXR_BUSY_RETRY_SECONDS
            )
        if retry_s is None and runtime.module_name == "Hyd Fuel":
            # Pico/Hyd-Fuel kurz nach (Re-)Enumerierung schneller erneut versuchen.
            delay = _HYD_FUEL_ATTACH_RETRY_SECONDS
        # Backoff bei dauerhaft blockiertem Port (z.B. fremder Prozess hält COM
        # offen): ohne das wird bei einem hartnäckigen Fall alle 80ms erneut
        # sondiert (serial.Serial().open()) — über Minuten tausende native
        # Open-Versuche, was auf Windows/CPython 3.12 vereinzelt zu einem
        # Speicherzugriffsfehler (0xC0000005) führen kann. Escalation basiert
        # auf ECHTER verstrichener Zeit seit dem ERSTEN Busy (nicht auf einer
        # Streak-Schätzung!) und erst nach einer großzügigen Schonfrist von
        # 10s — normale USB-(Re-)Enumerierung braucht oft 1-3s, das darf NICHT
        # als "dauerhaft blockiert" missinterpretiert werden (siehe Vorfall:
        # ACP-FO/TCAS wurden faelschlich für 30s gesperrt, obwohl sie normal
        # verbunden hätten).
        streak_key = f"{runtime_board_id}:{port_name}"
        now_mono = time.monotonic()
        first_busy_at = self._port_busy_since.get(streak_key)
        if first_busy_at is None:
            first_busy_at = now_mono
            self._port_busy_since[streak_key] = first_busy_at
        busy_duration = now_mono - first_busy_at
        # Quarantäne nur EINMAL setzen. Erneut aufrufen bei jedem Retry hat die
        # RMPs (links/rechts) in einer Endlosschleife „wird gerade freigegeben /
        # neu starten“ gehalten — jede Verlängerung um 3s verhinderte den Attach.
        detail_l = (access.message or "").lower()
        self_blocked = (
            "fenix_bridge" in detail_l
            or "fenix bridge" in detail_l
            or "freigegeben" in detail_l
        )
        if self_blocked and runtime_board_id not in self._serial_ports:
            clear_stale_fenix_port_locks(port_name)
            # Ein ruhiger Retry — kein 0.4s-Sturm (der hat alle Panels blockiert).
            delay = 1.5 if runtime.module_name != "Hyd Fuel" else 0.08
            self._port_busy_since.pop(streak_key, None)
        else:
            remaining_q = com_port_quarantine_remaining_s(port_name)
            if remaining_q > 0.05:
                delay = max(delay, remaining_q + 0.1)
            elif access.status == "busy_external":
                # Nur warten — KEIN mark_com_port_externally_busy (Quarantäne-Loop).
                delay = max(delay, 1.5)
            if access.status == "busy_external" and busy_duration >= 3.0:
                # Ghost-Busy: Cache sagt belegt, Port ist oft schon frei (RMP-FO/COM5).
                invalidate_com_port_access_cache(port_name)
                clear_stale_fenix_port_locks(port_name)
                delay = 0.35 if _is_rmp_module(runtime.module_name) else delay
            if access.status == "busy_external" and busy_duration >= 10.0:
                delay = min(8.0, max(delay, 2.0))

        warn_key = f"port-busy:{runtime_board_id}:{port_name}"
        now = time.monotonic()
        if now - self._unmapped_log_at.get(warn_key, 0.0) >= 5.0:
            self._unmapped_log_at[warn_key] = now
            detail = access.message or (
                f"{port_name}: COM-Port belegt — andere App schließen."
            )
            if "Zugriff verweigert" in detail or "kurz belegt" in detail_l:
                detail = f"{port_name}: kurz belegt"
            if "freigegeben" in detail or "fenix_bridge" in detail_l:
                detail = f"{port_name}: verbindet…"
            delay_txt = f"{delay:.1f}" if delay < 1.0 else f"{delay:.0f}"
            self.log_message.emit(
                f"{runtime.module_name}: {detail} — erneuter Versuch in {delay_txt} s.",
                "info",
            )
        # Ghost-Handle: nur wenn wirklich ein geleakter pyserial-Handle geschlossen
        # wurde (nicht bei bloßem Cache-Clear — sonst False-Positive-Loop).
        ghost_key = f"ghost-free:{runtime_board_id}:{port_name}"
        if busy_duration >= 10.0 and now - self._unmapped_log_at.get(ghost_key, 0.0) >= 20.0:
            freed = self._force_release_orphaned_com_port(port_name)
            self._unmapped_log_at[ghost_key] = now
            if freed:
                self._port_busy_since.pop(streak_key, None)
                invalidate_com_port_access_cache(port_name)
                clear_stale_fenix_port_locks(port_name)
                delay = 0.5
                self.log_message.emit(
                    f"{runtime.module_name}: {port_name} Ghost-Handle freigegeben — verbinde neu…",
                    "ok",
                )
        # Nach sehr langer, ununterbrochener Busy-Phase (>45s) ist das kein
        # normales USB-Enumerierungs-Timing mehr — deutlicher Hinweis statt
        # endlos wiederholter "info"-Meldungen, die wie ein normaler Zustand
        # wirken, obwohl es sehr wahrscheinlich Kabel/Hub/Treiber betrifft.
        if busy_duration >= 45.0:
            hw_hint_key = f"port-busy-hw-hint:{runtime_board_id}:{port_name}"
            if now - self._unmapped_log_at.get(hw_hint_key, 0.0) >= 30.0:
                self._unmapped_log_at[hw_hint_key] = now
                self.log_message.emit(
                    f"{runtime.module_name}: {port_name} seit über "
                    f"{int(busy_duration)}s ununterbrochen belegt/getrennt — das ist "
                    "KEIN normales Timing mehr. Vermutlich USB-Kabel/Hub/Treiber-"
                    "Problem an diesem Port: anderen USB-Port/Hub/Kabel probieren.",
                    "warn",
                )
        mapping = self._mapping_for_board(board)
        self._rotate_pending_board(board, mapping, delay_s=delay)
        # Hyd beim Attach nicht ständig offline toggeln (UI-Flicker).
        if runtime.module_name != "Hyd Fuel":
            self.pcb_active_changed.emit(runtime_board_id, False)

    def _rotate_pending_board(
        self,
        board: PcbBoard,
        mapping: ProjectConfig | None,
        *,
        delay_s: float,
    ) -> None:
        """Fehlgeschlagenes Panel ans Queue-Ende — blockiert nicht ACP/TCAS/CPT-DOOR."""
        if mapping is None:
            mapping = self._mapping_for_board(board)
        with self._attach_lock:
            self._pending_attach = [
                (pending_board, pending_mapping)
                for pending_board, pending_mapping in self._pending_attach
                if pending_board.id != board.id
            ]
            if mapping is not None:
                self._pending_attach.append((board, mapping))
        self._attach_stagger_until = time.monotonic() + max(0.05, delay_s)

    def _pop_pending_board(self, board_id: str) -> None:
        with self._attach_lock:
            if self._pending_attach and self._pending_attach[0][0].id == board_id:
                self._pending_attach.pop(0)

    def _process_pending_attachments(self) -> None:
        now = time.monotonic()
        if now < self._attach_stagger_until:
            return
        # Während Hub-Freeze keine neuen Opens (DTR) — sonst Folge-Resets.
        if now < float(getattr(self, "_serial_hub_freeze_until", 0.0) or 0.0):
            return
        with self._attach_lock:
            batch = list(self._pending_attach)
        if not batch:
            return

        # Hyd Fuel darf Attach nicht exklusiv blockieren:
        # wenn COM4 belegt/fällt, müssen ACP/TCAS/WXR trotzdem verbinden können.
        batch.sort(key=lambda item: 1 if item[0].module_name == "Hyd Fuel" else 0)

        any_connected = False
        any_failed = False
        failed_module_name = ""
        hyd_failed = False
        attempts_this_tick = 0
        for board, mapping in batch:
            # Max. 1 Open pro Tick — verhindert DTR-Sturm am USB-Hub.
            if attempts_this_tick >= 1:
                break
            attempts_this_tick += 1
            if self._skip_local_usb_connect(board.module_name):
                self._pop_pending_board(board.id)
                continue
            if board.id in self._serial_ports:
                self._pop_pending_board(board.id)
                continue
            if mapping is None:
                mapping = self._mapping_for_board(board)
            if mapping is None:
                self.log_message.emit(
                    f"{board.name}: Kein Mapping für „{board.module_name}“.",
                    "error",
                )
                self._pop_pending_board(board.id)
                continue
            if board.id not in self._runtimes:
                self._runtimes[board.id] = BoardRuntime.create(board, mapping)
            if board not in self._boards:
                self._boards.append(board)
            self._connect_single_board(board, hot=True)
            if board.id in self._serial_ports:
                self._pop_pending_board(board.id)
                self._after_panels_attached(single_board_id=board.id)
                any_connected = True
            else:
                any_failed = True
                failed_module_name = board.module_name
                if board.module_name == "Hyd Fuel":
                    hyd_failed = True

        with self._attach_lock:
            still_pending = bool(self._pending_attach)
        if still_pending:
            # Nach erfolgreichem Attach schnell weiter (snappy online/active).
            if any_connected:
                retry_delay = 1.5
            else:
                # Bei Fehlern weiterhin drosseln, aber Hyd Fuel bevorzugen.
                retry_delay = _MISSING_PORT_ATTACH_DELAY if any_failed else _ATTACH_STAGGER_SECONDS
            if any_failed and (hyd_failed or failed_module_name == "Hyd Fuel"):
                retry_delay = _HYD_FUEL_ATTACH_RETRY_SECONDS
            self._attach_stagger_until = max(
                self._attach_stagger_until, now + retry_delay
            )
            return
        if any_connected:
            self.sync_pcb_active_flags()
            if self._lvars:
                for board_id in list(self._serial_ports.keys()):
                    runtime = self._runtimes.get(board_id)
                    if runtime is None:
                        continue
                    if _is_rmp_module(runtime.module_name) and runtime.rmp_leds_synced:
                        self._refresh_all_outputs(board_id)
                    elif _is_acp_module(runtime.module_name) or runtime.module_name == "PED-WXR":
                        self._refresh_all_leds(board_id, force=True)
                    elif runtime.module_name == "Hyd Fuel":
                        self._refresh_all_outputs(board_id)

    def sync_pcb_active_flags(self) -> None:
        #region debug-point B:fenix-worker-sync-active
        board_ids = list(self._runtimes.keys())
        debug_event(
            "fenix.worker.sync_active.enter",
            board_count=int(len(board_ids)),
        )
        try:
            for board_id in board_ids:
                # Nur tatsächlich verbundene Boards als aktiv markieren.
                # Bootloader-/nicht-angeschlossene Boards bleiben inaktiv,
                # damit die UI sie nicht fälschlicherweise als „online" zeigt.
                is_active = board_id in self._serial_ports
                debug_event(
                    "fenix.worker.sync_active.emit",
                    board_id=str(board_id),
                    active=bool(is_active),
                )
                self.pcb_active_changed.emit(board_id, is_active)
        finally:
            debug_event(
                "fenix.worker.sync_active.exit",
                board_count=int(len(board_ids)),
            )
        #endregion

    def _after_panels_attached(self, *, single_board_id: str | None = None) -> None:
        now = time.monotonic()
        with self._attach_lock:
            attach_pending = bool(self._pending_attach)
        # ACP/WXR/… verbinden nachträglich — I_ASP_*-Subscribe sonst fehlt (nur RMP-LVars).
        self._lvar_push_setup_pending = True
        if not attach_pending:
            if now - self._lvar_push_setup_at >= 0.35:
                self._lvar_push_setup_at = now
                self._setup_output_lvar_push()
                self._lvar_push_setup_pending = False
        board_ids = (
            [single_board_id]
            if single_board_id
            else [
                board_id
                for board_id, runtime in self._runtimes.items()
            ]
        )
        for board_id in board_ids:
            runtime = self._runtimes.get(board_id)
            if runtime is None:
                continue
            is_active = board_id in self._serial_ports
            self.pcb_active_changed.emit(board_id, is_active)
            if not is_active:
                continue
            if _is_rmp_module(runtime.module_name):
                if not runtime.rmp_backlight_init_done:
                    self._rmp_init_backlight(board_id)
                else:
                    self._rmp_ensure_max7219_brightness(board_id)
                    self._rmp_sync_backlight(board_id, force=True)
                if self._lvars:
                    self._rmp_send_host_online(board_id, online=True)
                    # Feltypaede-Desktop braucht denselben Display-Refresh wie MAQ.
                    self._refresh_all_displays(board_id)
                    if runtime.rmp_leds_synced:
                        self._refresh_all_leds(board_id, force=True)
            elif _is_acp_module(runtime.module_name):
                if not runtime.acp_backlight_init_done:
                    self._acp_init_backlight(board_id)
                else:
                    self._acp_sync_backlight(board_id, force=True)
                if self._lvars:
                    self._refresh_all_leds(board_id, force=True)
            elif runtime.module_name == "PED-WXR":
                if not runtime.wxr_backlight_init_done:
                    self._wxr_init_backlight(board_id)
                else:
                    self._wxr_sync_backlight(board_id)
                if self._lvars:
                    self._refresh_all_leds(board_id, force=True)
        self._emit_runtime_state()

    def resync_rmp_displays(self) -> None:
        """RMP Backlight + MAX7219 nach WASM-/Bridge-Reconnect."""
        if not self._running:
            return
        for board_id in self._rmp_board_ids():
            runtime = self._runtimes.get(board_id)
            if not runtime or not runtime.hardware_ready:
                continue
            runtime.rmp_backlight_init_done = False
            self._rmp_init_backlight(board_id)
            self._rmp_ensure_max7219_brightness(board_id)
            if not self._lvars:
                continue
            runtime.last_display_text.clear()
            runtime.rmp_display_resync_base_at = time.monotonic()
            runtime.rmp_display_resync_phase = 0
            runtime.rmp_display_resync_at = 0.0
            runtime.rmp_display_resync_done = False
            self._rmp_send_host_online(board_id, online=True)
            self._refresh_all_displays(board_id, force=True)
            self._rmp_refresh_annunciator_leds(board_id, force=True)

    def _emit_runtime_state(self) -> None:
        if not self._running:
            return
        # Debounce: max 1 emit per 50 ms for near-realtime UI feedback.
        now = time.monotonic()
        if now - getattr(self, "_last_runtime_state_at", 0.0) < 0.05:
            return
        self._last_runtime_state_at = now

        input_count = sum(len(rt.mapping.inputs) for rt in self._runtimes.values())
        output_count = sum(len(rt.mapping.outputs) for rt in self._runtimes.values())
        port_count = len(self._serial_ports)
        state = BridgeState(
            running=True,
            msfs_connected=bool(self._lvars is not None),
        )
        if port_count == 0 and (
            self._settings.distributed_master_enabled
            and self._settings.distributed_remote_modules
        ):
            state.message = (
                "Warte auf Panel-Agent — "
                + ", ".join(self._settings.distributed_remote_modules)
            )
        else:
            online_labels: list[str] = []
            for board_id, port in self._serial_ports.items():
                runtime = self._runtimes.get(board_id)
                if runtime is None:
                    continue
                port_name = str(getattr(port, "port", "") or "")
                label = runtime.module_name
                if port_name:
                    label = f"{label}@{port_name}"
                online_labels.append(label)
            suffix = f" [{', '.join(online_labels)}]" if online_labels else ""
            state.message = (
                f"Aktiv — {port_count} PCB(s){suffix}, "
                f"{input_count} Inputs, {output_count} Outputs"
            )
        # Only emit if message changed or first time
        prev_msg = getattr(self, "_last_runtime_state_msg", None)
        if state.message == prev_msg and state.msfs_connected == getattr(self, "_last_runtime_state_msfs", None):
            return
        self._last_runtime_state_msg = state.message
        self._last_runtime_state_msfs = state.msfs_connected
        self.state_changed.emit(state)

    def _bootstrap_panel_handshake(self, board_id: str, port) -> None:
        """IDENT/ready direkt nach COM-Open — nicht auf Poll warten."""
        runtime = self._runtimes.get(board_id)
        if not runtime or runtime.hardware_ready:
            return
        module = runtime.module_name
        try:
            # Pico/Hyd Fuel braucht nach COM-Open teils deutlich länger bis READY/IDENT.
            timeout = (
                1.2
                if module in OHP_BRIDGE_MODULES
                else 0.35
                if _is_rmp_module(module)
                else 0.25
            )
            deadline = time.monotonic() + timeout
            rmp_ver_sent = False
            while time.monotonic() < deadline and not runtime.hardware_ready:
                waiting = guarded_in_waiting(port)
                if waiting <= 0:
                    if _is_acp_module(module):
                        port.write(b"REQ;\nVER;\nSTATE:01;\n")
                    elif _is_rmp_module(module):
                        # VER nur einmal — wiederholtes VER zeigt 5 s Firmware-Text
                        # auf dem RMP-Display und blockiert den Encoder.
                        if not rmp_ver_sent:
                            port.write(b"REQ;\nVER;\nSTATE:01;\n")
                            rmp_ver_sent = True
                        else:
                            port.write(b"REQ;\n")
                    elif module == "PED-WXR":
                        port.write(b'{"probe":1}\n')
                        port.write(b"REQ;\n")
                    elif module in OHP_BRIDGE_MODULES:
                        port.write(b'{"probe":1}\n')
                        port.write(b"REQ;\nVER;\n")
                    else:
                        port.write(b"REQ;\nVER;\n")
                    time.sleep(0.012)
                    waiting = guarded_in_waiting(port)
                if waiting > 0:
                    chunk = port.read(waiting).decode("utf-8", errors="replace")
                    for line in chunk.splitlines():
                        stripped = line.strip()
                        if stripped:
                            self._handle_input_line(stripped, board_id)
                else:
                    time.sleep(0.008)
            if module in OHP_BRIDGE_MODULES and not runtime.hardware_ready:
                self.log_message.emit(
                    f"{module}: kein READY/IDENT direkt nach Connect — "
                    "warte auf Panel-Status (REQ/Poll aktiv).",
                    "warn",
                )
        except (serial.SerialException, OSError, AttributeError):
            pass

    def _post_connect_panel(
        self,
        board: PcbBoard,
        runtime: BoardRuntime,
        port,
        *,
        port_mode: str,
        hot: bool,
    ) -> None:
        runtime_board_id = board.id
        if runtime.module_name in _FELTYPAEDE_PANELS:
            runtime.ecam_feltypaede_mode = True
            runtime.feltypaede_bl_pwm = ECAM_DEFAULT_BL_PWM
            runtime.feltypaede_an_pwm = ECAM_DEFAULT_AN_PWM
            runtime.last_output_values.clear()
        if runtime.module_name == "PED-ECAM-SW":
            runtime.feltypaede_idle_learned = False
            runtime.feltypaede_idle_mask = 0
            runtime.feltypaede_idle_samples = 0
            runtime.feltypaede_inputs_initialized = False
            runtime.feltypaede_input_state = 0
            runtime.feltypaede_bit_saw_low.clear()
            runtime.feltypaede_bit_last_at.clear()
            runtime.feltypaede_ghost_edge_at.clear()
            runtime.feltypaede_ghost_suppress_until = 0.0
            runtime.feltypaede_ghost_warned = False
            runtime.ecam_led_hold_until.clear()
            runtime.ecam_led_exclusive_bit = -1
            runtime.ecam_led_exclusive_until = 0.0
            runtime.ecam_korry_latched_bit = -1
            runtime.ecam_idle_stuck_button_bits = frozenset()
            runtime.acp_idle_stuck_button_bits = frozenset()
            runtime.ecam_rotary_stable_mask.clear()
            runtime.ecam_rotary_stable_since.clear()
            runtime.ecam_rotary_last_apply_at.clear()
            runtime.ecam_att_hdg_value = None
            runtime.ecam_air_data_value = None
            runtime.ecam_eis_dmc_value = None
            runtime.ecam_ecam_nd_value = None
            runtime.ecam_startup_started_at = 0.0
            runtime.ecam_hw_test_until = 0.0
            runtime.ecam_lighting_seen = False
            runtime.ecam_bl_hold_started_at = 0.0
            runtime.ecam_switches_initialized = False
            runtime.sr_mask = 0
            runtime.led_bit_state.clear()
            try:
                port.write(b"REQ;\n")
            except (serial.SerialException, OSError):
                pass
            # Korry-LEDs explizit aus (kein voller SR aus vorheriger Session/Starttest).
            self._send_sr_mask(0, runtime_board_id)
            self._send_ecam_pwm(
                runtime_board_id,
                ECAM_DEFAULT_BL_PWM,
                ECAM_DEFAULT_AN_PWM,
            )
            self.log_message.emit(
                f"{runtime.module_name}: Panel verbunden — warte auf IDENT/Starttest.",
                "info",
            )
        elif runtime.module_name == "ATC-TCAS":
            mode_label = "MAQ ATC.ino" if runtime.tcas_maq_mode else "Fenix JSON 2.4"
            runtime.feltypaede_idle_learned = False
            runtime.feltypaede_idle_mask = 0
            runtime.feltypaede_inputs_initialized = False
            runtime.feltypaede_input_state = 0
            runtime.feltypaede_bit_last_at.clear()
            runtime.sr_mask = 0
            runtime.led_bit_state.clear()
            try:
                if runtime.tcas_maq_mode:
                    port.write(b"REQ;\nSTATE:01;\n")
                else:
                    port.write(b'{"probe":1}\n')
            except (serial.SerialException, OSError):
                pass
            self.log_message.emit(
                f"{runtime.module_name}: {mode_label} erkannt — warte auf Panel-Start…",
                "info",
            )
            self._prime_tcas_hardware(runtime_board_id)
            self._tcas_startup_resync_due_at[runtime_board_id] = (
                time.monotonic() + 1.8
            )
            self._tcas_startup_resync_attempts[runtime_board_id] = 0
        elif runtime.module_name == "PED-ENG-START":
            runtime.feltypaede_idle_learned = False
            runtime.feltypaede_idle_mask = 0
            runtime.feltypaede_inputs_initialized = False
            runtime.feltypaede_input_state = 0
            runtime.feltypaede_bit_last_at.clear()
            runtime.sr_mask = 0
            runtime.led_bit_state.clear()
            try:
                port.write(b"REQ;\n")
            except (serial.SerialException, OSError):
                pass
            if self._lvars:
                pct = _pedestal_int_lt_ped_percent(
                    self._lvars, self._simvars, ped_only=True
                )
                bl = max(0, min(255, int(round(pct * 2.55))))
            else:
                bl = ECAM_DEFAULT_BL_PWM
            runtime.feltypaede_bl_pwm = bl
            runtime.feltypaede_an_pwm = bl
            self._send_ecam_pwm(runtime_board_id, bl, bl)
            self.log_message.emit(
                f"{runtime.module_name}: Panel verbunden — "
                f"Backlight = INT LT PED ({bl}).",
                "info",
            )
        elif runtime.module_name == "SPEED-BRAKE":
            runtime.feltypaede_bl_pwm = ECAM_DEFAULT_BL_PWM
            runtime.feltypaede_an_pwm = ECAM_DEFAULT_AN_PWM
            for mapping in runtime.input_index.values():
                if (mapping.device_type or "").lower() in {"analoginput", "analog input"}:
                    arm_key = f"{runtime_board_id}:{mapping.hardware_name or mapping.name}"
                    self._reset_speedbrake_learn(arm_key)
            try:
                port.write(b"REQ;\n")
            except (serial.SerialException, OSError):
                pass
            self._send_ecam_pwm(
                runtime_board_id, ECAM_DEFAULT_BL_PWM, ECAM_DEFAULT_AN_PWM
            )
            from app.services.speed_brake_cal import cal_summary

            self.log_message.emit(
                f"{runtime.module_name}: Panel verbunden — eigenständiges Backlight aktiv. "
                f"Kalibrierung: {cal_summary(self._speed_brake_cal_file)}",
                "info",
            )
        elif runtime.module_name in OHP_BRIDGE_MODULES:
            try:
                # Ein SNAP reicht (enthält IDENT+ready+Switch-Snapshot)
                port.write(b"SNAP;\n")
            except (serial.SerialException, OSError):
                pass
            self._ensure_board_output_lvars_subscribed(runtime_board_id)
            self._hyd_fuel_sync_backlight(runtime_board_id, force=True)
            if self._lvars:
                self._refresh_all_leds(runtime_board_id, force=True)
            self.log_message.emit(
                f"{runtime.module_name}: Panel verbunden — eigenständiges Backlight aktiv.",
                "info",
            )
        elif runtime.module_name == "Chrono":
            try:
                port.write(b'{"probe":1}\n')
                port.write(b"REQ;\n")
            except (serial.SerialException, OSError):
                pass
            runtime.splash_cleared = True
            runtime.splash_clear_at = 0.0
            self._chrono_sync_backlight(runtime_board_id, force=True)
            self._chrono_ensure_clock_lvars()
            self._ensure_board_output_lvars_subscribed(runtime_board_id)
            self._setup_output_lvar_push()
            if self._lvars:
                self._refresh_chrono_displays(runtime_board_id, force=True)
            self.log_message.emit(
                f"{runtime.module_name}: Panel verbunden — Backlight + Display aktiv.",
                "info",
            )
        elif runtime.module_name == "Autobrake":
            try:
                port.write(b'{"probe":1}\n')
                port.write(b"REQ;\n")
            except (serial.SerialException, OSError):
                pass
            self._autobrake_sync_backlight(runtime_board_id, force=True)
            self.log_message.emit(
                f"{runtime.module_name}: Panel verbunden — eigenständiges Backlight aktiv.",
                "info",
            )
        elif runtime.module_name == "MIP-HYD-PRS":
            try:
                port.write(b"VER\nREQ\n")
            except (serial.SerialException, OSError):
                pass
            self._ensure_board_output_lvars_subscribed(runtime_board_id)
            self._accu_press_sync_all(runtime_board_id, force=True)
            self.log_message.emit(
                f"{runtime.module_name}: Panel verbunden — Servos + Backlight (BR/ACCU/BRKL/BRKR).",
                "info",
            )
        elif _is_acp_module(runtime.module_name):
            if self._pedestal_ac_powered():
                if not runtime.acp_backlight_init_done:
                    self._acp_init_backlight(runtime_board_id)
                else:
                    self._acp_sync_backlight(runtime_board_id, force=True)
        elif runtime.module_name == "PED-WXR":
            try:
                port.write(b'{"probe":1}\n')
                port.write(b"REQ;\n")
            except (serial.SerialException, OSError):
                pass
            if self._pedestal_ac_powered():
                self._apply_wxr_default_lighting(runtime_board_id)
        elif _is_rmp_module(runtime.module_name):
            self._rmp_send_host_online(runtime_board_id, online=True)
            if self._pedestal_ac_powered():
                self._rmp_init_backlight(runtime_board_id)
                self._refresh_all_outputs(runtime_board_id)

    def _ensure_board_output_lvars_subscribed(self, board_id: str) -> None:
        runtime = self._runtimes.get(board_id)
        if runtime is None or self._sim_backend is None:
            return
        names: list[str] = []
        for _bit, mapping in runtime.led_mappings:
            target = _extract_subscribe_target(mapping.source or "")
            if target and target not in names:
                names.append(target)
            if runtime.module_name == "Hyd Fuel":
                lvar = _extract_lvar(mapping.source or "")
                if lvar and lvar.upper().startswith("L:I_OH_"):
                    for alt in (f"L:S_OH_{lvar[7:]}", f"L:A_OH_{lvar[7:]}"):
                        if alt not in names:
                            names.append(alt)
        # Chrono/Displays: N_/Quellen aus display_mappings (nicht nur LEDs).
        for _mod, mapping in runtime.display_mappings:
            target = _extract_subscribe_target(mapping.source or "")
            if target and target not in names:
                names.append(target)
        if runtime.module_name == "Chrono":
            for extra in (
                "L:N_MIP_CLOCK_CHR",
                "L:N_MIP_CLOCK_ET",
                "L:N_MIP_CLOCK_DATE",
                "L:S_MIP_CLOCK_CHR",
                "L:S_MIP_CLOCK_RST",
                "L:S_MIP_CLOCK_ET",
                "L:S_MIP_CLOCK_DATE",
            ):
                if extra not in names:
                    names.append(extra)
        if not names:
            return
        live_names = set(names)
        try:
            from app.services.wasm_interface_service import WasmInterfaceService

            iface = WasmInterfaceService.instance()
            if iface.is_connected:
                iface.subscribe_lvars(names, live_names=live_names)
        except Exception:
            pass
        subscribe = getattr(self._sim_backend, "subscribe_lvars", None)
        if not callable(subscribe):
            return
        try:
            subscribe(names, live_names=live_names)
        except TypeError:
            try:
                subscribe(names)
            except Exception:
                pass
        except Exception:
            pass

    def queue_reconnect(
        self,
        board: PcbBoard,
        mapping: ProjectConfig | None,
    ) -> None:
        with self._attach_lock:
            self._pending_reconnect.append((board, mapping))
        #region debug-point E:acp-reconnect-queued
        if _is_acp_module(board.module_name):
            debug_event(
                "acp.reconnect.queued",
                board_id=str(board.id),
                port=str(board.serial_port),
                mapping_present=bool(mapping is not None),
                pending_count=int(len(self._pending_reconnect)),
            )
        #endregion

    def _process_pending_reconnects(self) -> None:
        with self._attach_lock:
            if not self._pending_reconnect:
                return
            pending = list(self._pending_reconnect)
            self._pending_reconnect.clear()
        for board, mapping in pending:
            #region debug-point E:acp-reconnect-process
            if _is_acp_module(board.module_name):
                debug_event(
                    "acp.reconnect.process",
                    board_id=str(board.id),
                    port=str(board.serial_port),
                    usb_connected=bool(board.usb_connected),
                    mapping_present=bool(mapping is not None),
                )
            #endregion
            if self._skip_local_usb_connect(board.module_name):
                continue
            if not board.usb_connected or not board.serial_port:
                continue
            current = self._serial_ports.get(board.id)
            current_port = getattr(current, "port", None) if current else None
            if current_port == board.serial_port:
                #region debug-point E:acp-reconnect-noop
                if _is_acp_module(board.module_name):
                    debug_event(
                        "acp.reconnect.noop",
                        board_id=str(board.id),
                        current_port=str(current_port or ""),
                        target_port=str(board.serial_port),
                    )
                #endregion
                continue
            if current is not None:
                self._disconnect_serial(board.id, "Port gewechselt")
            if mapping is None:
                mapping = self._mapping_for_board(board)
            if mapping is None:
                self.log_message.emit(
                    f"{board.name}: Kein Mapping für „{board.module_name}“.",
                    "error",
                )
                continue
            if board.id not in self._runtimes:
                self._runtimes[board.id] = BoardRuntime.create(board, mapping)
            if board not in self._boards:
                self._boards.append(board)
            self._connect_single_board(board, hot=True)
            self._after_panels_attached()

    def _find_unclaimed_bootloader_port(self, board: PcbBoard) -> str:
        """Pro Micro im Bootloader hat kein IDENT — unbelegten BL-COM zuordnen."""
        from app.services.serial_devices import list_serial_ports, pro_micro_port_mode

        claimed_ports = {
            (b.serial_port or "").strip().upper()
            for b in self._boards
            if b.id != board.id and (b.serial_port or "").strip()
        }
        claimed_usb = {
            (b.usb_serial or "").strip().upper()
            for b in self._boards
            if b.id != board.id and (b.usb_serial or "").strip()
        }
        board_usb = (board.usb_serial or "").strip().upper()
        candidates: list[str] = []
        usb_matched: list[str] = []
        for device in list_serial_ports():
            port = (device.port or "").strip()
            if not port:
                continue
            if port.upper() in claimed_ports:
                continue
            usb = (device.usb_serial or "").strip().upper()
            if usb and usb in claimed_usb:
                continue
            if pro_micro_port_mode(port, fast=True) != "bootloader":
                continue
            candidates.append(port)
            if board_usb and usb == board_usb:
                usb_matched.append(port)
        if board_usb and usb_matched:
            if len(usb_matched) == 1:
                return usb_matched[0]
            last = (board.last_serial_port or "").strip().upper()
            for port in usb_matched:
                if port.upper() == last:
                    return port
            return usb_matched[0]
        if not candidates:
            return ""
        last = (board.last_serial_port or "").strip().upper()
        for port in candidates:
            if port.upper() == last:
                return port
        unbound_same = [
            b
            for b in self._boards
            if b.module_name == board.module_name
            and not b.usb_connected
            and not (b.serial_port or "").strip()
        ]
        if (
            board.module_name in ("RMP", "RMP-FO")
            and len(candidates) == 1
            and len(unbound_same) <= 1
            and (not board_usb or usb_matched)
        ):
            label = (
                "First Officer RMP"
                if board.module_name == "RMP-FO"
                else "Captain RMP"
            )
            if board.module_name == "RMP-FO":
                hint = (
                    f"{label}: Bootloader auf {candidates[0]} — "
                    "Tab „Firmware Flashen“ → Pro Micro → First Officer RMP → Build, "
                    "oder python scripts\\flash_rmp_fo.py --yes"
                )
            else:
                hint = (
                    f"{label}: Bootloader auf {candidates[0]} — "
                    "Tab „Firmware Flashen“ → Pro Micro → Captain RMP → Build."
                )
            self.log_message.emit(hint, "warn")
            return candidates[0]
        if (
            board.module_name == "PED-WXR"
            and len(candidates) == 1
            and len(unbound_same) <= 1
            and (not board_usb or usb_matched)
        ):
            self.log_message.emit(
                f"PED-WXR: Bootloader auf {candidates[0]} — "
                "Tab „Firmware Flashen“ → Pro Micro → PED-WXR → Build (CTRL-WXR.ino).",
                "warn",
            )
            return candidates[0]
        if (
            board.module_name == "PED-ECAM-SW"
            and len(candidates) == 1
            and len(unbound_same) <= 1
        ):
            self.log_message.emit(
                f"PED-ECAM-SW: Bootloader auf {candidates[0]} — "
                "Tab „Firmware Flashen“ → Pro Micro → PED-ECAM-SW.",
                "warn",
            )
            return candidates[0]
        return ""

    def _find_board_serial_port(self, board: PcbBoard, *, fast: bool = False) -> str:
        """USB-Serial oder Panel-IDENT — wenn gespeicherter COM fehlt.

        fast=True: nur USB-Serial-Match (kein probe_panel_identity).
        Im Bridge-Worker-Thread immer fast=True — IDENT-Probe blockiert
        ~1,5 s pro COM-Port und friert alle Panels ein.
        """
        from app.services.serial_devices import (
            is_port_blocked_for_probe,
            list_serial_ports,
            normalize_panel_name,
            panel_matches_board_module,
            probe_panel_identity,
            pro_micro_port_mode,
        )

        expected = normalize_panel_name(board.module_name)
        usb_key = (board.usb_serial or "").strip().upper()
        if usb_key:
            from app.services.serial_devices import usb_topology_serials_match

            exact_hits: list[str] = []
            topo_hits: list[str] = []
            for device in list_serial_ports():
                device_usb = (device.usb_serial or "").strip().upper()
                if not device_usb:
                    continue
                if device_usb == usb_key:
                    if pro_micro_port_mode(device.port, fast=True) != "missing":
                        exact_hits.append(device.port)
                    continue
                if usb_topology_serials_match(usb_key, device_usb):
                    if pro_micro_port_mode(device.port, fast=True) != "missing":
                        topo_hits.append(device.port)
            if len(exact_hits) == 1:
                return exact_hits[0]
            if exact_hits:
                return exact_hits[0]
            if len(topo_hits) == 1:
                return topo_hits[0]

        if fast or expected not in (
            "CPT-DOOR",
            "PED-WXR",
            "ACP",
            "ACP-FO",
            "RMP",
            "RMP-FO",
            "ATC-TCAS",
            "PED-ECAM-SW",
        ):
            return ""

        claimed_ports = {
            (b.serial_port or "").strip().upper()
            for b in self._boards
            if b.id != board.id and (b.serial_port or "").strip()
        }
        claimed_usb = {
            (b.usb_serial or "").strip().upper()
            for b in self._boards
            if b.id != board.id and (b.usb_serial or "").strip()
        }

        def _match_port(candidate: str) -> str:
            if not candidate or is_port_blocked_for_probe(candidate):
                return ""
            if pro_micro_port_mode(candidate, fast=True) == "missing":
                return ""
            if (
                expected in ("PED-ECAM-SW", "PED-WXR")
                and pro_micro_port_mode(candidate, fast=True) == "bootloader"
            ):
                return candidate
            ident = probe_panel_identity(candidate, timeout=1.0)
            if not ident:
                return ""
            from app.services.serial_devices import (
                canonical_module_name,
                normalize_hardware_serial,
            )

            # SN ist eindeutig (RMP-FO RMP-4D96C9CF ≠ Captain).
            if ident.hardware_sn and board.module_serial:
                if normalize_hardware_serial(ident.hardware_sn) == normalize_hardware_serial(
                    board.module_serial
                ):
                    return candidate
            can = canonical_module_name(ident.panel)
            if expected == "RMP-FO":
                # Nie Captain-RMP dem FO-Slot zuweisen (nur SN oder „RMP FO“).
                return candidate if can == "RMP-FO" else ""
            if expected == "RMP":
                if can == "RMP-FO":
                    return ""
                if can == "RMP" or panel_matches_board_module(ident.panel, expected):
                    return candidate
                return ""
            if panel_matches_board_module(ident.panel, expected):
                return candidate
            return ""

        last = (board.last_serial_port or "").strip()
        hit = _match_port(last)
        if hit:
            return hit
        orphan_candidates: list[str] = []
        for device in list_serial_ports():
            port = (device.port or "").strip()
            if not port:
                continue
            port_key = port.upper()
            if port_key in claimed_ports:
                continue
            usb = (device.usb_serial or "").strip().upper()
            if usb and usb in claimed_usb:
                continue
            if pro_micro_port_mode(port, fast=True) == "missing":
                continue
            orphan_candidates.append(port)
        if not orphan_candidates:
            return ""
        cursor = getattr(self, "_orphan_probe_cursor", {}).get(board.id, 0)
        if not hasattr(self, "_orphan_probe_cursor"):
            self._orphan_probe_cursor = {}
        port = orphan_candidates[cursor % len(orphan_candidates)]
        self._orphan_probe_cursor[board.id] = cursor + 1
        hit = _match_port(port)
        if hit:
            self.log_message.emit(
                f"{board.module_name}: Panel auf {port} gefunden "
                f"(USB-Scan, vorher kein COM gespeichert).",
                "ok",
            )
            return hit
        return ""

    def _resolve_board_serial_port(self, board: PcbBoard, *, fast: bool = False) -> str:
        from app.services.serial_devices import pro_micro_port_mode

        def _usable(port: str) -> bool:
            name = (port or "").strip()
            return bool(name) and pro_micro_port_mode(name, fast=True) != "missing"

        configured = (board.serial_port or "").strip()
        if _usable(configured):
            return configured
        found = self._find_board_serial_port(board, fast=fast)
        if found:
            return found
        return ""

    def _prepare_boards_for_connect(self) -> None:
        from app.services.serial_devices import pro_micro_port_mode

        for board in self._boards:
            if board.module_name in _VIRTUAL_BRIDGE_MODULES:
                continue
            configured = (board.serial_port or "").strip()
            if configured and pro_micro_port_mode(configured, fast=True) != "missing":
                continue
            resolved = self._resolve_board_serial_port(board, fast=True)
            if (
                not resolved
                and board.module_name
                in ("PED-ECAM-SW", "PED-WXR", "CPT-DOOR", "RMP-FO", "RMP")
                and (
                    is_eeprom_hardware_serial(
                        normalize_hardware_serial(board.module_serial)
                    )
                    or board.module_name == "RMP-FO"
                )
            ):
                resolved = self._find_board_serial_port(board, fast=False)
            if not resolved:
                if configured and board.module_name == "PED-WXR":
                    board.serial_port = ""
                continue
            old = configured or "—"
            board.serial_port = resolved
            board.last_serial_port = resolved
            if board.module_name in ("CPT-DOOR", "PED-WXR", "ATC-TCAS", "PED-ECAM-SW") and resolved != old:
                self.log_message.emit(
                    f"{board.module_name}: COM-Port automatisch erkannt "
                    f"({old} → {resolved})." if old != "—" else
                    f"{board.module_name}: COM-Port automatisch erkannt ({resolved}).",
                    "ok",
                )
        for board in self._boards:
            if (
                board.module_name == "CPT-DOOR"
                and board.usb_connected
                and not (board.serial_port or "").strip()
                and not getattr(self, "_cpt_door_no_com_warned", False)
            ):
                self._cpt_door_no_com_warned = True
                self.log_message.emit(
                    "CPT-DOOR: Kein COM-Port gefunden — USB prüfen, "
                    "Tab PCBs → Aktualisieren.",
                    "warn",
                )

    def _sync_virtual_flood_lt_active(self) -> None:
        """FLOOD-LT ist logisch — Hardware = CPT-DOOR + Flachband zu Capt/FO Flood."""
        cpt_connected = any(
            rt.module_name == "CPT-DOOR" and bid in self._serial_ports
            for bid, rt in self._runtimes.items()
        )
        for board in self._boards:
            if board.module_name != "FLOOD-LT":
                continue
            mapping = self._mappings.get("FLOOD-LT")
            if board.id not in self._runtimes and mapping is not None:
                self._runtimes[board.id] = BoardRuntime.create(board, mapping)
            self.pcb_active_changed.emit(board.id, cpt_connected)
        if cpt_connected and not getattr(self, "_flood_lt_virtual_logged", False):
            self._flood_lt_virtual_logged = True
            self.log_message.emit(
                "FLOOD-LT: kein eigener USB-COM — Potis/Backlight am CPT-DOOR-Flachband "
                "(A0=Flood MAIN, A1=INTEG, A2=Flood PED). CPT-DOOR muss verbunden sein.",
                "ok",
            )

    def _connect_single_board(self, board: PcbBoard, *, hot: bool = True) -> None:
        if self._skip_local_usb_connect(board.module_name):
            return

        if board.module_name in _VIRTUAL_BRIDGE_MODULES:
            mapping = self._mapping_for_board(board)
            if mapping is None:
                self.log_message.emit(
                    f"{board.name}: Kein Mapping für „{board.module_name}“.",
                    "error",
                )
                return
            if board.id not in self._runtimes:
                self._runtimes[board.id] = BoardRuntime.create(board, mapping)
            if board not in self._boards:
                self._boards.append(board)
            self._sync_virtual_flood_lt_active()
            return

        # Für WASM-Panels (z.B. Mobiflight arduino_mega) keinen COM-Port öffnen!
        if not _bridge_serial_board(board):
            runtime = self._runtimes.get(board.id)
            if runtime is not None:
                self._after_panels_attached(single_board_id=board.id)
            return

        port_name = (board.serial_port or "").strip()
        if board.module_name == "ATC-TCAS" and port_name:
            try:
                clear_stale_fenix_port_locks(port_name)
                release_port_ownership(port_name, None, quarantine_ms=0)
            except Exception:
                pass
        if not port_name:
            port_name = self._resolve_board_serial_port(board, fast=True)
            if not port_name and (
                _is_acp_module(board.module_name) or board.module_name == "PED-WXR"
            ):
                port_name = self._find_board_serial_port(board, fast=False)
            if not port_name and board.module_name in ("PED-ECAM-SW", "PED-WXR"):
                port_name = self._find_unclaimed_bootloader_port(board)
            if not port_name and board.module_name in ("PED-ECAM-SW", "PED-WXR"):
                orphan_key = f"orphan:{board.id}"
                now_orphan = time.monotonic()
                if now_orphan - self._unmapped_log_at.get(orphan_key, 0.0) >= 5.0:
                    self._unmapped_log_at[orphan_key] = now_orphan
                    port_name = self._find_board_serial_port(board, fast=False)
            if port_name:
                board.serial_port = port_name
                board.last_serial_port = port_name
        else:
            resolved = self._resolve_board_serial_port(board, fast=True)
            if resolved and resolved != port_name:
                self.log_message.emit(
                    f"{board.module_name}: COM-Port aktualisiert "
                    f"({port_name} → {resolved}).",
                    "ok",
                )
                port_name = resolved
                board.serial_port = port_name
                board.last_serial_port = port_name
            elif resolved:
                port_name = resolved
        if port_name and not board.usb_connected and board.module_name in (
            "PED-WXR",
            "PED-ECAM-SW",
        ):
            bl_mode = pro_micro_port_mode(port_name, fast=True)
            if bl_mode == "unknown":
                bl_mode = pro_micro_port_mode(port_name, fast=False)
            if bl_mode == "bootloader":
                board.usb_connected = True
                board.serial_port = port_name
                board.last_serial_port = port_name
        # Pedestal-Module dürfen mit vorhandenem COM-Port nicht an einem
        # veralteten usb_connected=False hängen bleiben (typisch nach
        # Re-Enumerierung/Start-Race). Sonst bleibt ACP links dauerhaft "offline",
        # obwohl der Port bekannt ist.
        if port_name and not board.usb_connected and board.module_name in (
            "ACP",
            "ACP-FO",
            "ATC-TCAS",
            "PED-WXR",
        ):
            board.usb_connected = True
            board.serial_port = port_name
            board.last_serial_port = port_name
        # Hyd Fuel (Pico): COM kann stabil vorhanden sein, bevor usb_connected
        # vom allgemeinen PCB-Scan gesetzt wird. Für schnellen Attach genügt COM.
        if (
            port_name
            and board.module_name in OHP_BRIDGE_MODULES
            and not board.usb_connected
        ):
            board.usb_connected = True
            board.serial_port = port_name
            board.last_serial_port = port_name
        # Generischer Fallback: wenn ein valider COM-Port bekannt ist, darf
        # usb_connected=False nicht den Attach komplett blockieren. Das tritt
        # nach USB-Reenumeration/Probe-Races auf und führt zu "online/aktiv",
        # aber ohne echte Bridge-Weiterleitung.
        if (
            port_name
            and not board.usb_connected
            and _bridge_serial_board(board)
        ):
            board.usb_connected = True
            board.serial_port = port_name
            board.last_serial_port = port_name
        if not board.usb_connected or not port_name:
            if (
                board.controller == "pico"
                and board.module_name in OHP_BRIDGE_MODULES
            ):
                from app.services.flasher import PicoFlasher

                if PicoFlasher().detect_bootsel_devices():
                    self.log_message.emit(
                        f"{board.module_name}: Pico im BOOTSEL (RPI-RP2) — "
                        "UF2 flashen (Tab „Firmware Flashen“ → Pico → Hyd Fuel), dann USB neu.",
                        "warn",
                    )
            return
        runtime = self._runtimes.get(board.id)
        if runtime is None:
            return
        runtime_board_id = board.id
        existing = self._serial_ports.get(runtime_board_id)
        if existing is not None:
            live_port = (getattr(existing, "port", None) or "").strip().upper()
            want_port = (port_name or "").strip().upper()
            if live_port and want_port and live_port == want_port:
                self._pop_pending_board(runtime_board_id)
                self.pcb_active_changed.emit(runtime_board_id, True)
                return
        #region debug-point acp-connect-begin
        if _is_acp_module(board.module_name):
            debug_event(
                "acp.connect.begin",
                board_id=str(runtime_board_id),
                port=str(port_name),
                hot=bool(hot),
                usb_connected=bool(board.usb_connected),
            )
        #endregion

        blocked = self._blocked_access_with_stale_lock_recovery(
            runtime_board_id,
            runtime,
            port_name,
        )
        if blocked is not None and blocked.status in ("busy_external", "busy_internal"):
            streak_key = f"{runtime_board_id}:{port_name}"
            first_busy = self._port_busy_since.get(streak_key)
            busy_for = (time.monotonic() - first_busy) if first_busy else 0.0
            if (
                blocked.status in ("busy_external", "busy_internal")
                and busy_for >= 2.0
                and (
                    _is_rmp_module(runtime.module_name)
                    or runtime.module_name in OHP_BRIDGE_MODULES
                )
            ) or (blocked.status == "busy_external" and busy_for >= 3.0):
                # Frischer CreateFile-Check — Cache/Quarantäne hatte RMP-FO/COM5
                # (und OHP Pico nach Flash) falsch „belegt“, obwohl der Port frei war.
                invalidate_com_port_access_cache(port_name)
                clear_stale_fenix_port_locks(port_name)
                acquire_port_ownership(port_name, "fenix_bridge", force=True)
                if runtime.module_name in OHP_BRIDGE_MODULES:
                    # Pico: Cache ignorieren, Open selbst entscheidet.
                    self._force_release_orphaned_com_port(port_name)
                    self._port_busy_since.pop(streak_key, None)
                    blocked = None
                    self.log_message.emit(
                        f"{runtime.module_name}: {port_name} — erzwinge Open…",
                        "ok",
                    )
                else:
                    fresh = describe_com_port_access(port_name, force=True)
                    if fresh.status == "available":
                        self._port_busy_since.pop(streak_key, None)
                        blocked = None
                        self.log_message.emit(
                            f"{runtime.module_name}: {port_name} wieder frei — verbinde…",
                            "ok",
                        )
                    else:
                        blocked = fresh
            if blocked is not None and blocked.status in (
                "busy_external",
                "busy_internal",
            ):
                self._handle_com_port_busy(
                    board,
                    runtime_board_id,
                    runtime,
                    port_name,
                    blocked,
                )
                return

        # OHP Pico (Hyd Fuel / LIGHT / AIR COND) nicht durch Pro-Micro-Probe.
        if runtime.module_name in OHP_BRIDGE_MODULES:
            port_mode = "application"
        else:
            # fast=True: kein blockierendes pro_micro_firmware_alive im Bridge-Worker-Thread.
            # BOOTLOADER_PIDS → sofort „bootloader", APPLICATION_PIDS → sofort „application".
            # Verhindert 1–3 Sekunden UI-Freeze bei ECAM/WXR im Bootloader-Modus.
            port_mode = pro_micro_port_mode(port_name, fast=True)
            if port_mode == "unknown":
                # KRITISCHE LUECKE (live auf COM11/RMP beobachtet): "unknown"
                # heisst nur "VID/PID gerade nicht auflösbar" (z.B. kurzes
                # WMI-/Enumerations-Loch nach einem vorherigen Neustart) — OHNE
                # diese Nachpruefung fiel der Code weiter unten direkt in
                # _open_serial_port()+die rohen Handshake-Writes (z.B.
                # "REQ;\nVER;\nSTATE:01;\n" fuer RMP), OHNE jemals zu wissen,
                # ob der Port ueberhaupt eine Firmware fährt. Genau das hat
                # einen fuer immer haengenden nativen write() auf einem Board
                # ausgeloest, das in Wirklichkeit im Bootloader steckte.
                # fast=False erzwingt hier eine echte (aber Hard-Timeout- und
                # Leak-geschuetzte, siehe pro_micro_firmware_alive) Klärung,
                # bevor ueberhaupt ein dauerhafter Handle geoeffnet wird.
                port_mode = pro_micro_port_mode(port_name, fast=False)
        if _is_acp_module(runtime.module_name):
            debug_event(
                "acp.connect.port_mode",
                board_id=str(runtime_board_id),
                port=str(port_name),
                port_mode=str(port_mode),
            )
        if port_mode == "missing":
            alt = self._find_board_serial_port(board, fast=True)
            if alt and alt != port_name:
                self.log_message.emit(
                    f"{board.module_name}: COM-Port gewechselt "
                    f"({port_name} → {alt}).",
                    "ok",
                )
                port_name = alt
                board.serial_port = alt
                board.last_serial_port = alt
                port_mode = (
                    "application"
                    if runtime.module_name == "Hyd Fuel"
                    else pro_micro_port_mode(port_name, fast=True)
                )
        if port_mode == "missing":
            warn_key = f"missing-port:{runtime_board_id}:{port_name}"
            now_miss = time.monotonic()
            if now_miss - self._unmapped_log_at.get(warn_key, 0.0) >= _MISSING_PORT_LOG_SEC:
                self._unmapped_log_at[warn_key] = now_miss
                from app.services.serial_devices import list_serial_ports

                visible = ", ".join(
                    sorted(
                        device.port
                        for device in list_serial_ports()
                        if device.controller in ("pro_micro", "generic")
                    )
                ) or "keiner"
                extra = ""
                if runtime.module_name == "PED-WXR":
                    extra = (
                        f" WXR-USB nicht sichtbar (erwartet {port_name}"
                        f"{', SN ' + board.usb_serial if board.usb_serial else ''}"
                        f") — sichtbare Pro-Micro-Ports: {visible}."
                    )
                self.log_message.emit(
                    f"{runtime.module_name}: {port_name} nicht am USB.{extra}",
                    "error",
                )
            self.pcb_active_changed.emit(runtime_board_id, False)
            mapping = self._mapping_for_board(board)
            retry_delay = _MISSING_PORT_ATTACH_DELAY
            if runtime.module_name == "Hyd Fuel":
                retry_delay = _HYD_FUEL_ATTACH_RETRY_SECONDS
            elif not board.usb_connected:
                retry_delay = _MISSING_PORT_OFFLINE_RETRY_SECONDS
            self._rotate_pending_board(
                board, mapping, delay_s=retry_delay
            )
            return
        if port_mode == "busy":
            # describe_com_port_access() ist hier bewusst nur noch Cache-/Owner-
            # Lookup: pro_micro_port_mode() hat den Port bereits als busy
            # klassifiziert (inkl. nativer Open-Sonde). Ein zweites CreateFile
            # auf denselben belegten Port war ein Haupttreiber der Panel-Crashes.
            access = describe_com_port_access(port_name)
            if access.status == "available":
                access = ComPortAccessInfo(
                    "busy_external",
                    f"{port_name}: kurz belegt",
                )
            self._handle_com_port_busy(
                board,
                runtime_board_id,
                runtime,
                port_name,
                access,
            )
            return
        if port_mode == "bootloader":
            blocked = self._blocked_access_with_stale_lock_recovery(
                runtime_board_id,
                runtime,
                port_name,
            )
            if blocked is not None and blocked.status in ("busy_external", "busy_internal"):
                self._handle_com_port_busy(
                    board,
                    runtime_board_id,
                    runtime,
                    port_name,
                    blocked,
                )
                return
            # WICHTIG: hier bewusst KEIN erneuter Schreibtest (VER;/REQ;) mehr,
            # "nur um sicherzugehen" ob die Bootloader-PID falsch war. Dieser
            # alle _BOOTLOADER_RETRY_SECONDS (4s) wiederholte invasive Probe
            # war der eigentliche Grund, warum RMP/ACP-Boards nie aus dem
            # Bootloader kamen: (1) jede Byte-Aktivitaet setzt dessen
            # Inaktivitaets-Timer zurueck, und (2) auf einem bereits
            # instabilen Caterina/avr109-Bootloader kann unerwartete
            # Byte-Aktivitaet den geraeteseitigen USB-CDC-Stack zum Haengen
            # bringen -- live bestaetigt als ein fuer immer blockierender
            # nativer read()-Syscall auf COM11 (RMP), der main.py zwang, sich
            # kontrolliert neu zu starten (siehe serial_devices.py
            # _report_leaked_serial_handle). Die USB-VID/PID ist zuverlaessig
            # (siehe pro_micro_port_mode) -- Bootloader-PID heisst Bootloader,
            # ohne jeden weiteren Portzugriff.
            flash_hint = ""
            if runtime.module_name == "PED-ECAM-SW":
                flash_hint = (
                    " python scripts\\flash_ecam.py --yes "
                    "oder Tab „Firmware Flashen“ → Pro Micro → PED-ECAM-SW → Build."
                )
            elif _is_acp_module(runtime.module_name) or runtime.module_name == "PED-WXR":
                flash_hint = (
                    " Tab „Firmware Flashen“ → Pro Micro → "
                    f"{runtime.module_name} → Build, oder USB 5 s abziehen."
                )
                if runtime.module_name == "PED-WXR":
                    flash_hint = (
                        " WXR im Bootloader — Tab „Firmware Flashen“ → "
                        "Pro Micro → PED-WXR → Build (CTRL-WXR.ino)."
                    )
            warn_key = f"bootloader:{runtime_board_id}:{port_name}"
            now_bl = time.monotonic()
            if now_bl - self._unmapped_log_at.get(warn_key, 0.0) >= 8.0:
                self._unmapped_log_at[warn_key] = now_bl
                self.log_message.emit(
                    f"{runtime.module_name}: {port_name} im Bootloader "
                    f"(keine Firmware-Antwort — USB-VID/PID meldet Bootloader)."
                    f"{flash_hint} "
                    f"Erneuter Versuch in {_BOOTLOADER_RETRY_SECONDS:.0f} s.",
                    "warn",
                )
            mapping = self._mapping_for_board(board)
            self._rotate_pending_board(
                board, mapping, delay_s=_BOOTLOADER_RETRY_SECONDS
            )
            if runtime.module_name != "Hyd Fuel":
                self.pcb_active_changed.emit(runtime_board_id, False)
            return

        owner_ok, owner_msg = acquire_port_ownership(port_name, "fenix_bridge")
        if not owner_ok:
            retry_s = 0.75
            pedestal_panel = _is_pedestal_busy_sensitive(runtime.module_name)
            owner_msg_l = (owner_msg or "").lower()
            stale_internal_lock = (
                "wird von fenix bridge gehalten" in owner_msg_l
                or "wird bereits von fenix_bridge verwendet" in owner_msg_l
                or "wird gerade freigegeben" in owner_msg_l
                or "von fenix_bridge blockiert" in owner_msg_l
            )
            # RMP/ACP/WXR/TCAS: stale Self-Lock bereinigen (sonst Bridge-Crash-Loop).
            if pedestal_panel and stale_internal_lock:
                now_force = time.monotonic()
                force_key = f"{runtime_board_id}:{port_name}"
                last_force = self._port_owner_force_retry_at.get(force_key, 0.0)
                if now_force - last_force >= 1.2:
                    self._port_owner_force_retry_at[force_key] = now_force
                    try:
                        clear_stale_fenix_port_locks(port_name)
                        owner_ok, owner_msg = acquire_port_ownership(
                            port_name,
                            "fenix_bridge",
                            force=True,
                        )
                    except Exception:
                        owner_ok = False
            if owner_ok:
                pass
            else:
                retry_s = 0.75
                if pedestal_panel and runtime.module_name == "ATC-TCAS":
                    retry_s = _TCAS_BUSY_RETRY_SECONDS
                elif pedestal_panel and (
                    _is_acp_module(runtime.module_name)
                    or runtime.module_name == "PED-WXR"
                ):
                    retry_s = _ACP_WXR_BUSY_RETRY_SECONDS
                if runtime.module_name == "Hyd Fuel":
                    retry_s = 0.05
                match = re.search(r"Noch ca\. (\d+) ms", owner_msg or "")
                if match:
                    # Volle Quarantäne-Restzeit abwarten — KEIN Cap auf 0.45s
                    # (das hat ACP/TCAS/WXR in einer Busy-Schleife gehalten).
                    retry_s = max(0.15, int(match.group(1)) / 1000.0 + 0.1)
                    if runtime.module_name == "Hyd Fuel":
                        retry_s = min(retry_s, 0.05)
                remaining_q = com_port_quarantine_remaining_s(port_name)
                if remaining_q > 0.05:
                    retry_s = max(retry_s, remaining_q + 0.1)
                self._requeue_board_attach(board, delay_s=retry_s)
                warn_key = f"owner-wait:{runtime_board_id}"
                now = time.monotonic()
                if now - self._unmapped_log_at.get(warn_key, 0.0) >= 5.0:
                    self._unmapped_log_at[warn_key] = now
                    self.log_message.emit(
                        f"{runtime.module_name}: {owner_msg}",
                        "warn",
                    )
                if runtime.module_name != "Hyd Fuel":
                    self.pcb_active_changed.emit(runtime_board_id, False)
                return

        # Live-Markierung erst NACH erfolgreichem Open — vorher blockiert sie
        # denselben Port und erzeugt die „eigene Sperre“-Schleife.
        port = None
        try:
            # Pro Micro: max. 1 Open — Retry = Close/Open = Windows-USB-„Doing“ + Reset.
            # OHP Pico: 2 Versuche — Ghost-Handle nach Flash/Probe freigeben.
            is_ohp = runtime.module_name in OHP_BRIDGE_MODULES
            max_open_attempts = 2 if is_ohp else 1
            for attempt in range(max_open_attempts):
                try:
                    port = _open_serial_port(
                        port_name,
                        dtr_rts_enabled=is_ohp,
                    )
                    break
                except ComPortBusyError as busy_exc:
                    if is_ohp and attempt < (max_open_attempts - 1):
                        self._force_release_orphaned_com_port(port_name)
                        invalidate_com_port_access_cache(port_name)
                        clear_stale_fenix_port_locks(port_name)
                        acquire_port_ownership(port_name, "fenix_bridge", force=True)
                        time.sleep(0.35)
                        continue
                    raise busy_exc
                except (serial.SerialException, PermissionError, OSError) as exc:
                    if attempt < (max_open_attempts - 1) and (
                        is_ohp
                        or isinstance(exc, PermissionError)
                        or "Permission" in str(exc)
                        or "Zugriff" in str(exc)
                        or "Access" in str(exc)
                    ):
                        if is_ohp:
                            self._force_release_orphaned_com_port(port_name)
                            invalidate_com_port_access_cache(port_name)
                            clear_stale_fenix_port_locks(port_name)
                            acquire_port_ownership(port_name, "fenix_bridge", force=True)
                            time.sleep(0.35)
                        else:
                            time.sleep(0.15)
                    else:
                        raise

            guarded_reset_input_buffer(port)
            if runtime.module_name == "ATC-TCAS":
                port.write(b"REQ;\nVER;\n")
                port.write(b'{"probe":1}\n')
                try:
                    guarded_flush(port)
                except (serial.SerialException, OSError):
                    pass
                atc_probe_timeout = 1.0 if hot else 1.5
                atc_fw_mode = read_atc_firmware_mode_from_port(
                    port, timeout=atc_probe_timeout
                )
                if atc_fw_mode is None:
                    safe_close_serial(port)
                    release_port_ownership(
                        port_name,
                        "fenix_bridge",
                        quarantine_ms=0,
                    )
                    self._requeue_board_attach(board, delay_s=2.0)
                    warn_key = f"atc-probe:{runtime_board_id}"
                    now = time.monotonic()
                    if now - self._unmapped_log_at.get(warn_key, 0.0) >= 8.0:
                        self._unmapped_log_at[warn_key] = now
                        self.log_message.emit(
                            f"{runtime.module_name}: Firmware auf {port_name} "
                            "nicht erkannt — erneuter Versuch in 2 s.",
                            "warn",
                        )
                    if runtime.module_name != "Hyd Fuel":
                        self.pcb_active_changed.emit(runtime_board_id, False)
                    return
                runtime.tcas_maq_mode = atc_fw_mode == "maq"
                runtime.tcas_serial_opened_at = time.monotonic()
                runtime.splash_cleared = runtime.tcas_maq_mode
                runtime.disco_active = False
            # Kein Handshake-Write direkt nach Open — Pro Micro bootet noch
            # (Write timeout → ERROR 22 → USB-Ding). REQ/VER erst nach Quiet.
            self._serial_ports[runtime_board_id] = port
            self._serial_buffers[runtime_board_id] = ""
            opened_at = time.monotonic()
            runtime.serial_last_rx_at = opened_at
            runtime.serial_write_grace_until = opened_at + 6.0
            runtime.serial_write_fail_count = 0
            quiet_s = 6.0 if _is_rmp_module(runtime.module_name) else 2.5
            self._serial_quiet_until[runtime_board_id] = opened_at + quiet_s
            self._serial_bus_dead.discard(runtime_board_id)
            self._serial_bus_dead_logged.discard(runtime_board_id)
            self._port_busy_since.pop(f"{runtime_board_id}:{port_name}", None)
            # Handshake verzögert — blockiert sonst den Worker während Reset.
            if (
                _is_acp_module(runtime.module_name)
                or runtime.module_name == "PED-WXR"
                or runtime.module_name == "Hyd Fuel"
                or _is_rmp_module(runtime.module_name)
                or runtime.module_name == "CPT-DOOR"
            ):
                self._serial_handshake_due_at[runtime_board_id] = opened_at + 2.6
            #region debug-point acp-connect-opened
            if _is_acp_module(runtime.module_name):
                debug_event(
                    "acp.connect.opened",
                    board_id=str(runtime_board_id),
                    port=str(port_name),
                    input_mappings=int(len(runtime.input_index)),
                    led_mappings=int(len(runtime.led_mappings)),
                    pwm_outputs=int(len(runtime.pwm_outputs)),
                )
            #endregion
            if runtime.module_name == "PED-ECAM-SW":
                self._force_ecam_pwm_on(runtime_board_id)
            if runtime.display_mappings or runtime.module_name == "ATC-TCAS":
                if runtime.module_name == "ATC-TCAS" and runtime.tcas_maq_mode:
                    runtime.splash_cleared = True
                else:
                    runtime.splash_clear_at = time.monotonic() + SPLASH_CLEAR_SECONDS
                    runtime.splash_cleared = SPLASH_CLEAR_SECONDS <= 0
            set_live_port_identity(
                port_name,
                runtime.module_name,
                hardware_sn=board.module_serial,
            )
            if runtime.module_name in OHP_BRIDGE_MODULES and not runtime.hardware_ready:
                # OHP Pico: sofort online/aktiv — READY/IDENT kann verspätet kommen.
                runtime.hardware_ready = True
            self.pcb_active_changed.emit(runtime_board_id, True)
            self._diag_set_panel_online(runtime_board_id, True)
            verb = "nachträglich verbunden" if hot else "verbunden"
            self.log_message.emit(
                f"{runtime.module_name} {verb} ({port_name}).",
                "ok",
            )
            self._post_connect_panel(
                board,
                runtime,
                port,
                port_mode=port_mode,
                hot=hot,
            )
            if runtime.module_name == "CPT-DOOR":
                self._sync_virtual_flood_lt_active()
        except (ComPortBusyError, serial.SerialException, PermissionError, OSError) as exc:
            msg = str(exc)
            # Kritisch: nach erfolgreichem Open + Fehler im Probe/Handshake den
            # Handle schließen — sonst bleibt COM (z.B. TCAS/COM53) für immer
            # „Zugriff verweigert“, obwohl er nicht in _serial_ports steht.
            if port is not None and runtime_board_id not in self._serial_ports:
                try:
                    safe_close_serial(port)
                except Exception:
                    pass
                port = None
            # Live-Markierung SOFORT weg — sonst blockiert "fenix_bridge" den
            # Port für RMP/ACP/WXR/TCAS und reißt den Bridge-Thread nieder.
            clear_live_port_module(port_name)
            release_port_ownership(port_name, "fenix_bridge", quarantine_ms=0)

            busy_like = isinstance(exc, ComPortBusyError) or (
                "Permission" in msg
                or "Zugriff" in msg
                or "Access" in msg
                or "belegt" in msg.lower()
                or "blockiert" in msg.lower()
                or "freigegeben" in msg.lower()
            )
            if busy_like:
                access = (
                    exc.access
                    if isinstance(exc, ComPortBusyError)
                    else describe_com_port_access(port_name)
                )
                retry = 0.05 if runtime.module_name == "Hyd Fuel" else None
                self._handle_com_port_busy(
                    board,
                    runtime_board_id,
                    runtime,
                    port_name,
                    access,
                    retry_s=retry,
                )
                return

            quarantine_ms = (
                0
                if runtime.module_name == "Hyd Fuel"
                else self._note_disconnect_flap(runtime_board_id)
            )
            if quarantine_ms:
                release_port_ownership(
                    port_name,
                    "fenix_bridge",
                    quarantine_ms=quarantine_ms,
                )
            warn_key = f"open-error:{runtime_board_id}:{port_name}"
            now = time.monotonic()
            if now - self._unmapped_log_at.get(warn_key, 0.0) >= 2.0:
                self._unmapped_log_at[warn_key] = now
                self.log_message.emit(f"{runtime.module_name}: {exc}", "error")
            if runtime.module_name != "Hyd Fuel":
                self.pcb_active_changed.emit(runtime_board_id, False)
        except Exception:
            # Jeder andere Fehler nach Open: Handle nicht leaken.
            if port is not None and runtime_board_id not in self._serial_ports:
                try:
                    safe_close_serial(port)
                except Exception:
                    pass
            clear_live_port_module(port_name)
            release_port_ownership(port_name, "fenix_bridge", quarantine_ms=0)
            raise

    def set_local_skip_modules(self, modules: set[str] | frozenset[str]) -> None:
        """Panel Hub: ACP läuft über Sidecar — Bridge öffnet diese COMs nicht."""
        self._local_skip_modules = {str(m).strip() for m in modules if str(m).strip()}

    def _skip_local_usb_connect(self, module_name: str) -> bool:
        if module_name in self._local_skip_modules:
            return True
        if not self._settings.distributed_master_enabled:
            return False
        if module_name in self._settings.distributed_remote_modules:
            return True
        if self._distributed_hub and self._distributed_hub.is_module_claimed(module_name):
            return True
        return False

    def _start_distributed_master(self) -> None:
        if not self._settings.distributed_master_enabled:
            return
        module_map = {
            board.module_name: board.id
            for board in self._boards
            if board.module_name
        }
        remote = self._settings.distributed_remote_modules
        if remote:
            self.log_message.emit(
                "Multi-PC Master aktiv — lokal freigegeben für Agent: "
                + ", ".join(remote),
                "info",
            )

        def _on_connected(agent_id: str, board_map: dict[str, str], modules: list[str]) -> None:
            with self._distributed_events_lock:
                self._distributed_events.append(
                    ("agent_up", agent_id, dict(board_map), list(modules))
                )

        def _on_disconnected(agent_id: str, modules: list[str]) -> None:
            with self._distributed_events_lock:
                self._distributed_events.append(
                    ("agent_down", agent_id, list(modules))
                )

        def _on_log(message: str, level: str) -> None:
            self.log_message.emit(message, level)

        self._distributed_hub = DistributedMasterHub(
            self._settings.distributed_master_port,
            on_agent_connected=_on_connected,
            on_agent_disconnected=_on_disconnected,
            on_log=_on_log,
        )
        self._distributed_hub.set_master_board_map(module_map)
        self._distributed_hub.start()

    def _stop_distributed_master(self) -> None:
        if self._distributed_hub:
            self._distributed_hub.stop()
            self._distributed_hub = None

    def _process_distributed_events(self) -> None:
        with self._distributed_events_lock:
            events = list(self._distributed_events)
            self._distributed_events.clear()
        for event in events:
            if not event:
                continue
            kind = event[0]
            if kind == "agent_up":
                _, _agent_id, board_map, modules = event
                for module_name in modules:
                    board_id = board_map.get(module_name, "")
                    if not board_id or board_id in self._serial_ports:
                        continue
                    port = (
                        self._distributed_hub.get_remote_port(board_id)
                        if self._distributed_hub
                        else None
                    )
                    if port is None:
                        continue
                    self._serial_ports[board_id] = port
                    self._serial_buffers[board_id] = ""
                    runtime = self._runtimes.get(board_id)
                    if runtime:
                        runtime.disco_active = False
                        self.pcb_active_changed.emit(board_id, True)
                        self.log_message.emit(
                            f"{runtime.module_name} per Panel-Agent aktiv (Remote).",
                            "ok",
                        )
                        self._after_panels_attached(single_board_id=board_id)
            elif kind == "agent_down":
                _, _agent_id, modules = event
                for board_id, runtime in list(self._runtimes.items()):
                    if runtime.module_name in modules:
                        if board_id in self._serial_ports:
                            self._disconnect_serial(
                                board_id, "Panel-Agent getrennt"
                            )

    def run(self) -> None:
        self._running = True
        state = BridgeState(running=True, message="Verbinde mit MSFS…")

        for board in self._boards:
            mapping = self._mapping_for_board(board)
            if mapping:
                self._runtimes[board.id] = BoardRuntime.create(board, mapping)

        # Sofort claimen — sonst hängt AutoConnect denselben COM parallel an
        # (OHP-LIGHT „kurz belegt“ / Ghost-Handle), während MSFS noch verbindet.
        self._startup_claimed_ids = frozenset(
            board.id
            for board in self._boards
            if (
                (_bridge_serial_board(board) or board.module_name in _VIRTUAL_BRIDGE_MODULES)
                and (
                    board.usb_connected
                    or bool((board.serial_port or board.last_serial_port or "").strip())
                )
                and not self._skip_local_usb_connect(board.module_name)
            )
        )
        self._startup_claim_until = time.monotonic() + 12.0
        self.state_changed.emit(state)

        msfs_backend = self._try_connect_msfs(state)
        if msfs_backend:
            state.message = "MSFS verbunden — verbinde PCBs…"
            for board_id, runtime in self._runtimes.items():
                if board_id not in self._serial_ports:
                    continue
                if runtime.module_name == "PED-ECAM-SW":
                    if self._pedestal_ac_powered():
                        self._apply_ecam_default_lighting(board_id)
                elif runtime.module_name == "PED-WXR":
                    if self._pedestal_ac_powered():
                        self._apply_wxr_default_lighting(board_id)
            from app.services.wasm_interface_service import WasmInterfaceService

            if (
                getattr(self._sim_backend, "wasm_lvars_ready", False)
                or WasmInterfaceService.instance().is_connected
            ):
                self._setup_output_lvar_push()
        else:
            state.message = "MSFS offline — verbinde PCBs…"
        self.state_changed.emit(state)

        if serial is None:
            self._fail("pyserial fehlt.")
            return

        self._start_distributed_master()

        self._prepare_boards_for_connect()

        # Alte Quarantäne/Owner von vorherigem Crash-Lauf hart weg — sonst
        # starten RMP/ACP sofort wieder in „wartet auf Freigabe / fenix_bridge blockiert“.
        try:
            from app.services.serial_devices import force_release_all_ports

            force_release_all_ports()
            self._port_busy_since.clear()
        except Exception:
            pass

        # Original-Logik wiederherstellen: Nur Boards mit _bridge_serial_board = True berücksichtigen
        # Hard-Rebind: serial_port gesetzt, usb_connected kann kurz false sein — trotzdem öffnen.
        connected_boards = _bridge_connect_order([
            board
            for board in self._boards
            if (
                board.usb_connected
                or bool((board.serial_port or board.last_serial_port or "").strip())
            )
            and (board.serial_port or board.last_serial_port or board.module_name in _VIRTUAL_BRIDGE_MODULES)
            and (_bridge_serial_board(board) or board.module_name in _VIRTUAL_BRIDGE_MODULES)
            and not self._skip_local_usb_connect(board.module_name)
        ])
        for board in connected_boards:
            if not (board.serial_port or "").strip() and (board.last_serial_port or "").strip():
                board.serial_port = board.last_serial_port

        # Ports sofort reservieren — blockiert PCB-Manager-Probes (is_port_blocked_for_probe),
        # bevor der Attach-Loop CreateFile macht. Verhindert COM5/RMP-FO Ghost-Busy.
        for board in connected_boards:
            port = (board.serial_port or board.last_serial_port or "").strip()
            if not port or board.module_name in _VIRTUAL_BRIDGE_MODULES:
                continue
            try:
                acquire_port_ownership(port, "fenix_bridge", force=True)
            except Exception:
                pass

        # Ein Board pro Tick — 5× CreateFile/DTR gleichzeitig = USB-Hub-Reset.
        first_board = True
        for board in connected_boards:
            if board.id in self._serial_ports:
                continue
            if not first_board:
                mapping = self._mapping_for_board(board)
                stagger = (
                    2.5
                    if board.module_name == "RMP-FO"
                    else (1.2 if _is_rmp_module(board.module_name) else 0.8)
                )
                self._rotate_pending_board(board, mapping, delay_s=stagger)
                continue
            first_board = False
            try:
                self._connect_single_board(board, hot=False)
            except (ComPortBusyError, PermissionError, OSError) as exc:
                # Ein belegter RMP/ACP/WXR/TCAS-Port darf die ganze Bridge
                # nicht mehr killen (beobachtet als QThread::run Kritischer Fehler).
                runtime = self._runtimes.get(board.id)
                port_name = (board.serial_port or "").strip()
                if runtime is not None and port_name:
                    clear_live_port_module(port_name)
                    release_port_ownership(port_name, "fenix_bridge", quarantine_ms=0)
                    access = (
                        exc.access
                        if isinstance(exc, ComPortBusyError)
                        else describe_com_port_access(port_name)
                    )
                    self._handle_com_port_busy(
                        board,
                        board.id,
                        runtime,
                        port_name,
                        access,
                    )
                else:
                    self.log_message.emit(
                        f"{getattr(board, 'module_name', '?')}: {exc}",
                        "warn",
                    )

        if not self._serial_ports:
            waiting_remote = (
                self._settings.distributed_master_enabled
                and bool(self._settings.distributed_remote_modules)
            )
            if state.msfs_connected and waiting_remote:
                state.message = (
                    "MSFS verbunden — warte auf Panel-Agent "
                    f"({', '.join(self._settings.distributed_remote_modules)})"
                )
                self.state_changed.emit(state)
                self.log_message.emit(
                    "Kein lokales USB-Panel — Multi-PC: Panel-Agent auf Hardware-PC "
                    "starten (panel_agent.py).",
                    "info",
                )
            elif waiting_remote:
                state.message = (
                    "Warte auf Panel-Agent "
                    f"({', '.join(self._settings.distributed_remote_modules)})"
                )
                self.state_changed.emit(state)
                self.log_message.emit(
                    "Multi-PC Master — Panel-Agent auf Hardware-PC starten.",
                    "info",
                )
            elif state.msfs_connected:
                state.message = "MSFS verbunden — kein USB-Panel (Hardware optional)"
                self.state_changed.emit(state)
                self.log_message.emit(
                    "Kein USB-Panel — Sim-Verbindung bleibt aktiv. "
                    "Hardware später einstecken und Fenix Connect starten.",
                    "info",
                )
            else:
                from app.services.serial_devices import list_serial_ports

                ports = list_serial_ports()
                ecam = next(
                    (rt for rt in self._runtimes.values() if rt.module_name == "PED-ECAM-SW"),
                    None,
                )
                if ecam:
                    last = next(
                        (b.last_serial_port for b in self._boards if b.module_name == "PED-ECAM-SW"),
                        "",
                    )
                    if ports:
                        port_list = ", ".join(p.port for p in ports)
                        msg = (
                            f"Keine PCB per USB verbunden. Sichtbar: {port_list}. "
                            f"Zuletzt ECAM: {last or '?'}. "
                            "USB abziehen, 5 s warten, einstecken, dann „Aktualisieren“."
                        )
                    else:
                        msg = (
                            "Keine PCB per USB verbunden — Windows sieht kein USB-Serial-Gerät. "
                            f"Zuletzt ECAM auf {last or 'COM24'}. "
                            "USB-Datenkabel prüfen, Panel neu einstecken."
                        )
                else:
                    msg = "Keine PCB per USB verbunden."
                
                # Wenn wir WASM-Panels (z.B. arduino_mega) haben, dann nicht abbrechen!
                has_wasm_only_boards = any(rt for rt in self._runtimes.values())
                if not has_wasm_only_boards:
                    self._fail(msg)
                    return
                else:
                    self.log_message.emit("Keine Serial-PCBs verbunden, aber WASM-Panels aktiv.", "info")

        time.sleep(0.02)
        for board_id in self._serial_ports:
            runtime = self._runtimes.get(board_id)
            if runtime:
                runtime.disco_active = False

        self._emit_runtime_state()
        self.log_message.emit("Fenix-Bridge gestartet. Warte auf Hardware-Daten…", "ok")
        self._after_panels_attached()

        board_count = max(1, len(self._serial_ports))
        self._leds_per_tick = max(4, min(20, 80 // board_count))

        last_led_poll = 0.0
        last_pwm_poll = 0.0
        last_rmp_annunc_poll = 0.0
        last_display_poll = 0.0
        last_wxr_bl_poll = 0.0
        last_rmp_disp_poll = 0.0
        from app.services.sim_backend.wasm_push import add_listener

        def _on_wasm_push(live: bool) -> None:
            if live:
                self._wasm_upgrade_pending = True

        self._wasm_push_listener = _on_wasm_push
        add_listener(self._wasm_push_listener)
        self._setup_output_lvar_push()
        crash_message = ""
        try:
            while self._running:
                now = time.monotonic()
                self._process_pending_attachments()
                self._recover_stale_pedestal_ports(now)
                self._reconnect_dropped_pedestal_boards(now)
                
                if self._lvar_push_setup_pending and now - self._lvar_push_setup_at >= 0.35:
                    self._lvar_push_setup_at = now
                    self._setup_output_lvar_push()
                    self._lvar_push_setup_pending = False
                    
                self._process_pending_reconnects()
                self._process_distributed_events()
                self._drain_tcas_sim_queue(max_items=6)
                self._drain_sim_write_queue(max_items=16)
                self._tcas_tick_clr_catchup(now)
                self._tcas_tick_commit_sync(now)
                self._poll_deferred_serial_handshake(now)
                self._poll_deferred_acp_hold(now)
                self._poll_bus_dead_recovery(now)
                self._poll_feltypaede_serial_requests(now)
                self._drain_lvar_queues(max_items=48)
                self._rmp_flush_lvar_pulses(now)
                if self._wasm_upgrade_pending:
                    self._wasm_upgrade_pending = False
                    if getattr(self._sim_backend, "name", "") != "mobiflight_push" or not getattr(
                        self._sim_backend, "wasm_lvars_ready", False
                    ):
                        upgraded = self._try_wasm_upgrade()
                        if upgraded is not None and getattr(
                            upgraded, "wasm_lvars_ready", False
                        ):
                            self._sim_backend = upgraded
                            self._lvars = BackendLvarClient(self._sim_backend)
                            self._hevents = BackendHeventClient(self._sim_backend)
                            self._simvars = BackendSimVarClient(self._sim_backend)
                            self.log_message.emit(
                                "wasm_interface.py verbunden — MF-Lanes "
                                "tcas|rmp|acp|other (Round-Robin).",
                                "ok",
                            )
                            self._setup_output_lvar_push()
                if self._lvars is None and now - self._last_msfs_retry >= 3.0:
                    self._last_msfs_retry = now
                    retry_state = BridgeState(running=True)
                    if self._try_connect_msfs(retry_state, quiet=True):
                        self.state_changed.emit(retry_state)
                        self._sync_tcas_msfs_flags(force=True)
                        self._setup_output_lvar_push()
                        for bid, rt in self._runtimes.items():
                            if bid not in self._serial_ports:
                                continue
                            if not _rmp_outputs_active(rt, now):
                                continue
                            if _is_rmp_module(rt.module_name) and rt.rmp_leds_synced:
                                self._refresh_all_outputs(bid)
                            elif _is_acp_module(rt.module_name):
                                self._refresh_all_leds(bid, force=True)
                                self._acp_sync_backlight(bid)
                            elif rt.module_name == "PED-WXR":
                                self._refresh_all_leds(bid, force=True)
                                self._wxr_sync_backlight(bid)
                            elif rt.module_name == "PED-ECAM-SW":
                                self._ecam_sync_backlight(bid, force=True)
                                if rt.feltypaede_input_state:
                                    self._init_ecam_switch_positions(
                                        bid, rt.feltypaede_input_state
                                    )
                                    rt.ecam_switches_initialized = True
                                    self._sync_ecam_switching_backlight(bid)
                            elif rt.module_name == "Hyd Fuel":
                                self._refresh_all_outputs(bid)
                self._poll_splash_clear(now)
                self._poll_goodbye(now)
                if now - last_led_poll >= 0.008:
                    self._poll_leds()
                    last_led_poll = now
                has_tcas = any(
                    rt.module_name == "ATC-TCAS" and bid in self._serial_ports
                    for bid, rt in self._runtimes.items()
                )
                has_rmp = any(
                    _is_rmp_module(rt.module_name) and bid in self._serial_ports
                    for bid, rt in self._runtimes.items()
                )
                has_acp = any(
                    _is_acp_module(rt.module_name)
                    and self._acp_sidecar_reachable(bid, rt)
                    for bid, rt in self._runtimes.items()
                )
                display_interval = 0.065 if has_rmp else 0.035
                if now - last_display_poll >= display_interval:
                    self._poll_pedestal_ac_power()
                    if has_tcas:
                        self._poll_tcas_displays(fast=self._tcas_display_burst_active())
                    if not self._wasm_output_push_active or has_rmp:
                        self._poll_displays()
                    last_display_poll = now
                if now - self._last_tcas_msfs_sync >= 1.0:
                    self._sync_tcas_msfs_flags()
                    self._last_tcas_msfs_sync = now
                if (has_tcas or has_rmp or has_acp) and now - last_pwm_poll >= 0.15:
                    if has_tcas:
                        self._poll_tcas_integral_backlight()
                    if has_acp:
                        self._poll_acp_backlight()
                    if has_rmp:
                        self._poll_rmp_backlight()
                        if now - last_rmp_annunc_poll >= 0.2:
                            for rmp_id in self._rmp_board_ids():
                                rt = self._runtimes.get(rmp_id)
                                if (
                                    rt
                                    and rt.hardware_ready
                                    and _rmp_outputs_active(rt, now)
                                    and self._rmp_board_needs_live_sync(rmp_id, rt, now)
                                ):
                                    self._rmp_refresh_annunciator_leds(rmp_id)
                            last_rmp_annunc_poll = now
                    if has_tcas:
                        self._poll_tcas_atc_fail_leds()
                        self._poll_tcas_rotary_leds()
                    last_pwm_poll = now
                elif (
                    not has_tcas
                    and self._wasm_output_push_active
                    and now - last_pwm_poll >= 0.15
                ):
                    last_pwm_poll = now
                elif not has_tcas and now - last_pwm_poll >= 0.06:
                    self._poll_pwm()
                    last_pwm_poll = now
                if (
                    not has_tcas
                    and not self._wasm_output_push_active
                    and not self._tcas_display_burst_active()
                    and now - self._last_tcas_display_push >= 3.0
                ):
                    self._push_tcas_display_heartbeat()
                    self._last_tcas_display_push = now
                if now - self._last_tcas_xpndr_poll >= 0.05:
                    self._poll_tcas_xpndr()
                    self._last_tcas_xpndr_poll = now
                self._process_tcas_deferred(now)
                self._poll_tcas_serial_keepalive(now)
                self._flush_tcas_serial_pending()
                self._read_serial_inputs()
                for board_id, runtime in self._runtimes.items():
                    if (
                        runtime.module_name == "ATC-TCAS"
                        and runtime.tcas_maq_mode
                        and board_id in self._serial_ports
                        and runtime.tcas_serial_opened_at > 0
                        and not runtime.tcas_maq_boot_synced
                        and now - runtime.tcas_serial_opened_at >= 6.0
                    ):
                        runtime.tcas_maq_boot_synced = True
                        self._sync_maq_atc_outputs(board_id, force=True, online=True)
                        if not runtime.hardware_ready:
                            self.log_message.emit(
                                "ATC-TCAS: MAQ-Boot abgeschlossen — sende Display/Backlight.",
                                "info",
                            )
                self._poll_ecam_hw_test(now)
                self._poll_ecam_pending_releases(now)
                if now - last_wxr_bl_poll >= 0.05:
                    for wxr_id in self._wxr_board_ids():
                        runtime = self._runtimes.get(wxr_id)
                        if (
                            runtime
                            and not runtime.disco_active
                            and not runtime.hardware_ready
                        ):
                            last_probe = getattr(runtime, "wxr_probe_last_at", 0.0)
                            if now - last_probe >= 2.0:
                                runtime.wxr_probe_last_at = now
                                wxr_port = self._serial_ports.get(wxr_id)
                                if wxr_port:
                                    try:
                                        wxr_port.write(b'{"probe":1}\n')
                                        wxr_port.write(b"REQ;\n")
                                    except (serial.SerialException, OSError):
                                        pass
                    self._poll_wxr_backlight()
                    for cd_id, cd_rt in self._runtimes.items():
                        if (
                            cd_rt.module_name == "CPT-DOOR"
                            and cd_id in self._serial_ports
                        ):
                            self._sync_cpt_door_outputs(cd_id)
                    last_wxr_bl_poll = now
                if has_rmp:
                    for rmp_id in self._rmp_board_ids():
                        rmp_rt = self._runtimes.get(rmp_id)
                        if (
                            rmp_rt
                            and not rmp_rt.hardware_ready
                            and rmp_id in self._serial_ports
                        ):
                            self._rmp_request_ident(rmp_id)
                    self._poll_rmp_display_resync(now)
                    self._poll_rmp_external_freq_sync(now)
                    self._poll_rmp_xfer_resync(now)
                if has_rmp and self._lvars:
                    rmp_disp_iv = (
                        RMP_DISPLAY_POLL_WITH_WASM_SEC
                        if self._wasm_output_push_active
                        else RMP_DISPLAY_POLL_SEC
                    )
                    if now - last_rmp_disp_poll >= rmp_disp_iv:
                        for rmp_id in self._rmp_board_ids():
                            runtime = self._runtimes.get(rmp_id)
                            if (
                                runtime
                                and runtime.hardware_ready
                                and _rmp_outputs_active(runtime, now)
                                and self._rmp_board_needs_live_sync(rmp_id, runtime, now)
                            ):
                                self._refresh_all_displays(rmp_id)
                        last_rmp_disp_poll = now
                self.msleep(1)
        except Exception as exc:
            crash_message = f"Bridge-Fehler: {exc}"
            self.log_message.emit(crash_message, "error")
        finally:
            self._cleanup()
            if crash_message:
                self.state_changed.emit(
                    BridgeState(running=False, message=crash_message)
                )
            else:
                self.state_changed.emit(
                    BridgeState(
                        running=False,
                        message="Gestoppt",
                        msfs_connected=_wasm_interface_connected(),
                    )
                )
                self.log_message.emit("Fenix-Bridge gestoppt.", "info")

    def stop(self) -> None:
        self._shutting_down = True
        self._running = False

    def _runtime_for_panel(
        self, panel_name: str
    ) -> tuple[str | None, BoardRuntime | None]:
        for board_id, runtime in self._runtimes.items():
            if runtime.module_name == panel_name:
                return board_id, runtime
        return None, None

    def release_serial_ports(self) -> None:
        for board_id in list(self._serial_ports.keys()):
            self._diag_set_panel_online(board_id, False)
        skip_hw_off = False
        for board_id, port in list(self._serial_ports.items()):
            runtime = self._runtimes.get(board_id)
            if (
                not skip_hw_off
                and runtime is not None
                and getattr(port, "is_open", False)
            ):
                try:
                    if runtime.module_name == "ATC-TCAS":
                        self._tcas_power_off_hardware(board_id)
                        port.write(b'{"msfs":0}\n')
                    else:
                        self._power_off_panel_hardware(board_id)
                except (serial.SerialException, OSError, AttributeError):
                    pass
                try:
                    time.sleep(0.02)
                except Exception:
                    pass
        for board_id, port in list(self._serial_ports.items()):
            try:
                clear_live_port_module(getattr(port, "port", "") or "")
            except Exception:
                pass
            runtime = self._runtimes.get(board_id)
            quarantine_ms = 0 if runtime and runtime.module_name == "Hyd Fuel" else 700
            release_port_ownership(
                getattr(port, "port", "") or "",
                "fenix_bridge",
                quarantine_ms=quarantine_ms,
            )
            safe_close_serial(port)
        self._serial_ports.clear()
        try:
            from app.services.serial_devices import clear_live_port_registry

            clear_live_port_registry()
        except Exception:
            pass
        self._serial_buffers.clear()
        self._stop_distributed_master()

    def _poll_feltypaede_serial_requests(self, now: float) -> None:
        """Feltypaede/MAQ: REQ — Round-Robin (1 Board/Zyklus, kein USB-Sturm)."""
        felty_boards = [
            (board_id, port)
            for board_id, port in list(self._serial_ports.items())
            if (runtime := self._runtimes.get(board_id)) is not None
            and (
                runtime.module_name in _FELTYPAEDE_PANELS
                or _is_acp_module(runtime.module_name)
                or _is_rmp_module(runtime.module_name)
                or runtime.module_name == "ATC-TCAS"
                or runtime.module_name == "CPT-DOOR"
                or runtime.module_name == "Hyd Fuel"
            )
        ]
        if not felty_boards:
            return
        rr = int(getattr(self, "_felty_req_rr_index", 0) or 0) % len(felty_boards)
        self._felty_req_rr_index = rr + 1
        board_id, port = felty_boards[rr]
        runtime = self._runtimes.get(board_id)
        if not runtime:
            return
        if self._serial_writes_paused(board_id):
            return
        interval = FELTYPAEDE_REQ_INTERVAL_SEC
        if runtime.module_name in _FELTYPAEDE_PANELS:
            if runtime.ecam_push_mode:
                return
        elif _is_acp_module(runtime.module_name):
            if now < float(self._acp_led_write_quiet_until.get(board_id, 0.0) or 0.0):
                return
            interval = ACP_REQ_INTERVAL_SEC
        elif _is_rmp_module(runtime.module_name):
            if now < float(self._usb_bus_calm_until or 0.0):
                return
            backoff = float(self._rmp_attach_backoff_until.get(board_id, 0.0) or 0.0)
            if backoff > now:
                return
            if not runtime.hardware_ready:
                interval = 0.2
            else:
                interval = RMP_REQ_INTERVAL_SEC
        elif runtime.module_name == "ATC-TCAS":
            if not runtime.tcas_maq_mode:
                return
        elif runtime.module_name == "CPT-DOOR":
            pass
        elif runtime.module_name == "Hyd Fuel":
            interval = 0.35
        else:
            return
        last = self._last_feltypaede_req.get(board_id, 0.0)
        if last > 0.0 and now - last < interval:
            return
        self._last_feltypaede_req[board_id] = now
        try:
            if not getattr(port, "is_open", False):
                return
            if runtime.module_name == "Hyd Fuel":
                if not runtime.hardware_ready:
                    guarded_write_nowait(port, b'{"probe":1}\n')
                guarded_write_nowait(port, b"REQ;\n")
            elif _is_rmp_module(runtime.module_name):
                guarded_write_nowait(port, b"REQ;\n")
            elif _is_acp_module(runtime.module_name):
                if not runtime.hardware_ready:
                    guarded_write_nowait(port, b"REQ;\nVER;\nSTATE:01;\n")
                else:
                    last_state = self._last_acp_ver_poke.get(board_id, 0.0)
                    if now - last_state >= 0.5:
                        self._last_acp_ver_poke[board_id] = now
                        guarded_write_nowait(port, b"REQ;\nSTATE:01;\n")
                    else:
                        guarded_write_nowait(port, b"REQ;\n")
            else:
                guarded_write_nowait(port, b"REQ;\n")
        except (serial.SerialException, OSError, PermissionError):
            pass

    def _diag_panel_meta(self, board_id: str) -> tuple[str, str]:
        runtime = self._runtimes.get(board_id)
        panel = runtime.module_name if runtime else "?"
        port = self._serial_ports.get(board_id)
        port_name = getattr(port, "port", "") if port else ""
        return panel, str(port_name or "")

    def _diag_set_panel_online(self, board_id: str, online: bool) -> None:
        panel, port_name = self._diag_panel_meta(board_id)
        if panel == "?":
            return
        from app.services.serial_diag import set_panel_online

        set_panel_online(panel, port=port_name, online=online)

    def _diag_serial_rx(self, board_id: str, line: str) -> None:
        panel, port_name = self._diag_panel_meta(board_id)
        runtime = self._runtimes.get(board_id)
        if runtime and _is_acp_module(runtime.module_name):
            stripped = line.strip()
            if stripped.startswith("IDENT:"):
                pass
            elif stripped.startswith("MUX") or stripped.startswith("STATE:"):
                return
        from app.services.serial_diag import record_rx

        record_rx(panel, port_name, line)

    def _diag_serial_tx(self, board_id: str, payload: str | bytes) -> None:
        if isinstance(payload, bytes):
            text = payload.decode("utf-8", errors="replace")
        else:
            text = str(payload)
        panel, port_name = self._diag_panel_meta(board_id)
        from app.services.serial_diag import record_tx

        record_tx(panel, port_name, text)

    def _read_serial_inputs(self) -> None:
        # RMP/TCAS zuerst drainen (USB-Overflow verliert sonst Encoder-Detents),
        # innerhalb einer Stufe Round-Robin (ACP ↔ ACP-FO fair).
        port_items = list(self._serial_ports.items())
        if not port_items:
            return

        def _read_tier(board_id: str) -> int:
            rt = self._runtimes.get(board_id)
            if rt is None:
                return 3
            if _is_rmp_module(rt.module_name):
                return 0
            if rt.module_name == "ATC-TCAS":
                return 1
            if _is_acp_module(rt.module_name):
                return 2
            return 3

        tiers: dict[int, list[tuple[str, object]]] = {}
        for item in port_items:
            tiers.setdefault(_read_tier(item[0]), []).append(item)
        rr = int(getattr(self, "_serial_read_rr_index", 0) or 0)
        self._serial_read_rr_index = rr + 1
        ordered: list[tuple[str, object]] = []
        for tier in sorted(tiers.keys()):
            group = tiers[tier]
            if len(group) <= 1:
                ordered.extend(group)
                continue
            start = rr % len(group)
            ordered.extend(group[start:] + group[:start])
        current_tier: int | None = None
        tier_deadline = 0.0
        for board_id, port in ordered:
            try:
                if not getattr(port, "is_open", False):
                    self._disconnect_serial(board_id, "COM-Port geschlossen")
                    continue
                tier = _read_tier(board_id)
                if tier != current_tier:
                    current_tier = tier
                    tier_deadline = time.monotonic() + float(
                        _SERIAL_TIER_BUDGET_S.get(tier, 0.001)
                    )
                elif time.monotonic() >= tier_deadline:
                    # Budget der Familie aufgebraucht — Rest nächste Loop-Iteration.
                    continue
                # Gleiches MUX-Budget für alle Panels — kein ACP-Drossel-/Schutz.
                mux_budget = _SERIAL_MUX_LINES_PER_BOARD_PER_LOOP
                while True:
                    try:
                        # guarded_in_waiting() statt port.in_waiting: die
                        # native in_waiting-Property ruft intern
                        # ClearCommError() DIREKT auf dem Handle auf --
                        # ungesichert von diesem Bridge-Thread aus waere das
                        # eine Race-Condition gegen den dedizierten
                        # I/O-Worker-Thread desselben Handles (siehe
                        # Docstring von guarded_in_waiting() in
                        # serial_devices.py). Betraf bisher JEDES Board in
                        # JEDER ~1ms-Loop-Iteration.
                        waiting = guarded_in_waiting(port)
                    except (OSError, PermissionError, serial.SerialException):
                        break
                    chunk = ""
                    if waiting:
                        chunk = port.read(waiting).decode("utf-8", errors="replace")
                        if chunk:
                            runtime = self._runtimes.get(board_id)
                            if runtime is not None:
                                runtime.serial_last_rx_at = time.monotonic()
                            #region debug-point acp-serial-read
                            if runtime is not None and _is_acp_module(runtime.module_name):
                                now_dbg = time.monotonic()
                                last_dbg = self._acp_debug_read_logged_at.get(board_id, 0.0)
                                if now_dbg - last_dbg >= 5.0:
                                    self._acp_debug_read_logged_at[board_id] = now_dbg
                                    debug_event(
                                        "acp.serial.read",
                                        board_id=str(board_id),
                                        port=str(getattr(port, "port", "")),
                                        bytes_read=int(len(chunk)),
                                        hardware_ready=bool(runtime.hardware_ready),
                                        preview=str(chunk[:80]),
                                    )
                            #endregion
                    buffer = self._serial_buffers.get(board_id, "") + chunk
                    # Wichtig: Restpuffer auch bei waiting==0 abarbeiten.
                    # Sonst bleiben MUX/Tasten nach Budget-Limit liegen und das
                    # Panel wirkt tot (bzw. ACP-FO wird fälschlich als Zombie getrennt).
                    if not buffer:
                        break
                    button_lines: list[str] = []
                    other_lines: list[str] = []
                    analog_count = 0
                    mux_count = 0
                    line_budget = _SERIAL_LINES_PER_BOARD_PER_LOOP
                    while "\n" in buffer:
                        line, buffer = buffer.split("\n", 1)
                        line = line.strip()
                        if not line:
                            continue
                        if (
                            '"device"' in line
                            and '"state"' in line
                            and '"value"' not in line
                        ):
                            button_lines.append(line)
                        else:
                            # Analog/Status-Zeilen: max. 8 pro Board pro Loop-Iteration.
                            # Verhindert Bridge-Flut bei floating ADC oder Poti-Burst.
                            if ('"analog"' in line or '"value"' in line) and not (
                                '"device"' in line and '"state"' in line
                            ):
                                analog_count += 1
                                if analog_count > 8:
                                    # Rest im Buffer lassen für nächste Iteration
                                    buffer = line + "\n" + buffer
                                    break
                            if line.startswith("MUX") or (
                                '"device"' in line and "MUX" in line
                            ):
                                mux_count += 1
                                if mux_count > mux_budget:
                                    buffer = line + "\n" + buffer
                                    break
                            line_budget -= 1
                            if line_budget <= 0:
                                buffer = line + "\n" + buffer
                                break
                            other_lines.append(line)
                    for line in button_lines + other_lines:
                        rt = self._runtimes.get(board_id)
                        if (
                            rt is not None
                            and rt.module_name == "ATC-TCAS"
                            and self._tcas_suppress_due_to_pedestal_crosstalk()
                        ):
                            continue
                        if (
                            rt is not None
                            and rt.module_name in PEDESTAL_CROSSTALK_PANELS
                            and self._suppress_panel_inputs_due_to_crosstalk(board_id)
                            and not _is_panel_serial_handshake_line(line)
                        ):
                            if rt.module_name == "ATC-TCAS" and (
                                is_feltypaede_status_line(line)
                                or is_feltypaede_push_line(line)
                            ):
                                self._handle_feltypaede_status_line(board_id, line)
                            continue
                        self._diag_serial_rx(board_id, line)
                        self._handle_input_line(line, board_id)
                    self._serial_buffers[board_id] = buffer
                    # Immer nur ein Drain-Pass pro Board pro Loop — sonst kann ACP-USB
                    # den Thread monopolisieren (RMP/TCAS „Hänger“).
                    break
                runtime = self._runtimes.get(board_id)
                if runtime is not None:
                    runtime.serial_error_count = 0
            except (serial.SerialException, OSError, PermissionError) as exc:
                msg = str(exc)
                if "Permission" in msg or "Zugriff" in msg or "Access" in msg:
                    runtime = self._runtimes.get(board_id)
                    if runtime is not None:
                        runtime.serial_error_count = getattr(runtime, "serial_error_count", 0) + 1
                        if runtime.serial_error_count < 8:
                            continue
                self._disconnect_serial(board_id, str(exc))

    # Schwelle fuer _note_serial_write_failure(): erst ab so vielen FOLGENDEN
    # (nicht durch einen erfolgreichen Write unterbrochenen) Fehlschlaegen wird
    # der Port als wirklich tot betrachtet und getrennt. EIN Write-Timeout ist
    # bei USB-Hubs mit vielen gleichzeitig aktiven Panels (RMP/ACP/TCAS/MCDU/
    # EFB) normaler Bus-Jitter -- sofortiges Trennen bei jedem einzelnen Blip
    # hat die Panels erst richtig instabil gemacht (staendiges Auf-/Zutrennen
    # statt eines einzelnen uebersprungenen Kommandos).
    # Write-Timeout nach Open ist Normal (Pro Micro bootet) — nie nach 3 Blips
    # trennen (hat RMP-FO in Reconnect-Sturm + USB-Ding getrieben).
    _SERIAL_WRITE_FAIL_THRESHOLD = 20
    _SERIAL_WRITE_FAIL_THRESHOLD_ACP = 24
    _SERIAL_WRITE_FAIL_THRESHOLD_USB_BUS = 40
    _USB_BUS_CALM_SECONDS = 12.0

    @staticmethod
    def _serial_exc_is_usb_bus_error(exc: BaseException) -> bool:
        cur: BaseException | None = exc
        seen: set[int] = set()
        while cur is not None and id(cur) not in seen:
            seen.add(id(cur))
            winerror = getattr(cur, "winerror", None)
            if winerror in (22, 31, 1167, 121):
                return True
            text = str(cur).lower()
            if (
                "erkennt den befehl nicht" in text
                or "bad command" in text
                or "device not functioning" in text
                or "gerät funktioniert nicht" in text
                or "the device does not recognize" in text
            ):
                return True
            cur = cur.__cause__ or getattr(cur, "__context__", None)
        return False

    @staticmethod
    def _serial_exc_is_write_timeout(exc: BaseException) -> bool:
        if isinstance(exc, HardOpenTimeout):
            return True
        text = str(exc).lower()
        return "write timeout" in text or "nicht zurueckgekehrt" in text

    def _serial_in_write_grace(self, board_id: str, runtime: BoardRuntime | None) -> bool:
        now = time.monotonic()
        quiet = float(self._serial_quiet_until.get(board_id, 0.0) or 0.0)
        if now < quiet:
            return True
        if runtime is not None and now < float(runtime.serial_write_grace_until or 0.0):
            return True
        return False

    def _serial_writes_paused(self, board_id: str, *, acp_led_write: bool = False) -> bool:
        """True = keine App-Writes (Boot-Pause, Hub-Freeze oder totes Handle)."""
        if board_id in self._serial_bus_dead:
            return True
        # ACP LED/BL/AN: nie durch fremdes Panel (RMP winerror 22) oder Boot-Quiet blockieren.
        if acp_led_write:
            return False
        now = time.monotonic()
        return now < float(self._serial_quiet_until.get(board_id, 0.0) or 0.0)

    def _mark_serial_bus_dead(
        self, board_id: str, runtime: BoardRuntime | None, exc: BaseException
    ) -> None:
        """winerror 22: Handle sofort schließen, Hub einfrieren, 1× Recovery."""
        now = time.monotonic()
        label = runtime.module_name if runtime else board_id
        already = board_id in self._serial_bus_dead
        self._serial_bus_dead.add(board_id)
        self._serial_hub_freeze_until = max(self._serial_hub_freeze_until, now + 2.0)
        calm_s = 15.0 if runtime and _is_rmp_module(runtime.module_name) else 8.0
        self._usb_bus_calm_until = max(self._usb_bus_calm_until, now + calm_s)
        if self._lvars and runtime and _is_rmp_module(runtime.module_name):
            self._rmp_attach_backoff_until[board_id] = now + 35.0
        port = self._serial_ports.pop(board_id, None)
        if port is not None:
            try:
                clear_live_port_module(getattr(port, "port", "") or "")
            except Exception:
                pass
            try:
                release_port_ownership(
                    getattr(port, "port", "") or "",
                    "fenix_bridge",
                    quarantine_ms=2500,
                )
            except Exception:
                pass
            safe_close_serial(port)
        if runtime is not None:
            runtime.hardware_ready = False
            runtime.serial_write_fail_count = 0
        self._serial_quiet_until.pop(board_id, None)
        self._serial_handshake_due_at.pop(board_id, None)
        # Ein Recovery nach Hub-Ruhe — kein Schreib-Sturm auf totem Handle.
        self._serial_bus_recover_at[board_id] = self._serial_hub_freeze_until + 0.4
        if not already and board_id not in self._serial_bus_dead_logged:
            self._serial_bus_dead_logged.add(board_id)
            self.log_message.emit(
                f"{label}: USB-Handle tot ({exc}) — Hub-Pause, "
                "ein Reconnect nach Ruhe (keine weiteren Writes).",
                "warn",
            )
            self.pcb_active_changed.emit(board_id, False)

    def _poll_deferred_serial_handshake(self, now: float) -> None:
        due = [
            board_id
            for board_id, at in list(self._serial_handshake_due_at.items())
            if now >= at and board_id in self._serial_ports
        ]
        for board_id in due:
            self._serial_handshake_due_at.pop(board_id, None)
            if self._serial_writes_paused(board_id):
                self._serial_handshake_due_at[board_id] = now + 0.4
                continue
            port = self._serial_ports.get(board_id)
            runtime = self._runtimes.get(board_id)
            if port is None or runtime is None:
                continue
            if _is_acp_module(runtime.module_name):
                self._setup_acp_annu_output_push()
                self._setup_output_lvar_push()
                if not runtime.hardware_ready:
                    try:
                        guarded_write_nowait(port, b"REQ;\nVER;\nSTATE:01;\n")
                    except Exception as exc:
                        self.log_message.emit(
                            f"{runtime.module_name}: Handshake REQ fehlgeschlagen ({exc})",
                            "warn",
                        )
                self._acp_log_annu_diag(
                    board_id,
                    "Handshake OK — Output-Push neu",
                    force=True,
                )
                if not runtime.acp_connect_hold_logged:
                    self._acp_hold_backlight_on(board_id)
                continue
            if runtime.hardware_ready:
                continue
            try:
                if _is_rmp_module(runtime.module_name):
                    # Kein VER — zeigt 5s Firmware-Text und flackert die Frequenz weg.
                    if runtime.hardware_ready or runtime.rmp_maq_mode:
                        guarded_write_nowait(port, b"REQ;\nSTATE:01;\n")
                    else:
                        guarded_write_nowait(port, b"REQ;\nVER;\nSTATE:01;\n")
                elif runtime.module_name == "CPT-DOOR":
                    guarded_write_nowait(port, b"VER;\nREQ;\n")
                elif runtime.module_name == "PED-WXR":
                    guarded_write_nowait(port, b'{"probe":1}\nREQ;\n')
                elif runtime.module_name == "Hyd Fuel":
                    guarded_write_nowait(port, b'{"probe":1}\nREQ;\n')
            except Exception as exc:
                self._note_serial_write_failure(board_id, runtime, exc)

    def _poll_deferred_acp_hold(self, now: float) -> None:
        for board_id, runtime in self._runtimes.items():
            if not _is_acp_module(runtime.module_name):
                continue
            if board_id not in self._serial_ports:
                continue
            due = float(getattr(runtime, "acp_bl_hold_deferred_at", 0.0) or 0.0)
            if due <= 0.0 or now < due:
                continue
            if not self._pedestal_rmp_stable_for_acp():
                runtime.acp_bl_hold_deferred_at = now + 1.5
                continue
            runtime.acp_bl_hold_deferred_at = 0.0
            self._acp_hold_backlight_on(board_id)

    def _poll_bus_dead_recovery(self, now: float) -> None:
        if now < self._serial_hub_freeze_until:
            return
        for board_id, at in list(self._serial_bus_recover_at.items()):
            if now < at:
                continue
            self._serial_bus_recover_at.pop(board_id, None)
            self._serial_bus_dead.discard(board_id)
            self._serial_bus_dead_logged.discard(board_id)
            board = next((b for b in self._boards if b.id == board_id), None)
            if board is None:
                continue
            if board_id in self._serial_ports:
                continue
            if _is_rmp_module(board.module_name):
                backoff = float(
                    self._rmp_attach_backoff_until.get(board_id, 0.0) or 0.0
                )
                if now < backoff:
                    self._serial_bus_recover_at[board_id] = backoff
                    continue
            self._requeue_board_attach(board, delay_s=0.2)
            runtime = self._runtimes.get(board_id)
            label = runtime.module_name if runtime else board.module_name
            self.log_message.emit(
                f"{label}: USB-Recovery — erneuter Connect…",
                "info",
            )

    def _note_serial_write_success(self, runtime: BoardRuntime | None) -> None:
        if runtime is not None:
            runtime.serial_write_fail_count = 0
            self._serial_bus_err_streak.pop(runtime.board_id, None)

    def _note_serial_write_failure(
        self, board_id: str, runtime: BoardRuntime | None, exc: BaseException
    ) -> None:
        now = time.monotonic()
        label = runtime.module_name if runtime else board_id
        if board_id in self._serial_bus_dead:
            return
        # Direkt nach Open: Pro Micro bootet — Timeouts erwartbar, kein Zaehlen.
        if self._serial_in_write_grace(board_id, runtime):
            return
        bus_err = self._serial_exc_is_usb_bus_error(exc)
        if bus_err:
            streak = int(self._serial_bus_err_streak.get(board_id, 0) or 0) + 1
            self._serial_bus_err_streak[board_id] = streak
            now = time.monotonic()
            if streak < 2 and now < float(self._usb_bus_calm_until or 0.0) + 8.0:
                self._serial_hub_freeze_until = max(
                    self._serial_hub_freeze_until, now + 0.6
                )
                return
            self._mark_serial_bus_dead(board_id, runtime, exc)
            return
        write_to = self._serial_exc_is_write_timeout(exc)
        # Write-Timeout: Port offen lassen, nicht disconnecten.
        if write_to:
            if runtime is not None:
                runtime.serial_write_fail_count += 1
                fail_count = runtime.serial_write_fail_count
            else:
                fail_count = 1
            # Nur selten loggen — bei Hub-Last sonst alle paar Sekunden Spam.
            if fail_count == 1 or fail_count == 20 or fail_count % 40 == 0:
                self.log_message.emit(
                    f"{label}: Serial-Write Timeout ({fail_count}x) — "
                    "USB-Last, Port bleibt offen.",
                    "info",
                )
            return
        if runtime is not None:
            runtime.serial_write_fail_count += 1
            fail_count = runtime.serial_write_fail_count
        else:
            fail_count = 1
        threshold = self._SERIAL_WRITE_FAIL_THRESHOLD
        if fail_count < threshold:
            if fail_count == 1 or fail_count % 8 == 0:
                self.log_message.emit(
                    f"{label}: Serial-Write kurz fehlgeschlagen ({exc}) — "
                    f"({fail_count}/{threshold}), noch kein Disconnect.",
                    "info",
                )
            return
        self.log_message.emit(
            f"{label}: Serial-Write wiederholt fehlgeschlagen ({exc}, {fail_count}x) — "
            "Port wird neu verbunden.",
            "warn",
        )
        if runtime is not None:
            runtime.serial_write_fail_count = 0
        self._disconnect_serial(board_id, str(exc))

    # Nach so vielen Disconnects binnen _DISCONNECT_FLAP_WINDOW_S gilt ein
    # Board als "flappend" (Reset-/Bootloop, kaputtes USB-Kabel/Hub-Port) --
    # die Quarantaene waechst dann progressiv statt konstant 700ms zu bleiben.
    _DISCONNECT_FLAP_WINDOW_S = 60.0
    _DISCONNECT_FLAP_QUARANTINE_MS = (700, 700, 2000, 5000, 15000, 30000)

    def _note_disconnect_flap(self, board_id: str) -> int:
        """Zaehlt Disconnects pro Board binnen eines Zeitfensters und liefert
        die passende (progressiv laengere) Quarantaene in ms zurueck.

        HINTERGRUND: ein Board, das auf Firmware-/Hardware-Ebene staendig
        neu bootet (beobachtet als abwechselnd v1.1/v2.1-IDENT-Strings vom
        selben ACP ueber mehrere Minuten), erzeugt mit der festen 700ms-
        Quarantaene einen endlosen, sehr schnellen Disconnect/Reconnect-
        Sturm -- das haelt die Bridge minutenlang unter Dauerlast mit
        Write-Retries/Reopen-Versuchen fuer ein Board, das ohnehin nicht
        stabil wird, bis das defekte USB-Kabel/der Hub-Port getauscht wird.
        Diese Dauerlast erhoehte messbar die Wahrscheinlichkeit weiterer
        nativer Abstuerze (siehe crash_last.log). Ab dem 3. Flap binnen
        60s wird die Pause schrittweise laenger, damit ein einzelnes
        instabiles Board nicht die ganze App destabilisiert.
        """
        now = time.monotonic()
        window_start = self._disconnect_flap_window_start.get(board_id, 0.0)
        if now - window_start > self._DISCONNECT_FLAP_WINDOW_S:
            self._disconnect_flap_window_start[board_id] = now
            self._disconnect_flap_count[board_id] = 1
        else:
            self._disconnect_flap_count[board_id] = (
                self._disconnect_flap_count.get(board_id, 0) + 1
            )
        count = self._disconnect_flap_count[board_id]
        idx = min(count - 1, len(self._DISCONNECT_FLAP_QUARANTINE_MS) - 1)
        quarantine_ms = self._DISCONNECT_FLAP_QUARANTINE_MS[idx]
        if count >= 3:
            self.log_message.emit(
                f"Board flappt ({count}x Disconnect binnen "
                f"{self._DISCONNECT_FLAP_WINDOW_S:.0f}s) — Quarantaene auf "
                f"{quarantine_ms} ms erhoeht (USB-Kabel/Hub-Port pruefen).",
                "warn",
            )
        return quarantine_ms

    def _disconnect_serial(self, board_id: str, reason: str) -> None:
        runtime = self._runtimes.get(board_id)
        #region debug-point acp-disconnect
        if runtime and _is_acp_module(runtime.module_name):
            debug_event(
                "acp.disconnect",
                board_id=str(board_id),
                reason=str(reason),
                hardware_ready=bool(runtime.hardware_ready),
                had_port=bool(board_id in self._serial_ports),
            )
        #endregion
        if runtime:
            runtime.hardware_ready = False
            runtime.serial_last_rx_at = 0.0
            runtime.rmp_maq_mode = False
            runtime.rmp_firmware_version = ""
            runtime.rmp_ident_retry_at = 0.0
            runtime.rmp_ident_wait_since = 0.0
            runtime.rmp_display_resync_at = 0.0
            runtime.rmp_display_resync_done = False
            runtime.rmp_display_resync_base_at = 0.0
            runtime.rmp_display_resync_phase = 0
            runtime.rmp_local_hz.clear()
            runtime.rmp_encoder_edit_until = 0.0
            runtime.rmp_encoder_last_step_at = 0.0
            runtime.rmp_momentary_led.clear()
            runtime.disco_active = False
            runtime.wxr_backlight_init_done = False
            runtime.acp_backlight_init_done = False
            runtime.acp_lighting_confirmed = False
            runtime.acp_last_sr_mask_sent = -1
            runtime.button_edge_state.clear()
            runtime.button_last_at.clear()
            runtime.button_burst_at.clear()
            runtime.button_burst_suppress_until.clear()
            self._wxr_light_samples.clear()
            self._wxr_light_active_key = None
        self._tcas_startup_resync_due_at.pop(board_id, None)
        self._tcas_startup_resync_attempts.pop(board_id, None)
        port = self._serial_ports.pop(board_id, None)
        self._serial_buffers.pop(board_id, None)
        self._serial_quiet_until.pop(board_id, None)
        if port is not None:
            try:
                clear_live_port_module(getattr(port, "port", "") or "")
            except Exception:
                pass
            quarantine_ms = (
                0
                if runtime and runtime.module_name == "Hyd Fuel"
                else self._note_disconnect_flap(board_id)
            )
            release_port_ownership(
                getattr(port, "port", "") or "",
                "fenix_bridge",
                quarantine_ms=quarantine_ms,
            )
        safe_close_serial(port)
        if runtime:
            panel, port_name = self._diag_panel_meta(board_id)
            from app.services.serial_diag import record_error, set_panel_online

            record_error(panel, port_name, reason)
            set_panel_online(panel, port=port_name, online=False)
        self.pcb_active_changed.emit(board_id, False)
        runtime_dc = self._runtimes.get(board_id)
        if runtime_dc and runtime_dc.module_name == "CPT-DOOR":
            self._sync_virtual_flood_lt_active()
        self.log_message.emit(f"Serial getrennt: {reason}", "error")
        self._emit_runtime_state()
        # Pedestal-Panels automatisch wieder anhängen — sonst bleibt z.B. ACP-FO
        # nach Write-Timeout tot, bis die ganze App neu startet.
        board = next((b for b in self._boards if b.id == board_id), None)
        if board is not None and (
            _is_acp_module(board.module_name)
            or _is_rmp_module(board.module_name)
            or board.module_name in {"CPT-DOOR", "ATC-TCAS", "PED-WXR", "PED-ECAM-SW"}
        ):
            port_name = (board.serial_port or board.last_serial_port or "").strip()
            if port_name:
                # Nach Hub-Reset nicht sofort wieder öffnen (DTR → erneutes Doing).
                delay_s = 1.2
                calm_left = self._usb_bus_calm_until - time.monotonic()
                if calm_left > 0:
                    delay_s = max(delay_s, calm_left + 0.5)
                reason_l = str(reason).lower()
                if (
                    "erkennt den befehl nicht" in reason_l
                    or "bad command" in reason_l
                    or "device not functioning" in reason_l
                ):
                    delay_s = max(delay_s, 5.0)
                self._requeue_board_attach(board, delay_s=delay_s)
                self.log_message.emit(
                    f"{board.module_name}: erneuter Verbindungsversuch ({port_name})…",
                    "info",
                )

    def _recover_stale_pedestal_ports(self, now: float) -> None:
        """ACP ruhig → nur REQ-Poke. Nie Close/Reopen (Windows-USB-„Doing“ / Reset)."""
        last = getattr(self, "_stale_port_scan_at", 0.0)
        if now - last < 2.0:
            return
        self._stale_port_scan_at = now
        poke_after_s = 15.0
        for board_id, port in list(self._serial_ports.items()):
            runtime = self._runtimes.get(board_id)
            if runtime is None or not _is_acp_module(runtime.module_name):
                continue
            if not runtime.hardware_ready:
                continue
            # Unverarbeitete Zeilen zählen als lebendig.
            if (self._serial_buffers.get(board_id) or "").strip():
                runtime.serial_last_rx_at = now
                continue
            last_rx = float(runtime.serial_last_rx_at or 0.0)
            if last_rx <= 0.0:
                runtime.serial_last_rx_at = now
                continue
            quiet_s = now - last_rx
            if quiet_s < poke_after_s:
                continue
            poke_key = f"stale-poke:{board_id}"
            if now - self._unmapped_log_at.get(poke_key, 0.0) < 12.0:
                continue
            self._unmapped_log_at[poke_key] = now
            try:
                if getattr(port, "is_open", False):
                    port.write(b"REQ;\n")
                    self.log_message.emit(
                        f"{runtime.module_name}: still seit {quiet_s:.0f}s — "
                        "REQ-Poke (kein Disconnect, kein USB-Reset).",
                        "info",
                    )
            except Exception:
                pass

    def _reconnect_dropped_pedestal_boards(self, now: float) -> None:
        """Boards die usb_connected sind aber keinen offenen Port haben → Attach."""
        last = getattr(self, "_dropped_board_scan_at", 0.0)
        if now - last < 2.5:
            return
        self._dropped_board_scan_at = now
        pending_ids = self.pending_attach_board_ids()
        for board in self._boards:
            if board.id in self._serial_ports:
                continue
            if board.id in pending_ids:
                continue
            if not board.usb_connected:
                continue
            if self._skip_local_usb_connect(board.module_name):
                continue
            if _is_rmp_module(board.module_name):
                backoff = float(
                    self._rmp_attach_backoff_until.get(board.id, 0.0) or 0.0
                )
                if now < backoff:
                    continue
            if not (_bridge_serial_board(board) or board.module_name in _VIRTUAL_BRIDGE_MODULES):
                continue
            if board.module_name in _VIRTUAL_BRIDGE_MODULES:
                continue
            port_name = (board.serial_port or board.last_serial_port or "").strip()
            if not port_name:
                continue
            if not (
                _is_acp_module(board.module_name)
                or _is_rmp_module(board.module_name)
                or board.module_name in {"CPT-DOOR", "ATC-TCAS", "PED-WXR", "PED-ECAM-SW"}
            ):
                continue
            warn_key = f"drop-reconnect:{board.id}"
            if now - self._unmapped_log_at.get(warn_key, 0.0) >= 8.0:
                self._unmapped_log_at[warn_key] = now
                self.log_message.emit(
                    f"{board.module_name}: Port {port_name} offline — hänge erneut an…",
                    "warn",
                )
            self._requeue_board_attach(board, delay_s=0.35)

    def _runtime_seat_tag(self, runtime: BoardRuntime) -> str:
        seat = (getattr(runtime.mapping, "pilot_seat", None) or "").strip().upper()
        if not seat:
            return ""
        label = (getattr(runtime.mapping, "seat_label", None) or "").strip()
        if label:
            return f" [{label}]"
        if seat == "CPT":
            return " [Captain]"
        if seat == "FO":
            return " [First Officer]"
        return f" [{seat}]"

    def _log_sim_ok(
        self,
        runtime: BoardRuntime,
        mapping_name: str,
        *,
        detail: str = "",
    ) -> None:
        key = f"{runtime.board_id}:{mapping_name}:{detail}"
        now = time.monotonic()
        if now - self._sim_log_dedupe_at.get(key, 0.0) < SIM_LOG_DEDUPE_SEC:
            return
        self._sim_log_dedupe_at[key] = now
        seat = self._runtime_seat_tag(runtime)
        suffix = f" ({detail})" if detail else ""
        self.log_message.emit(
            f"Sim >>> {runtime.module_name}{seat}/{mapping_name}{suffix}",
            "ok",
        )

    def _rmp_execute_button(
        self,
        board_id: str,
        runtime: BoardRuntime,
        mapping: InputMapping,
        *,
        pressed: bool,
    ) -> None:
        """Direktpfad — Fenix S_PED_RMP* per Python-Impuls (0→1→0), nicht WASM-Calc."""
        cmd_on = _normalized_action(mapping.action_on)
        cmd_off = _normalized_action(mapping.action_off)
        if not pressed and cmd_on and cmd_on == cmd_off:
            return
        if pressed:
            self._log_hw_input(runtime, mapping.hardware_name or mapping.name, mapping.name)
            self._note_rmp_hw_activity(board_id)
        action = mapping.action_on if pressed else mapping.action_off
        if not _normalized_action(action):
            return
        if not _should_process_input(mapping, pressed):
            return
        if pressed and self._rmp_clears_xfer_hold(mapping):
            self._rmp_clear_xfer_hold(runtime)
        momentary = self._rmp_is_momentary_annunciator(mapping)
        if momentary:
            self._rmp_set_momentary_annunciator_led(
                board_id, runtime, mapping, pressed
            )
        elif pressed and self._rmp_is_channel_input(mapping):
            self._rmp_optimistic_channel_leds(board_id, runtime, mapping)
        elif pressed and "XFER" in (mapping.name or "").upper():
            self._rmp_optimistic_xfer_displays(board_id, runtime)
        if not self._rmp_wasm_connected():
            self.log_message.emit(
                f"{runtime.module_name}: Taste {mapping.name} — MSFS/WASM nicht verbunden.",
                "warn",
            )
            return
        if self._rmp_dispatch_fenix_action(runtime, mapping, pressed=pressed):
            # Release von ++/XFER ist No-Op — nicht als zweites „Sim >>>“ loggen.
            if pressed:
                self._log_sim_ok(runtime, mapping.name)
                ann_key = _rmp_mapping_annunciator_key(mapping.name or "")
                if ann_key in ("ADF", "ILS", "MLS"):
                    self._rmp_refresh_annunciator_leds(board_id, force=True)
        elif pressed:
            self.log_message.emit(
                f"{runtime.module_name}: Sim fehlgeschlagen: {mapping.name} — MSFS/WASM verbunden?",
                "warn",
            )

    def _rmp_dispatch_fenix_action(
        self,
        runtime: BoardRuntime,
        mapping: InputMapping,
        *,
        pressed: bool,
    ) -> bool:
        from app.services.rmp_mf_writer import (
            RMP_BUTTON_MIN_HOLD_SEC,
            fenix_rmp_begin_pulse,
            fenix_rmp_decrement,
            fenix_rmp_increment,
            fenix_rmp_set_literal,
        )

        action = mapping.action_on if pressed else mapping.action_off
        command = _normalized_action(action)
        if not command:
            return False
        target = _extract_write_lvar(command)
        if not target:
            return _send_calc_action(self._sim_backend, command)

        upper = target.upper()
        is_fenix_rmp = "PED_RMP" in upper or upper.startswith("L:E_PED_RMP")
        if not is_fenix_rmp:
            return _send_calc_action(self._sim_backend, command)

        # Captain (RMP1) und FO (RMP2) strikt getrennt — kein Kreuzschreiben.
        if not _rmp_lvar_belongs_to_runtime(target, runtime):
            warn_key = f"{id(runtime)}:btn:wrong-profile:{target}"
            now = time.monotonic()
            if now - self._unmapped_log_at.get(warn_key, 0.0) >= 8.0:
                self._unmapped_log_at[warn_key] = now
                profile = self._rmp_profile_for_runtime(runtime)
                prefix = profile.prefix if profile else "?"
                self.log_message.emit(
                    f"[{runtime.module_name}] Taste „{mapping.name}“ zielt auf {target}, "
                    f"erwartet {prefix}_* — verworfen (RMP1/RMP2 dürfen nicht kreuzweise schreiben).",
                    "warn",
                )
            return False

        if "++" in command:
            if not pressed:
                return True
            if "XFER" in upper:
                from app.services.rmp_mf_writer import fenix_rmp_xfer

                return fenix_rmp_xfer(target, sim_backend=self._sim_backend)
            ok = fenix_rmp_increment(target, sim_backend=self._sim_backend)
            return ok

        if "--" in command:
            if not pressed:
                return True
            return fenix_rmp_decrement(target, sim_backend=self._sim_backend)

        literal = _extract_literal_value(command)
        literal_on = _extract_literal_value(_normalized_action(mapping.action_on))
        literal_off = _extract_literal_value(_normalized_action(mapping.action_off))
        if literal_on == 1.0 and literal_off == 0.0:
            pulse_key = target
            if pressed:
                ok, min_release_at = fenix_rmp_begin_pulse(
                    target,
                    min_hold_sec=RMP_BUTTON_MIN_HOLD_SEC,
                    sim_backend=self._sim_backend,
                )
                if ok:
                    runtime.rmp_lvar_pulses[pulse_key] = (min_release_at, True)
                return ok
            if pulse_key in runtime.rmp_lvar_pulses:
                min_release_at, _ = runtime.rmp_lvar_pulses[pulse_key]
                runtime.rmp_lvar_pulses[pulse_key] = (
                    max(min_release_at, time.monotonic()),
                    False,
                )
            return True

        if literal is not None:
            if not pressed and literal_on == literal_off:
                return True
            return fenix_rmp_set_literal(target, literal, sim_backend=self._sim_backend)

        return _send_calc_action(self._sim_backend, command)

    def _rmp_flush_lvar_pulses(self, now: float) -> None:
        from app.services.rmp_mf_writer import fenix_rmp_end_pulse

        for runtime in self._runtimes.values():
            if not _is_rmp_module(runtime.module_name) or not runtime.rmp_lvar_pulses:
                continue
            finished: list[str] = []
            for key, (release_at, hw_pressed) in list(runtime.rmp_lvar_pulses.items()):
                if hw_pressed or now < release_at:
                    continue
                if fenix_rmp_end_pulse(key, sim_backend=self._sim_backend):
                    finished.append(key)
                else:
                    finished.append(key)
            for key in finished:
                runtime.rmp_lvar_pulses.pop(key, None)

    def _rmp_send_mf_action(self, action: str) -> bool:
        """RMP ON/OFF u.ä. — weiterhin direkter Literal-Write (kein ++)."""
        command = _normalized_action(action)
        if not command:
            return False
        target = _extract_write_lvar(command)
        literal = _extract_literal_value(command)
        if target and literal is not None and "PED_RMP" in target.upper():
            from app.services.rmp_mf_writer import fenix_rmp_set_literal

            return fenix_rmp_set_literal(target, literal, sim_backend=self._sim_backend)
        return _send_calc_action(self._sim_backend, command)

    def _log_hw_input(
        self,
        runtime: BoardRuntime,
        resolved_name: str,
        mapping_name: str,
        *,
        extra: str = "",
    ) -> None:
        # ACP/RMP-Burst: HW-Logs dedupen — sonst Qt-Event-Queue + UI-Freeze.
        now = time.monotonic()
        key = f"hw:{runtime.module_name}:{resolved_name}:{mapping_name}"
        if now - self._sim_log_dedupe_at.get(key, 0.0) < 0.35:
            return
        self._sim_log_dedupe_at[key] = now
        seat = self._runtime_seat_tag(runtime)
        suffix = f" {extra}" if extra else ""
        self.log_message.emit(
            f"HW <<< {runtime.module_name}{seat}/{resolved_name} ({mapping_name}){suffix}",
            "info",
        )

    def _suppress_rmp_after_pedestal_panel_attach(self) -> None:
        """Panels sind unabhängig — RMP nie wegen ACP/WXR/TCAS sperren."""
        return

    def _suppress_rmp_inputs_after_acp_attach(self) -> None:
        self._suppress_rmp_after_pedestal_panel_attach()

    def _accept_panel_button_edge(
        self,
        runtime: BoardRuntime,
        resolved_name: str,
        pressed: bool,
    ) -> bool:
        now = time.monotonic()
        if now < runtime.input_suppress_until:
            return False
        suppress_until = runtime.button_burst_suppress_until.get(resolved_name, 0.0)
        if now < suppress_until:
            return False
        if runtime.module_name == "Hyd Fuel":
            # Hyd: press-only Firmware ohne sauberen Release-Frame.
            # Jede Press-Flanke quasi sofort akzeptieren (nur minimale Entprellung).
            if not pressed:
                runtime.button_edge_state[resolved_name] = False
                return False
            last = runtime.button_last_at.get(resolved_name, 0.0)
            if now - last < HYD_FUEL_BUTTON_RETRIGGER_SEC:
                return False
            runtime.button_last_at[resolved_name] = now
            runtime.button_edge_state[resolved_name] = True
            return True
        if _is_acp_module(runtime.module_name):
            # ACP-Firmware kann (je nach Stand) Press-Frames ohne sauberen
            # Release liefern. Deshalb Presses zeitbasiert akzeptieren statt
            # strikt auf Flankenwechsel zu bestehen.
            if not pressed:
                runtime.button_edge_state[resolved_name] = False
                return True
            last = runtime.button_last_at.get(resolved_name, 0.0)
            if now - last < ACP_BUTTON_DEBOUNCE_SEC:
                return False
            burst = [
                stamp
                for stamp in runtime.button_burst_at.get(resolved_name, [])
                if stamp >= now - ACP_BUTTON_BURST_WINDOW_SEC
            ]
            if len(burst) >= ACP_BUTTON_BURST_MAX:
                runtime.button_burst_at[resolved_name] = []
                runtime.button_burst_suppress_until[resolved_name] = (
                    now + ACP_BUTTON_BURST_SUPPRESS_SEC
                )
                self.log_message.emit(
                    f"[ACP] Geisterflanken erkannt: {resolved_name} wird kurz ignoriert.",
                    "warn",
                )
                return False
            burst.append(now)
            runtime.button_burst_at[resolved_name] = burst
            runtime.button_last_at[resolved_name] = now
            runtime.button_edge_state[resolved_name] = True
            return True
        prev = runtime.button_edge_state.get(resolved_name)
        if prev is pressed:
            return False
        runtime.button_edge_state[resolved_name] = pressed
        if not pressed:
            return True
        return True

    def _rmp_encoder_burst_blocks(self, runtime: BoardRuntime, now: float) -> bool:
        if now < float(runtime.encoder_burst_suppress_until or 0.0):
            return True
        cutoff = now - RMP_ENCODER_BURST_WINDOW_SEC
        runtime.rmp_encoder_burst_at = [
            stamp for stamp in runtime.rmp_encoder_burst_at if stamp >= cutoff
        ]
        if len(runtime.rmp_encoder_burst_at) <= RMP_ENCODER_BURST_MAX:
            return False
        runtime.rmp_encoder_burst_at.clear()
        runtime.encoder_burst_suppress_until = now + RMP_ENCODER_BURST_SUPPRESS_SEC
        if not runtime.encoder_burst_warned:
            runtime.encoder_burst_warned = True
            seat = self._runtime_seat_tag(runtime)
            self.log_message.emit(
                f"[RMP{seat}] Encoder-Rauschen erkannt — "
                f">{RMP_ENCODER_BURST_MAX} Schritte ohne Tastendruck "
                "(Verkabelung/EMI prüfen).",
                "warn",
            )
        return True

    def _handle_input_line(self, line: str, board_id: str) -> None:
        runtime0 = self._runtimes.get(board_id)
        handshake = _is_panel_serial_handshake_line(line)
        if not handshake:
            if (
                runtime0 is not None
                and runtime0.module_name == "ATC-TCAS"
                and self._tcas_suppress_due_to_pedestal_crosstalk()
            ):
                return
            if (
                runtime0 is not None
                and runtime0.module_name in PEDESTAL_CROSSTALK_PANELS
                and self._suppress_panel_inputs_due_to_crosstalk(board_id)
            ):
                return
        if runtime0 and _is_acp_module(runtime0.module_name):
            stripped = line.strip()
            # ACP status frames koennen durch REQ-Polling sehr haeufig kommen.
            # Sie werden weiter geparst, aber nicht mehr roh ins UI-Log gespammt.
            if not is_feltypaede_status_line(stripped):
                now = time.monotonic()
                suppress_raw_log = False
                from app.services.feltypaede_ecam_protocol import is_acp_mux_status_line

                is_acp_mux_json = (
                    '"device"' in stripped and "ACP" in stripped and "MUX" in stripped
                )
                if _is_acp_module(runtime0.module_name) and (
                    is_acp_mux_json or is_acp_mux_status_line(stripped)
                ):
                    # Idle-MUX nicht ins UI — nur Parsing; sonst spammt REQ dauernd.
                    suppress_raw_log = True
                # JSON-Rohframes vom ACP (REQ/POLL) nie 1:1 ins UI-Log schreiben.
                if not suppress_raw_log and stripped.startswith("{") and '"device"' in stripped:
                    suppress_raw_log = True
                if not suppress_raw_log and stripped == runtime0.acp_last_raw_line:
                    runtime0.acp_last_raw_repeat_count += 1
                    if (
                        now - runtime0.acp_last_raw_line_at >= 8.0
                        and runtime0.acp_last_raw_repeat_count % 200 == 0
                    ):
                        self.log_message.emit(
                            f"{runtime0.module_name} RAW: {stripped} "
                            f"(wiederholt x{runtime0.acp_last_raw_repeat_count})",
                            "info",
                        )
                        runtime0.acp_last_raw_line_at = now
                elif not suppress_raw_log:
                    if _is_acp_module(runtime0.module_name) and (
                        "MUX" in stripped or '"device"' in stripped
                    ):
                        suppress_raw_log = True
                    if not suppress_raw_log:
                        runtime0.acp_last_raw_line = stripped
                        runtime0.acp_last_raw_line_at = now
                        runtime0.acp_last_raw_repeat_count = 1
                        if stripped:
                            self.log_message.emit(
                                f"{runtime0.module_name} RAW: {stripped}", "info"
                            )
            
        if (
            runtime0 is not None
            and runtime0.module_name == "CPT-DOOR"
            and not line.startswith("{")
        ):
            if is_cpt_door_ident_line(line):
                self._on_cpt_door_board_ready(board_id, line)
                return
            if is_cpt_door_status_line(line) or (
                "IN1:" in line.upper() and "A0:" in line.upper()
            ):
                self._handle_cpt_door_status_line(board_id, line)
                return
            return
        if (
            runtime0 is not None
            and (
                runtime0.module_name in _FELTYPAEDE_PANELS
                or _is_acp_module(runtime0.module_name)
            )
            and not line.startswith("{")
        ):
            if is_feltypaede_ident_line(line):
                self._on_feltypaede_board_ready(board_id, line)
                return
            if is_feltypaede_status_line(line):
                self._handle_feltypaede_status_line(board_id, line)
                return
            from app.services.feltypaede_ecam_protocol import is_acp_mux_status_line

            if _is_acp_module(runtime0.module_name) and is_acp_mux_status_line(line):
                self._handle_feltypaede_status_line(board_id, line)
                return
            if is_feltypaede_push_line(line):
                self._handle_feltypaede_status_line(board_id, line)
                return
            if is_feltypaede_protocol_line(line):
                return
        if (
            runtime0 is not None
            and _is_rmp_module(runtime0.module_name)
            and not line.startswith("{")
        ):
            if is_rmp_ident_line(line):
                self._on_rmp_maq_board_ready(board_id, line)
                return
            if is_rmp_maq_status_line(line):
                self._handle_rmp_maq_status_line(board_id, line)
                return
            return
        if is_rmp_ident_line(line):
            self._on_rmp_maq_board_ready(board_id, line)
            return
        if is_rmp_maq_status_line(line) and not line.startswith("{"):
            runtime_rmp = self._runtimes.get(board_id)
            if runtime_rmp and _is_rmp_module(runtime_rmp.module_name):
                self._handle_rmp_maq_status_line(board_id, line)
                return
        if is_maq_atc_ident_line(line):
            self._on_maq_atc_board_ready(board_id, line)
            return
        if is_feltypaede_ident_line(line):
            self._on_feltypaede_board_ready(board_id, line)
            return
        if is_feltypaede_status_line(line):
            self._handle_feltypaede_status_line(board_id, line)
            return
        if is_feltypaede_push_line(line):
            self._handle_feltypaede_status_line(board_id, line)
            return
        if is_feltypaede_protocol_line(line):
            return

        if runtime0 is not None and (
            runtime0.module_name in _FELTYPAEDE_PANELS
            or runtime0.module_name == "Hyd Fuel"
        ):
            isr_json = _parse_ready_isr(line)
            if isr_json is not None:
                from app.services.feltypaede_ecam_protocol import byte_to_bin8

                mask = int(isr_json) & 0xFFFFFFFF
                synthesized = (
                    f"IN1:{byte_to_bin8(mask & 0xFF)};"
                    f"IN2:{byte_to_bin8((mask >> 8) & 0xFF)};"
                    f"IN3:{byte_to_bin8((mask >> 16) & 0xFF)};"
                    f"IN4:{byte_to_bin8((mask >> 24) & 0xFF)};"
                )
                self._handle_feltypaede_status_line(board_id, synthesized)
                return

        if '"status"' in line and '"ready"' in line:
            runtime_ready = self._runtimes.get(board_id)
            if runtime_ready and _is_rmp_module(runtime_ready.module_name):
                if runtime_ready.rmp_maq_mode:
                    return
                self._rmp_request_ident(board_id)
                return
            self._on_board_ready(board_id, line)
            return
        if '"status"' in line:
            return
        if '"disp_ack"' in line:
            runtime = self._runtimes.get(board_id)
            if runtime and runtime.module_name == "ATC-TCAS":
                ack_match = re.search(r'"disp_ack"\s*:\s*"([^"]*)"', line)
                if ack_match:
                    ack_key = f"{board_id}:disp_ack"
                    ack_text = ack_match.group(1)
                    now = time.monotonic()
                    self._tcas_note_hardware_ack(board_id, runtime, ack_text)
                    if (
                        self._last_tcas_disp_log.get(ack_key) != ack_text
                        and now - self._last_tcas_disp_log_at.get(ack_key, 0.0) >= 0.1
                    ):
                        self._last_tcas_disp_log[ack_key] = ack_text
                        self._last_tcas_disp_log_at[ack_key] = now
                        label = "Setup" if runtime.tcas_fw_settings_active else "DISP"
                        self.log_message.emit(
                            f"{label} <<< {runtime.module_name}: «{ack_text}»",
                            "info",
                        )
            return

        if '"settings"' in line:
            runtime = self._runtimes.get(board_id)
            if runtime and runtime.module_name == "ATC-TCAS":
                try:
                    import json

                    payload = json.loads(line)
                    active = bool(int(payload.get("settings", 0)))
                    runtime.tcas_fw_settings_active = active
                    if active:
                        runtime.disco_active = False
                        runtime.tcas_display_burst_until = 0.0
                        self.log_message.emit(
                            f"{runtime.module_name}: Setup-Menü — "
                            "2=Display heller, 0=dunkler, 1=LED-Test, CLR=Beenden.",
                            "info",
                        )
                    else:
                        runtime.tcas_msfs_flag_sent = -1
                        self._sync_tcas_msfs_flags(force=True)
                        self.log_message.emit(
                            f"{runtime.module_name}: Setup-Menü beendet.",
                            "info",
                        )
                except (json.JSONDecodeError, TypeError, ValueError):
                    pass
            return

        if '"wxr_sel"' in line:
            runtime = self._runtimes.get(board_id)
            if runtime and runtime.module_name == "PED-WXR":
                self._handle_wxr_selector_snapshot(board_id, line)
            return

        runtime = self._runtimes.get(board_id)
        if not runtime:
            return

        if runtime.module_name == "ATC-TCAS" and runtime.tcas_fw_settings_active:
            return

        # OHP: Switch-Snapshot nach Connect (gehaltenes Dome Brt etc.)
        if runtime.module_name == "OHP-LIGHT" and '"snap"' in line and '"device"' not in line:
            try:
                import json

                payload = json.loads(line.strip())
                self.log_message.emit(
                    f"[OHP] Switch-Snapshot ISR=0x{int(payload.get('isr', 0)) & 0xFFFF:04X} "
                    f"fw={payload.get('fw')}",
                    "info",
                )
            except (TypeError, ValueError, json.JSONDecodeError):
                pass
            return

        # OHP: Roh-ISR mit geänderten Bits loggen (Bit-Map verifizieren)
        if runtime.module_name == "OHP-LIGHT" and '"isr"' in line and '"device"' not in line:
            try:
                import json

                payload = json.loads(line.strip())
                isr_v = int(payload.get("isr", 0)) & 0xFFFF
                chg = int(payload.get("chg", 0)) & 0xFFFF
                bits = [str(i) for i in range(16) if chg & (1 << i)]
                self.log_message.emit(
                    f"[OHP] ISR=0x{isr_v:04X} chg_bits=[{','.join(bits) or '-'}]",
                    "info",
                )
            except (TypeError, ValueError, json.JSONDecodeError):
                pass
            return

        # OHP: ADC-Dump / Integ-AutoBind (Firmware ≥0.3.23)
        if runtime.module_name == "OHP-LIGHT" and (
            '"adc"' in line or '"integ_bind"' in line
        ):
            try:
                import json

                payload = json.loads(line.strip())
                if "integ_bind" in payload:
                    self.log_message.emit(
                        f"[OHP] Integ-Bind GP{payload.get('integ_bind')} "
                        f"swing={payload.get('swing')} "
                        f"({payload.get('min')}..{payload.get('max')}"
                        f"{', ' + str(payload.get('note')) if payload.get('note') else ''})",
                        "info",
                    )
                adc = payload.get("adc")
                if isinstance(adc, dict):
                    note = payload.get("note") or ""
                    swing = payload.get("swing") if isinstance(payload.get("swing"), dict) else {}
                    self.log_message.emit(
                        f"[OHP] ADC 26={adc.get('26')} 27={adc.get('27')} "
                        f"28={adc.get('28')} "
                        f"swing26={swing.get('26')} swing27={swing.get('27')} "
                        f"swing28={swing.get('28')} "
                        f"integ_pin={payload.get('integ_pin')} "
                        f"{note} fw={payload.get('fw')}",
                        "info",
                    )
            except (TypeError, ValueError, json.JSONDecodeError):
                pass
            return

        device_name, state, direction, analog_value = _parse_hardware_line(line)
        if not device_name:
            # Feltypaede ACP kann je nach Timing auch mit vorangestellten Rest-Token
            # liefern (z.B. "11:0000;MUX12:0021;..."). Daher nicht nur auf Prefix
            # prüfen, sondern auf enthaltene MUX/IN-Marker.
            has_felty_mux = ("MUX" in line) and (":" in line)
            has_felty_inputs = "IN1:" in line or "IN2:" in line
            if has_felty_mux or has_felty_inputs:
                # Handle old Feltypaede state lines that are unparsed by _parse_hardware_line
                from app.services.feltypaede_ecam_protocol import parse_pot_values, parse_input_mask
                pots: dict[int, int] = {}
                if _is_acp_module(runtime.module_name) and has_felty_mux:
                    # ACP-Felty-Zeilen liefern MUX-Kanaele als "MUX12:0021;..."
                    # (nicht als POT1/POT2). Direkt extrahieren.
                    for mux_match in re.finditer(r"MUX(\d+):(\d+)", line, re.IGNORECASE):
                        try:
                            channel = int(mux_match.group(1))
                            raw = int(mux_match.group(2))
                        except ValueError:
                            continue
                        if 0 <= channel <= 32:
                            pots[channel] = raw
                    # Einige ACP-Firmwarestaende senden Encoder-Impulse in derselben
                    # Sammelzeile (z.B. "ENC1:1;..."). Diese hier direkt emittieren,
                    # damit Rotary-Drehungen nicht verloren gehen.
                    for enc_match in re.finditer(r"ENC(\d+):([^;]+)", line, re.IGNORECASE):
                        try:
                            enc_idx = int(enc_match.group(1))
                            token = str(enc_match.group(2) or "").strip().upper()
                        except ValueError:
                            continue
                        if enc_idx <= 0:
                            continue
                        if token in {"CW", "+", "+1", "RIGHT", "R"}:
                            enc_dir = 1
                        elif token in {"CCW", "-", "-1", "LEFT", "L"}:
                            enc_dir = -1
                        else:
                            try:
                                enc_dir = int(float(token))
                            except ValueError:
                                continue
                        if enc_dir == 0:
                            continue
                        payload = json.dumps(
                            {"device": f"ENC{enc_idx}", "dir": enc_dir},
                            separators=(",", ":"),
                        )
                        self._handle_input_line(payload, board_id)
                else:
                    pot_values = parse_pot_values(line)
                    for pot_key, raw in pot_values.items():
                        try:
                            channel = int(str(pot_key).replace("POT", ""))
                            pots[channel] = int(raw)
                        except (TypeError, ValueError):
                            continue
                inputs = parse_input_mask(line)
                
                touch_set: frozenset[int] | None = None
                if _is_acp_module(runtime.module_name) and pots:
                    self._acp_seed_mux_baselines(board_id, runtime, pots)
                    touch_set = self._acp_mux_channels_with_real_delta(
                        board_id, pots, runtime
                    )
                    if not touch_set:
                        self._acp_track_mux_idle_baseline(board_id, runtime, pots)

                # Forward analog values
                for ch, val in pots.items():
                    if touch_set is not None and ch not in touch_set:
                        continue
                    if _is_acp_module(runtime.module_name):
                        acp_prefix = _acp_runtime_prefix(runtime.module_name)
                        res_name = f"{acp_prefix}-MUX:{ch}"
                        res_name_alt = f"{acp_prefix}-MUX2:{ch}"
                    else:
                        res_name = f"{runtime.module_name}-MUX:{ch}"
                        res_name_alt = f"{runtime.module_name}-MUX2:{ch}"
                    mapping = runtime.input_index.get(res_name)
                    
                    if not mapping:
                        # Optional: Mux2 mapping fallback
                        mapping = runtime.input_index.get(res_name_alt)
                        if mapping:
                            res_name = res_name_alt
                    #region debug-point acp-status-mux-resolve
                    if _is_acp_module(runtime.module_name):
                        debug_event(
                            "acp.status.mux.resolve",
                            board_id=str(board_id),
                                channel=int(ch),
                            raw_value=int(val),
                            resolved_name=str(res_name),
                            has_mapping=bool(mapping is not None),
                            mapping_name=str(getattr(mapping, "name", "") if mapping else ""),
                        )
                    #endregion
                            
                    if mapping and mapping.action_on:
                        if (
                            _is_acp_module(runtime.module_name)
                            and "SPEEDBRAKE" in str(mapping.name).upper()
                            and self._dedicated_speedbrake_active()
                        ):
                            continue
                        action = mapping.action_on
                        val = self._normalize_acp_volume_raw(
                            board_id, res_name, val, action
                        )
                        if (
                            _is_acp_module(runtime.module_name)
                            and "FLAPS" in str(mapping.name).upper()
                        ):
                            from app.services.flaps_cal import cal_is_valid

                            runtime.flaps_mux_raw = int(val)
                            if cal_is_valid(self._flaps_cal_file):
                                flap_key = f"{board_id}:{res_name}"
                                stable, src, cal_min, cal_max = self._resolve_flaps_sim(
                                    int(val)
                                )
                                if stable is None:
                                    continue
                                prev_smooth = self._flaps_smooth.get(flap_key)
                                if prev_smooth is not None:
                                    stable = prev_smooth * 0.35 + float(stable) * 0.65
                                if (
                                    prev_smooth is not None
                                    and abs(stable - prev_smooth) < 0.04
                                ):
                                    continue
                                self._flaps_smooth[flap_key] = float(stable)
                                if self._write_flaps_lvar(stable, action):
                                    prev_scaled = self._last_mux_analog_value.get(
                                        f"{board_id}:{res_name}"
                                    )
                                    self._last_mux_analog_value[
                                        f"{board_id}:{res_name}"
                                    ] = float(stable)
                                    if not _analog_log_suppressed(
                                        runtime.module_name,
                                        action,
                                        prev_scaled,
                                        stable,
                                    ):
                                        self.log_message.emit(
                                            f"Sim >>> {runtime.module_name}/{mapping.name} "
                                            f"(raw={val} → {stable:.0f}, "
                                            f"{src} {cal_min}→{cal_max})",
                                            "ok",
                                        )
                                continue
                        action_norm = _normalized_action(action)
                        scaled = _mobiflight_analog_value(action_norm, val)
                        should_forward = (
                            scaled is not None
                            and self._should_forward_pot(
                                board_id,
                                res_name,
                                val,
                                scaled,
                                action,
                                touch_confirmed=True,
                            )
                        )
                        #region debug-point acp-status-mux-plan
                        if _is_acp_module(runtime.module_name):
                            debug_event(
                                "acp.status.mux.plan",
                                board_id=str(board_id),
                                channel=int(ch),
                                resolved_name=str(res_name),
                                mapping_name=str(mapping.name),
                                action=str(action),
                                raw_value=int(val),
                                scaled=float(scaled) if scaled is not None else None,
                                should_forward=bool(should_forward),
                                target=str(_extract_write_lvar(action_norm) or ""),
                            )
                        #endregion
                        if should_forward:
                            _mux_key = f"{board_id}:{res_name}"
                            _prev_mux = self._last_mux_analog_value.get(_mux_key)
                            if (
                                _prev_mux is not None
                                and scaled is not None
                                and _mux_analog_unchanged(action, float(_prev_mux), float(scaled))
                            ):
                                continue
                            # ACP-Volume nicht mehr wegen RMP pausieren — MF-Lanes
                            # (Round-Robin) trennen RMP/ACP/TCAS im Shared-Buffer.
                            if _is_acp_module(runtime.module_name):
                                from app.services.acp_volume_router import apply_volume_analog

                                routed = apply_volume_analog(
                                    self._settings,
                                    res_name,
                                    float(scaled),
                                    lvars=self._lvars,
                                    hevents=self._hevents,
                                    sim_backend=self._sim_backend,
                                    module_name=runtime.module_name,
                                    board_id=board_id,
                                )
                                if routed is not None:
                                    ok, label = routed
                                    if ok:
                                        self._last_mux_analog_value[_mux_key] = scaled
                                    elif label:
                                        self.log_message.emit(
                                            f"[ACP] Volume „{mapping.name}“ → {label} fehlgeschlagen",
                                            "warn",
                                        )
                                    if ok:
                                        continue
                            # Schneller Pfad — PanelHubRmp (FORCE_WRITE_LANE).
                            from app.services.fenix_mf_write import fenix_mf_set_lvar as _fm_set2
                            from app.services.mf_lanes import FORCE_WRITE_LANE as _FWL2
                            from app.services.wasm_interface_service import WasmInterfaceService as _WI2
                            _an2 = action_norm
                            _tgt2 = _extract_write_lvar(_an2)
                            _sc2 = _mobiflight_analog_value(_an2, int(val))
                            ok = False
                            if _tgt2 and _sc2 is not None:
                                _k2 = _tgt2 if _tgt2.startswith("L:") else f"L:{_tgt2}"
                                _svc2 = _WI2.instance()
                                if _svc2.is_connected:
                                    ok = bool(
                                        _fm_set2(_k2, float(_sc2), settle_s=0.0)
                                    )
                                    if not ok:
                                        ok = bool(
                                            _svc2.set_lvar(
                                                _k2,
                                                float(_sc2),
                                                coalesce=True,
                                                lane=_FWL2,
                                            )
                                        )
                            #region debug-point acp-status-mux-result
                            if _is_acp_module(runtime.module_name):
                                debug_event(
                                    "acp.status.mux.result",
                                    board_id=str(board_id),
                                    channel=int(ch),
                                    resolved_name=str(res_name),
                                    mapping_name=str(mapping.name),
                                    raw_value=int(val),
                                    scaled=float(scaled),
                                    ok=bool(ok),
                                )
                            #endregion
                            if ok:
                                prev_scaled = self._last_mux_analog_value.get(
                                    f"{board_id}:{res_name}"
                                )
                                self._last_mux_analog_value[f"{board_id}:{res_name}"] = scaled
                                self._last_mux_analog_raw[f"{board_id}:{res_name}"] = val
                                if not _analog_log_suppressed(
                                    runtime.module_name, action, prev_scaled, scaled
                                ):
                                    self.log_message.emit(
                                        f"Sim >>> {runtime.module_name}/{mapping.name} "
                                        f"(raw={val} → {scaled:.3f})",
                                        "ok",
                                    )
                if _is_acp_module(runtime.module_name) and pots and touch_set:
                    self._flush_acp_wasm_writes(
                        min_flushes=min(6, max(2, len(touch_set)))
                    )

                # Forward digital inputs
                if inputs is not None:
                    # Initial state synchronization
                    if not runtime.feltypaede_inputs_initialized:
                        runtime.feltypaede_input_state = inputs
                        runtime.feltypaede_inputs_initialized = True
                        return

                    old_mask = runtime.feltypaede_input_state
                    changed = old_mask ^ inputs
                    runtime.feltypaede_input_state = inputs
                    #region debug-point acp-digital-change
                    if _is_acp_module(runtime.module_name) and changed:
                        debug_event(
                            "acp.digital.change",
                            board_id=str(board_id),
                            old_mask=int(old_mask),
                            new_mask=int(inputs),
                            changed_mask=int(changed),
                        )
                    #endregion
                    for bit in range(32):
                        if changed & (1 << bit):
                            bit_state = bool(inputs & (1 << bit))
                            res_name = f"{runtime.module_name}-IN:{bit}"
                            if _is_acp_module(runtime.module_name):
                                res_name = f"{_acp_runtime_prefix(runtime.module_name)}-IN:{bit}"
                            mapping = runtime.input_index.get(res_name)
                            
                            # Log the hardware event
                            self.log_message.emit(
                                f"HW <<< {runtime.module_name}/{res_name} ({mapping.name if mapping else 'unmapped'}) {'(pressed)' if bit_state else '(released)'}",
                                "info",
                            )

                            if mapping and _should_process_input(mapping, bit_state):
                                if _is_acp_module(runtime.module_name):
                                    self._acp_local_annu_feedback(
                                        board_id, mapping.name, bit_state
                                    )
                                acp_pax_acked = False
                                if (
                                    _is_acp_module(runtime.module_name)
                                    and bit_state
                                ):
                                    acp_pax_acked = self._maybe_ack_crew_ansagen_pax_call(
                                        runtime, mapping.name, pressed=True
                                    )
                                if (
                                    not acp_pax_acked
                                    and _is_acp_module(runtime.module_name)
                                    and self._should_handle_acp_gsx_mapping(mapping.name)
                                ):
                                    self._trigger_acp_gsx_hotkey(
                                        runtime, mapping.name, pressed=bit_state
                                    )
                                action = mapping.action_on if bit_state else mapping.action_off
                                if action:
                                    if _execute_custom_action(
                                        self._lvars,
                                        action,
                                        self._hevents,
                                        sim_backend=self._sim_backend,
                                    ):
                                        self._log_sim_ok(runtime, mapping.name)
                                    else:
                                        self.log_message.emit(
                                            f"[{runtime.module_name}] Sim-Aktion fehlgeschlagen: {mapping.name}",
                                            "warn",
                                        )
            return

        # Chrono-Aliases (InputShifter:0→CHR_CHR …) gelten NUR für Chrono.
        # Sonst: PED-ENG-START InputShifter:4/5 → fälschlich ET_RST/DATE → „Kein Mapping“.
        if runtime.module_name == "Chrono":
            resolved_name = _resolve_hardware_name(device_name)
        elif runtime.module_name == "Hyd Fuel":
            resolved_name = HYD_FUEL_SHIFTER_ALIASES.get(
                device_name, device_name
            )
        elif device_name.startswith("InputShifter:"):
            resolved_name = device_name
        else:
            resolved_name = _resolve_hardware_name(device_name)
        # OHP: Man VS (ISR Bit10) koppelt elektrisch in Emer Arm (Bit9).
        # Nach ManVS ~0.5s Emer-Ghosts droppen — echte Emer-Bedienung danach ok.
        if (
            runtime.module_name == "OHP-LIGHT"
            and direction is None
            and analog_value is None
        ):
            _rn = (resolved_name or "").lower()
            if "man vs" in _rn:
                self._ohp_manvs_guard_until = time.monotonic() + 0.75
            elif time.monotonic() < self._ohp_manvs_guard_until and (
                "emer exit" in _rn
            ):
                self.log_message.emit(
                    f"[OHP] Emer nach ManVS unterdrückt ({resolved_name})",
                    "info",
                )
                return
        if _is_acp_module(runtime.module_name):
            resolved_name = _acp_normalize_runtime_device(runtime.module_name, resolved_name)
        if _is_acp_module(runtime.module_name) and device_name.startswith("InputShifter:"):
            try:
                resolved_name = (
                    f"{_acp_runtime_prefix(runtime.module_name)}-IN:{int(device_name.split(':', 1)[1])}"
                )
            except ValueError:
                resolved_name = device_name
        mapping = runtime.input_index.get(resolved_name)
        #region debug-point acp-input-resolve
        if _is_acp_module(runtime.module_name) and direction is None and analog_value is None:
            debug_event(
                "acp.input.resolve",
                board_id=str(board_id),
                device_name=str(device_name),
                resolved_name=str(resolved_name),
                has_mapping=bool(mapping is not None),
                state=bool(state),
            )
        #endregion

        if not self._lvars:
            if (
                mapping
                and state
                and direction is None
                and analog_value is None
                and _should_process_input(mapping, state)
            ):
                self.log_message.emit(
                    f"HW <<< {runtime.module_name}/{resolved_name} ({mapping.name}) "
                    f"— MSFS offline, Sim-Befehl ausstehend",
                    "warn",
                )
            elif device_name:
                warn_key = f"{board_id}:no-msfs"
                now = time.monotonic()
                if now - self._unmapped_log_at.get(warn_key, 0.0) >= 8.0:
                    self._unmapped_log_at[warn_key] = now
                    self.log_message.emit(
                        f"[{runtime.module_name}] MSFS nicht verbunden — "
                        f"Eingabe „{device_name}“ ignoriert.",
                        "warn",
                    )
            return

        if (
            runtime.module_name == "PED-ECAM-SW"
            and direction is None
            and analog_value is None
            and not runtime.ecam_feltypaede_mode
            and runtime.ecam_firmware_version not in ("2.3", "2.4")
        ):
            state = not state

        if (
            runtime.module_name == "PED-WXR"
            and direction is None
            and analog_value is None
            and device_name in WXR_SELECTOR_DEVICES
        ):
            self._handle_wxr_selector_switch(board_id, device_name, state)
            return

        if (
            runtime.module_name == "PED-ECAM-SW"
            and direction is None
            and analog_value is None
            and device_name.startswith("InputShifter:")
        ):
            try:
                sw_bit = int(device_name.split(":", 1)[1])
            except ValueError:
                sw_bit = -1
            if sw_bit in ECAM_SWITCH_ISR_BITS:
                return

        if mapping is None:
            #region debug-point acp-input-unmapped
            if _is_acp_module(runtime.module_name):
                debug_event(
                    "acp.input.unmapped",
                    board_id=str(board_id),
                    device_name=str(device_name),
                    resolved_name=str(resolved_name),
                )
            #endregion
            if runtime.module_name == "PED-ECAM-SW" and device_name.startswith("InputShifter:"):
                try:
                    bit = int(device_name.split(":", 1)[1])
                except ValueError:
                    bit = -1
                if bit not in ECAM_MAPPED_ISR_BITS:
                    return
            if _is_acp_module(runtime.module_name) and (
                resolved_name in ("ACP1-MUX:0", "MUX0")
                or resolved_name.startswith("ACP1-MUX:")
                or resolved_name.startswith("ACP2-MUX:")
                or resolved_name.startswith("MUX")
                or resolved_name.isdigit()
                or device_name.isdigit()
                # Bei einer wackligen USB-Verbindung kommt die IDENT-Zeile
                # ("IDENT:ACP 1 CPT, v2.1 MAQ, SN:...;STATE:...;HWREV:1;")
                # manchmal durch eine mitten in der Zeile eingestreute
                # Newline in zwei Fragmente zerstueckelt an (beobachtet:
                # "IDENT:" als eigene Zeile, danach "ACP 1 CPT, v2.1 MAQ,
                # SN:ACP-...;..." als naechste). Der naive ":"-Split
                # interpretiert das zweite Fragment dann faelschlich als
                # "device:value" und erzeugt eine sinnlose "Kein Mapping
                # für"-Warnung. Echte ACP-Gerätenamen (z.B. "ACP1-IN:7")
                # enthalten nie ein Komma oder die Tokens "MAQ"/"HWREV" --
                # das ist ein sicheres Erkennungsmerkmal für so ein
                # IDENT-Fragment, kein echtes Eingabe-Event.
                or "," in device_name
                or "MAQ" in device_name.upper()
                or "HWREV" in device_name.upper()
            ):
                return
            if runtime.module_name == "ATC-TCAS":
                meta_name = resolved_name.strip().lower().strip('"').strip("'")
                dn_strip = device_name.strip()
                if meta_name in {"panel", "ready", "fw", "version", "seat", "l", "sn"}:
                    return
                if dn_strip.startswith(",") or dn_strip.startswith('"'):
                    return
                if "panel" in dn_strip.lower() and len(dn_strip) <= 16:
                    return
                if len(device_name.strip()) <= 2:
                    return
                if any(ch in device_name for ch in ('{', '}', '[', ']', '"disp')):
                    return
            if runtime.module_name == "ATC-TCAS" and device_name.strip().lower().startswith("l"):
                return
            # Chrono GPS/INT-Schalter: Hardware da, Fenix-LVar in chrono.json noch offen.
            if runtime.module_name == "Chrono" and resolved_name in (
                "GPS_INT",
                "GPS_GPS",
            ):
                return
            warn_key = f"{board_id}:{resolved_name}"
            if warn_key in self._unmapped_logged:
                return
            now = time.monotonic()
            if now - self._unmapped_log_at.get(warn_key, 0.0) >= 8.0:
                self._unmapped_log_at[warn_key] = now
                self._unmapped_logged.add(warn_key)
                self.log_message.emit(
                    f"[{runtime.module_name}] Kein Mapping für „{device_name}“",
                    "warn",
                )
            return

        if analog_value is not None:
            action = mapping.action_on or mapping.action_off
            if not action:
                return
            action_upper = _normalized_action(action).upper()
            analog_key = f"{board_id}:{resolved_name}"
            raw_value = analog_value
            raw_value = self._normalize_acp_volume_raw(
                board_id, resolved_name, raw_value, action
            )
            # OHP-LIGHT: Integ-Poti steuert Panel-Backlight (PWM), parallel zum Sim-Write.
            if runtime.module_name == "OHP-LIGHT" and (
                "integ" in (resolved_name or "").lower()
                or "integ" in (mapping.name or "").lower()
            ):
                self._ohp_light_apply_integ_backlight(board_id, int(raw_value))
            if _is_acp_module(runtime.module_name) and "MUX" in resolved_name.upper():
                mux_ch = _acp_mux_channel_from_resolved(resolved_name)
                if mux_ch is not None:
                    touch_set = self._acp_mux_channels_with_real_delta(
                        board_id, {mux_ch: int(raw_value)}, runtime
                    )
                    if not touch_set:
                        self._acp_track_mux_idle_baseline(
                            board_id, runtime, {mux_ch: int(raw_value)}
                        )
                        return
            scaled = _mobiflight_analog_value(_normalized_action(action), raw_value)
            analog_target = _extract_write_lvar(_normalized_action(action))
            if runtime.module_name == "SPEED-BRAKE":
                arm_key = f"{board_id}:{mapping.hardware_name or mapping.name}"
                mapped_preview, _, _, _ = self._resolve_speedbrake_sim(
                    int(raw_value), arm_key
                )
                if mapped_preview is None:
                    return
                scaled = float(mapped_preview)
            if scaled is None:
                #region debug-point acp-analog-invalid
                if _is_acp_module(runtime.module_name):
                    debug_event(
                        "acp.analog.invalid",
                        board_id=str(board_id),
                        device_name=str(device_name),
                        resolved_name=str(resolved_name),
                        raw_value=int(raw_value),
                        action=str(action),
                    )
                #endregion
                return
            should_forward = self._should_forward_pot(
                board_id,
                resolved_name,
                raw_value,
                scaled,
                action,
                touch_confirmed=True,
            )
            #region debug-point acp-analog-plan
            if _is_acp_module(runtime.module_name):
                debug_event(
                    "acp.analog.plan",
                    board_id=str(board_id),
                    device_name=str(device_name),
                    resolved_name=str(resolved_name),
                    mapping_name=str(mapping.name),
                    raw_value=int(raw_value),
                    scaled=float(scaled),
                    target=str(analog_target or ""),
                    should_forward=bool(should_forward),
                )
            #endregion
            if not should_forward:
                return
            previous = self._last_mux_analog_value.get(analog_key)
            if previous is not None and _mux_analog_unchanged(action, previous, float(scaled)):
                return
            if runtime.module_name == "CPT-DOOR":
                action_norm = _normalized_action(action)
                target = _extract_write_lvar(action_norm)
                ok = (
                    self._set_cpt_door_analog_lvar(
                        target,
                        scaled,
                        raw=raw_value,
                        action=action_norm,
                        mapping_name=mapping.name,
                    )
                    if target
                    else False
                )
                if ok:
                    self._last_mux_analog_value[analog_key] = scaled
                    if not _analog_log_suppressed(
                        runtime.module_name, action, previous, scaled
                    ):
                        self.log_message.emit(
                            f"Sim >>> {runtime.module_name}/{mapping.name} "
                            f"(raw={analog_value} → {scaled:.3f})",
                            "ok",
                        )
                else:
                    fail_key = f"cpt-analog-fail:{board_id}:{device_name}"
                    now = time.monotonic()
                    if now - self._unmapped_log_at.get(fail_key, 0.0) >= 8.0:
                        self._unmapped_log_at[fail_key] = now
                        self.log_message.emit(
                            f"[{runtime.module_name}] Poti „{device_name}“ "
                            f"LVar setzen fehlgeschlagen (raw={analog_value})",
                            "warn",
                        )
                return
            if runtime.module_name == "PED-ECAM-SW":
                target = _extract_write_lvar(_normalized_action(action))
                if target and self._set_fenix_lvar(target, scaled, fast=True):
                    self._last_mux_analog_value[analog_key] = scaled
                    if not _analog_log_suppressed(
                        runtime.module_name, action, previous, scaled
                    ):
                        self.log_message.emit(
                            f"Sim >>> {runtime.module_name}/{mapping.name} "
                            f"(raw={analog_value} → {scaled:.3f})",
                            "ok",
                        )
                else:
                    self.log_message.emit(
                        f"[{runtime.module_name}] Poti „{device_name}“ "
                        f"LVar setzen fehlgeschlagen (raw={analog_value})",
                        "warn",
                    )
                return
            if runtime.module_name == "SPEED-BRAKE":
                raw_sb = int(analog_value)
                runtime.speedbrake_pot_raw_instant = raw_sb
                arm_key = f"{board_id}:{mapping.hardware_name or mapping.name}"
                filtered = self._filter_speedbrake_raw(arm_key, raw_sb)
                if filtered is None:
                    runtime.speedbrake_pot_raw = raw_sb
                    return
                raw_sb = int(filtered)
                runtime.speedbrake_pot_raw = raw_sb

                stable, src, cal_min, cal_max = self._resolve_speedbrake_sim(
                    raw_sb, arm_key
                )
                if stable is None:
                    return

                prev_smooth = self._speedbrake_smooth.get(arm_key)
                if prev_smooth is not None:
                    stable = prev_smooth * 0.35 + float(stable) * 0.65
                if (
                    prev_smooth is not None
                    and prev_smooth >= 2.75
                    and float(stable) < 1.5
                ):
                    span = abs(int(cal_max) - int(cal_min))
                    margin = max(8, span // 6)
                    if abs(int(raw_sb) - int(cal_min)) > margin:
                        stable = prev_smooth
                if prev_smooth is not None and abs(stable - prev_smooth) < 0.035:
                    return
                self._speedbrake_smooth[arm_key] = float(stable)

                action_norm = _normalized_action(action)
                target = _extract_write_lvar(action_norm)
                ok = False
                if target:
                    calc = (
                        f"{stable:g} (>L:{target[2:]})"
                        if target.startswith("L:")
                        else f"{stable:g} (>{target})"
                    )
                    ok = _send_calc_action(self._sim_backend, calc)
                    if not ok:
                        ok = self._set_fenix_lvar(target, stable, fast=True)
                if ok:
                    self._last_mux_analog_value[analog_key] = stable
                    if not _analog_log_suppressed(
                        runtime.module_name, action, previous, stable
                    ):
                        self.log_message.emit(
                            f"Sim >>> {runtime.module_name}/{mapping.name} "
                            f"(raw={analog_value} → {stable:.3f}, "
                            f"{src} {cal_min}→{cal_max})",
                            "ok",
                        )
                else:
                    self.log_message.emit(
                        f"[{runtime.module_name}] Poti „{device_name}“ "
                        f"LVar setzen fehlgeschlagen (raw={analog_value})",
                        "warn",
                    )
                return
            if _is_acp_module(runtime.module_name):
                from app.services.acp_volume_router import apply_volume_analog

                routed = apply_volume_analog(
                    self._settings,
                    resolved_name,
                    float(scaled),
                    lvars=self._lvars,
                    hevents=self._hevents,
                    sim_backend=self._sim_backend,
                    module_name=runtime.module_name,
                    board_id=board_id,
                )
                if routed is not None:
                    ok, label = routed
                    if ok:
                        self._last_mux_analog_value[analog_key] = scaled
                        if label and not _analog_log_suppressed(
                            runtime.module_name, action, previous, scaled
                        ):
                            self.log_message.emit(
                                f"Sim >>> ACP/{mapping.hardware_name or mapping.name} → {label} "
                                f"(raw={analog_value} → {scaled:.3f})",
                                "ok",
                            )
                    else:
                        if label:
                            self.log_message.emit(
                                f"[ACP] Volume „{mapping.name}“ → {label} fehlgeschlagen",
                                "warn",
                            )
                    if ok:
                        return
            # Schneller Wasm-Pfad — OHP/Fenix-Pots per Calc (set_lvar oft wirkungslos).
            from app.services.fenix_mf_write import fenix_mf_calc, fenix_mf_set_lvar
            from app.services.mf_lanes import FORCE_WRITE_LANE
            from app.services.wasm_interface_service import WasmInterfaceService as _WI
            _action_norm = _normalized_action(action)
            _target = _extract_write_lvar(_action_norm)
            # Immer den normalisierten ADC-Wert nutzen (Edge-Snap 0/1023).
            _scaled_fast = _mobiflight_analog_value(_action_norm, int(raw_value))
            ok = False
            if _target and _scaled_fast is not None:
                _lvar_key = _target if _target.startswith("L:") else f"L:{_target}"
                _short = _lvar_key[2:] if _lvar_key.startswith("L:") else _lvar_key
                _lit = (
                    str(int(_scaled_fast))
                    if float(_scaled_fast).is_integer()
                    else format(float(_scaled_fast), ".6g")
                )
                _calc = f"{_lit} (>L:{_short})"
                _ohp_calc = (
                    runtime.module_name == "OHP-LIGHT"
                    or _prefer_calc_write(_lvar_key, sim_backend=self._sim_backend)
                )
                if _ohp_calc:
                    ok = bool(fenix_mf_calc(_calc, settle_s=0.0))
                    if not ok:
                        ok = bool(_send_calc_action(self._sim_backend, _calc))
                _svc = _WI.instance()
                _lane = FORCE_WRITE_LANE
                if not ok and _svc.is_connected:
                    ok = bool(
                        fenix_mf_set_lvar(_lvar_key, float(_scaled_fast), settle_s=0.0)
                    )
                    if not ok:
                        ok = bool(
                            _svc.set_lvar(
                                _lvar_key,
                                float(_scaled_fast),
                                coalesce=True,
                                lane=_lane,
                            )
                        )
                if not ok and self._sim_backend is not None:
                    ok = bool(
                        self._set_fenix_lvar(
                            _lvar_key, float(_scaled_fast), fast=True
                        )
                    )
            #region debug-point acp-analog-result
            if _is_acp_module(runtime.module_name):
                debug_event(
                    "acp.analog.result",
                    board_id=str(board_id),
                    resolved_name=str(resolved_name),
                    mapping_name=str(mapping.name),
                    raw_value=int(raw_value),
                    scaled=float(scaled),
                    target=str(analog_target or ""),
                    ok=bool(ok),
                )
            #endregion
            if ok:
                self._last_mux_analog_value[analog_key] = scaled
                if _is_acp_module(runtime.module_name):
                    src = runtime.module_name
                    self._acp_last_valid_event_at[src] = time.monotonic()
                if not _analog_log_suppressed(runtime.module_name, action, previous, scaled):
                    self.log_message.emit(
                        f"Sim >>> {runtime.module_name}/{mapping.name} "
                        f"(raw={analog_value} → {scaled:.3f})",
                        "ok",
                    )
            else:
                self.log_message.emit(
                    f"[{runtime.module_name}] Volume „{device_name}“ "
                    f"LVar setzen fehlgeschlagen (raw={analog_value}, mapped={scaled})",
                    "warn",
                )
            return

        if direction is not None:
            if direction == 0:
                return
            if runtime.module_name == "SPEED-BRAKE":
                # Hebel-Position kommt vom Hall/Poti — Encoder würde sonst am Anschlag -- senden.
                return
            enc_key = f"{board_id}:{resolved_name}"
            now = time.monotonic()
            if _is_acp_module(runtime.module_name):
                profile = self._settings.acp_response_profile(runtime.module_name)
                min_interval = 0.001 if profile == "fast" else ACP_ENCODER_ACTION_MIN_SECONDS
            else:
                min_interval = (
                    RMP_ENCODER_MIN_INTERVAL_SEC
                    if _is_rmp_module(runtime.module_name)
                    else ENCODER_ACTION_MIN_SECONDS
                )
            if now - self._last_encoder_at.get(enc_key, 0.0) < min_interval:
                return
            action = mapping.action_right if direction > 0 else mapping.action_left
            if _is_acp_module(runtime.module_name):
                from app.services.acp_volume_router import apply_volume_step

                routed = apply_volume_step(
                    self._settings,
                    mapping.hardware_name or resolved_name,
                    direction,
                    lvars=self._lvars,
                    hevents=self._hevents,
                    sim_backend=self._sim_backend,
                    module_name=runtime.module_name,
                    board_id=board_id,
                )
                if routed is not None:
                    ok, label = routed
                    self._last_encoder_at[enc_key] = now
                    self._last_encoder_dir[enc_key] = direction
                    if ok:
                        self._acp_last_valid_event_at[runtime.module_name] = now
                    if not ok and label:
                        self.log_message.emit(
                            f"[ACP] Encoder → {label} fehlgeschlagen",
                            "warn",
                        )
                    if ok:
                        return
            if not action:
                self.log_message.emit(
                    f"[{runtime.module_name}] Encoder „{device_name}“ ohne Aktion",
                    "warn",
                )
                return
            self._last_encoder_at[enc_key] = now
            self._last_encoder_dir[enc_key] = direction
            if _is_acp_module(runtime.module_name):
                self._acp_last_valid_event_at[runtime.module_name] = now

            def _encoder_write() -> bool:
                return _execute_encoder_action(
                    self._lvars,
                    action,
                    self._hevents,
                    sim_backend=self._sim_backend,
                )

            if _is_rmp_module(runtime.module_name) or _is_acp_module(runtime.module_name) or runtime.module_name == "SPEED-BRAKE":
                if _encoder_write():
                    self._log_sim_ok(runtime, mapping.name)
                return
            self._queue_sim_write(
                f"enc:{enc_key}",
                _encoder_write,
                ok_label=f"Sim >>> {runtime.module_name}/{mapping.name} ({'+' if direction > 0 else '-'})",
                fail_label=f"[{runtime.module_name}] Encoder „{device_name}“ LVar fehlgeschlagen",
                min_gap=0.01,
                delay=0.012,
            )
            return

        if runtime.module_name == "ATC-TCAS" and resolved_name == "CLR":
            if not self._fenix_wasm_live():
                if state:
                    self.log_message.emit(
                        f"[{runtime.module_name}] CLR — wasm_interface.py nicht verbunden",
                        "error",
                    )
                return
            lvar = self._tcas_lvar_client()
            if lvar is None:
                if state:
                    self.log_message.emit(
                        f"[{runtime.module_name}] CLR — kein Sim-Backend",
                        "warn",
                    )
                return
            from app.services.tcas_commands import (
                TCAS_CLR_LONG_MAX_HELD_SEC,
                TCAS_CLR_LONG_PRESS_SEC,
                execute_tcas_clr_release,
            )

            if state:
                if not self._tcas_accept_clr(runtime, resolved_name):
                    return
                runtime.tcas_clr_press_at = time.monotonic()
                self.log_message.emit(
                    f"HW <<< {runtime.module_name}/{resolved_name} ({mapping.name})",
                    "info",
                )
                self._tcas_optimistic_on_press(board_id, "CLR")
                return

            if runtime.tcas_clr_press_at <= 0:
                return
            held = time.monotonic() - runtime.tcas_clr_press_at
            runtime.tcas_clr_press_at = 0.0

            def _clr_release(
                lv=lvar,
                sb=self._sim_backend,
                rt=runtime,
                h=held,
                bid=board_id,
            ) -> bool:
                ok = execute_tcas_clr_release(h, lv, sb)
                if ok:
                    self._tcas_extend_edit_hold(rt)
                    if rt.tcas_user_cleared:
                        self._tcas_schedule_clr_catchup(rt)
                    self._tcas_maybe_sync_display(bid)
                return ok

            long_clr = (
                TCAS_CLR_LONG_PRESS_SEC
                <= held
                <= TCAS_CLR_LONG_MAX_HELD_SEC
            )
            self._run_tcas_sim_now(
                board_id,
                _clr_release,
                ok_label=(
                    f"Sim >>> {runtime.module_name}/CLR lang"
                    if long_clr
                    else f"Sim >>> {runtime.module_name}/CLR"
                ),
                fail_label=f"[{runtime.module_name}] CLR — wasm_interface Schreiben fehlgeschlagen",
                min_gap=TCAS_SIM_CLR_GAP_SEC,
            )
            return

        if (
            runtime.module_name == "ATC-TCAS"
            and direction is None
            and analog_value is None
            and resolved_name != "CLR"
        ):
            from app.services.tcas_commands import (
                tcas_is_digit_hardware,
                tcas_is_rotary_hardware,
                tcas_needs_release,
            )

            is_rotary = tcas_is_rotary_hardware(resolved_name)
            is_digit = tcas_is_digit_hardware(resolved_name)
            if tcas_needs_release(resolved_name):
                # Positions-Schalter (z. B. XPDR_1 „System - Set“):
                #  - nur die eingerastete Stellung (state True) auslösen,
                #  - identische Wiederholungen ignorieren,
                #  - flatternde/oszillierende Schalter als Rauschen filtern,
                #    damit keine Dauerschleife entsteht.
                now_sw = time.monotonic()
                new_state = bool(state)
                prev = runtime.tcas_switch_state.get(resolved_name)
                if prev is new_state:
                    return
                runtime.tcas_switch_state[resolved_name] = new_state

                edges = runtime.tcas_switch_edges.setdefault(resolved_name, [])
                edges.append(now_sw)
                cutoff = now_sw - TCAS_SWITCH_NOISE_WINDOW_SEC
                while edges and edges[0] < cutoff:
                    edges.pop(0)

                if not new_state:
                    # Release/andere Stellung — nur Latch lösen, nicht feuern.
                    self._tcas_accept_button(runtime, resolved_name, False)
                    return

                if len(edges) >= TCAS_SWITCH_NOISE_EDGES:
                    if not runtime.tcas_switch_noisy.get(resolved_name):
                        runtime.tcas_switch_noisy[resolved_name] = True
                        self.log_message.emit(
                            f"{runtime.module_name}/{resolved_name}: Schalter flattert "
                            "— Eingaben gefiltert (Verkabelung/Schalter prüfen).",
                            "warn",
                        )
                    return
                runtime.tcas_switch_noisy[resolved_name] = False

                last_sw = runtime.tcas_switch_last_at.get(resolved_name, 0.0)
                if now_sw - last_sw < TCAS_SWITCH_DEBOUNCE_SEC:
                    return
                runtime.tcas_switch_last_at[resolved_name] = now_sw
                self._tcas_accept_button(runtime, resolved_name, True)
            elif not state:
                self._tcas_accept_button(runtime, resolved_name, False)
                return
            elif is_digit:
                # Nach vollständiger 4-stelliger Eingabe gesperrt: neue Nummer
                # erst nach komplettem CLR (alle 4 Ziffern gelöscht).
                if runtime.tcas_code_committed:
                    now_locked = time.monotonic()
                    if now_locked - runtime.tcas_code_locked_log_at >= 3.0:
                        runtime.tcas_code_locked_log_at = now_locked
                        self.log_message.emit(
                            f"{runtime.module_name}: Code «{runtime.tcas_squawk_cache or '----'}» "
                            "gesetzt — zum Ändern erst CLR (alle 4 Ziffern löschen).",
                            "info",
                        )
                    return
                if not self._tcas_accept_digit(runtime, resolved_name):
                    return
            elif is_rotary:
                if not self._tcas_accept_rotary(runtime, resolved_name):
                    return
            elif not self._tcas_accept_button(runtime, resolved_name, True):
                return

        if (
            _is_acp_module(runtime.module_name)
            and direction is None
            and analog_value is None
        ):
            if not self._accept_panel_button_edge(runtime, resolved_name, state):
                return

        if not _should_process_input(mapping, state):
            return

        if (
            runtime.module_name == "SPEED-BRAKE"
            and state
            and mapping.name == "SPD-BRK-RETRACT"
        ):
            deployed = self._speedbrake_deployed_sim(board_id)
            if deployed is not None and deployed >= 1.25:
                return
            now_rb = time.monotonic()
            rb_key = f"{board_id}:retract-btn"
            if now_rb - self._last_pot_send_at.get(rb_key, 0.0) < 0.35:
                return
            self._last_pot_send_at[rb_key] = now_rb

        if (
            runtime.module_name == "PED-ECAM-SW"
            and state
            and direction is None
            and analog_value is None
        ):
            now_press = time.monotonic()
            last_press = runtime.ecam_button_last_at.get(resolved_name, 0.0)
            if now_press - last_press < ECAM_BUTTON_DEBOUNCE_SEC:
                return
            runtime.ecam_button_last_at[resolved_name] = now_press

        if state:
            if _is_acp_module(runtime.module_name) or _is_rmp_module(runtime.module_name):
                self._log_hw_input(runtime, resolved_name, mapping.name)
            else:
                self.log_message.emit(
                    f"HW <<< {runtime.module_name}/{resolved_name} ({mapping.name})",
                    "info",
                )

        if runtime.module_name == "PED-ECAM-SW" and not state:
            # Release: kein extra S_ECAM→0 (Press-Puls reicht; doppeltes 0 löscht Annu).
            return

        if mapping.name.endswith("-ON"):
            if state:
                runtime.rmp_power_on = True
                runtime.rmp_leds_synced = True
                runtime.rmp_goodbye_until = 0.0
                runtime.rmp_local_hz.clear()
                runtime.rmp_encoder_edit_until = 0.0
                runtime.rmp_momentary_led.clear()
                self._wake_panel_hardware(board_id)
            else:
                runtime.rmp_power_on = False
                runtime.rmp_leds_synced = False
                runtime.rmp_local_hz.clear()
                runtime.rmp_encoder_edit_until = 0.0
                runtime.rmp_momentary_led.clear()
                self._show_goodbye(board_id)
            action = mapping.action_on if state else mapping.action_off
            if _execute_custom_action(
                self._lvars,
                action,
                self._hevents,
                sim_backend=self._sim_backend,
            ):
                self.log_message.emit(f"Sim >>> {runtime.module_name}/{mapping.name}", "ok")
            else:
                self.log_message.emit(
                    f"Sim — LVar fehlgeschlagen für {mapping.name}, Hardware bleibt aktiv.",
                    "warn",
                )
            return

        action = mapping.action_on if state else mapping.action_off
        if runtime.module_name == "OHP-LIGHT" and action:
            # Sichtbar machen, welcher Calc wirklich geht (Debug Seatbelt/Emer/Smoking).
            _dbg_cmd = _normalized_action(action)
            _dbg_lit = _extract_literal_value(_dbg_cmd)
            _dbg_tgt = _extract_write_lvar(_dbg_cmd)
            if _dbg_tgt is not None and _dbg_lit is not None:
                self.log_message.emit(
                    f"[OHP] {mapping.name} {'ON' if state else 'OFF'} → "
                    f"{_dbg_lit:g} (>{_dbg_tgt})",
                    "info",
                )
        if _is_acp_module(runtime.module_name):
            self._acp_local_annu_feedback(board_id, mapping.name, state)
            acp_pax_acked = bool(
                state
                and self._maybe_ack_crew_ansagen_pax_call(
                    runtime, mapping.name, pressed=True
                )
            )
            if not acp_pax_acked and self._should_handle_acp_gsx_mapping(mapping.name):
                self._trigger_acp_gsx_hotkey(runtime, mapping.name, pressed=state)
        if runtime.module_name == "Hyd Fuel" and state:
            command = _normalized_action(action)
            target = _extract_write_lvar(command)
            if target and "!" in command:
                # Hyd: Toggle lokal spiegeln und direkt schreiben (ohne Warte-/Readback-Runden).
                local_state = getattr(runtime, "hyd_toggle_local_state", None)
                if not isinstance(local_state, dict):
                    local_state = {}
                current = local_state.get(target)
                if current is None:
                    try:
                        from app.services.sim_backend.wasm_push import lvar_cache_get

                        raw = lvar_cache_get(target, max_age=1.0)
                    except Exception:
                        raw = None
                    if raw is None and self._lvars:
                        raw = self._lvars.get_fast(target, max_age=0.2)
                    current = 1 if (raw is not None and float(raw) > 0.5) else 0
                next_value = 0.0 if int(current) else 1.0
                if self._set_fenix_lvar(target, next_value):
                    local_state[target] = 1 if next_value > 0.5 else 0
                    setattr(runtime, "hyd_toggle_local_state", local_state)
                    self.log_message.emit(
                        f"Sim >>> {runtime.module_name}/{mapping.name}",
                        "ok",
                    )
                    return
        if not _normalized_action(action):
            self.log_message.emit(
                f"[{runtime.module_name}] „{mapping.name}“ hat keine Sim-Aktion konfiguriert.",
                "warn",
            )
            return
        if runtime.module_name == "PED-ECAM-SW":
            command = _normalized_action(action)
            # Fenix ECAM-Tasten: ++ (wie AAO-Button) — nicht nur absolutes 1/0.
            if command and ("++" in command or "--" in command):
                from app.services.fenix_mf_write import fenix_mf_calc

                if fenix_mf_calc(command, settle_s=0.05):
                    self.log_message.emit(
                        f"Sim >>> {runtime.module_name}/{mapping.name}",
                        "ok",
                    )
                else:
                    self._log_ecam_action_failed(runtime.module_name, mapping.name)
                return
            target = _extract_write_lvar(command)
            literal = _extract_literal_value(command)
            if target:
                if target.startswith(ECAM_HOLD_LVAR_PREFIXES) and literal is not None:
                    if self._set_fenix_lvar(target, literal):
                        self.log_message.emit(
                            f"Sim >>> {runtime.module_name}/{mapping.name}",
                            "ok",
                        )
                    else:
                        self._log_ecam_action_failed(runtime.module_name, mapping.name)
                    return
                if self._pulse_ecam_switch(target, literal if literal is not None else 1.0):
                    self.log_message.emit(
                        f"Sim >>> {runtime.module_name}/{mapping.name}",
                        "ok",
                    )
                else:
                    self._log_ecam_action_failed(runtime.module_name, mapping.name)
                return
        if runtime.module_name in ("PED-WXR", "CPT-DOOR"):
            command = _normalized_action(action)
            target = _extract_write_lvar(command)
            literal = _extract_literal_value(command)
            if target is not None and literal is not None:
                if self._set_fenix_lvar(target, literal):
                    self.log_message.emit(
                        f"Sim >>> {runtime.module_name}/{mapping.name}",
                        "ok",
                    )
                else:
                    self.log_message.emit(
                        f"[{runtime.module_name}] Sim-Aktion fehlgeschlagen: {mapping.name}",
                        "warn",
                    )
                return
        if runtime.module_name == "ATC-TCAS":
            from app.services.tcas_commands import (
                tcas_is_digit_hardware,
                tcas_is_rotary_hardware,
                tcas_key_for_hardware,
                tcas_needs_release,
            )

            is_rotary = tcas_is_rotary_hardware(resolved_name)
            is_digit = tcas_is_digit_hardware(resolved_name)
            needs_release = tcas_needs_release(resolved_name)
            should_sim = state or needs_release
            if not should_sim:
                return
            if not self._fenix_wasm_live():
                if state:
                    self.log_message.emit(
                        f"[{runtime.module_name}] {mapping.name} — "
                        "wasm_interface.py nicht verbunden",
                        "error",
                    )
                return
            rotary_key = ""
            if is_rotary and state:
                rotary_key = tcas_key_for_hardware(resolved_name) or ""
                if rotary_key and runtime.tcas_last_rotary_key == rotary_key:
                    return
            name = mapping.name
            if is_digit:
                sim_gap = TCAS_SIM_DIGIT_GAP_SEC
            elif is_rotary or needs_release:
                sim_gap = TCAS_SIM_ROTARY_GAP_SEC
            else:
                sim_gap = None

            def _tcas_after_ok(rt=runtime, bid=board_id, digit=is_digit) -> None:
                self._tcas_extend_edit_hold(rt)
                if digit and rt.tcas_disp_override:
                    text = rt.tcas_disp_override.strip().replace(" ", "")
                    if len(text) == 4 and text.isdigit():
                        from app.services.tcas_commands import commit_fenix_squawk
                        from app.services.tcas_lvars import is_valid_xpdr_code

                        code = int(text)
                        lv = self._tcas_lvar_client()
                        if lv is not None and is_valid_xpdr_code(code):
                            ok_commit = commit_fenix_squawk(lv, code)
                            from app.services.tcas_commands import (
                                FENIX_XPDR_ACTIVE_LVAR,
                                FENIX_XPDR_STBY_LVAR,
                            )
                            from app.services.sim_backend.wasm_push import (
                                lvar_cache_get,
                            )

                            act = lvar_cache_get(FENIX_XPDR_ACTIVE_LVAR, max_age=2.0)
                            stby = lvar_cache_get(FENIX_XPDR_STBY_LVAR, max_age=2.0)
                            if act is None:
                                act = lv.get_fast(FENIX_XPDR_ACTIVE_LVAR, max_age=999.0)
                            if stby is None:
                                stby = lv.get_fast(FENIX_XPDR_STBY_LVAR, max_age=999.0)
                            fa = f"{int(act):04d}" if act is not None else "----"
                            fs = f"{int(stby):04d}" if stby is not None else "----"
                            matched = bool(ok_commit) or (
                                act is not None and int(act) == code
                            ) or (stby is not None and int(stby) == code)
                            self.log_message.emit(
                                f"MSFS <<< ATC-TCAS: Soll «{code:04d}» — "
                                f"Fenix act={fa} stby={fs}"
                                f" {'✓' if matched else '✗ (nicht übernommen)'}",
                                "ok" if matched else "warn",
                            )
                        rt.tcas_squawk_cache = code
                        rt.tcas_code_committed = True
                        hold = time.monotonic() + 15.0
                        rt.tcas_commit_hold_until = hold
                        rt.tcas_commit_last_at = 0.0
                        rt.tcas_fenix_edit_until = hold
                        rt.tcas_disp_override_until = hold

            if is_digit and state:
                self._tcas_optimistic_on_press(board_id, resolved_name)

                def _digit_action(
                    rn=resolved_name, mp=mapping, rt=runtime, rk=rotary_key
                ) -> bool:
                    ok = self._execute_tcas_panel_input(rn, True, mp)
                    if ok:
                        if is_rotary and rk:
                            rt.tcas_last_rotary_key = rk
                        _tcas_after_ok(rt=rt, digit=True)
                    return ok

                self._run_tcas_sim_now(
                    board_id,
                    _digit_action,
                    ok_label=f"Sim >>> {runtime.module_name}/{name}",
                    fail_label=(
                        f"[{runtime.module_name}] Sim-Aktion fehlgeschlagen: {name} "
                        "(wasm_interface.py prüfen — MSFS + mobiflight-event-module)"
                    ),
                    min_gap=TCAS_SIM_DIGIT_GAP_SEC,
                    sync_rotary_leds=False,
                )
                return

            def _tcas_action(
                rn=resolved_name,
                st=state,
                mp=mapping,
                rk=rotary_key if is_rotary else "",
                rt=runtime,
            ) -> bool:
                ok = self._execute_tcas_panel_input(rn, st, mp)
                if ok and is_rotary and st and rk:
                    rt.tcas_last_rotary_key = rk
                if ok and st:
                    _tcas_after_ok(rt=rt, digit=False)
                return ok

            self._run_tcas_sim_now(
                board_id,
                _tcas_action,
                ok_label=f"Sim >>> {runtime.module_name}/{name}",
                fail_label=(
                    f"[{runtime.module_name}] Sim-Aktion fehlgeschlagen: {name} "
                    "(wasm_interface.py prüfen — MSFS + mobiflight-event-module)"
                ),
                min_gap=sim_gap,
                sync_rotary_leds=is_rotary or needs_release,
            )
            return
        if _execute_custom_action(
            self._lvars,
            action,
            self._hevents,
            self._simvars,
            sim_backend=self._sim_backend,
        ):
            if runtime.module_name == "ATC-TCAS" and state:
                runtime.tcas_display_burst_until = max(
                    runtime.tcas_display_burst_until,
                    time.monotonic() + 1.0,
                )
                runtime.tcas_display_dirty = True
            if _is_acp_module(runtime.module_name) or _is_rmp_module(runtime.module_name):
                self._log_sim_ok(runtime, mapping.name)
            else:
                self.log_message.emit(f"Sim >>> {runtime.module_name}/{mapping.name}", "ok")
            return

        hint = ""
        command = _normalized_action(action)
        if "(>H:" in command and getattr(self._sim_backend, "name", "") == "simconnect":
            hint = " (Fenix H-Events brauchen WASM-Bridge — Einstellungen → WASM)"
        self.log_message.emit(
            f"[{runtime.module_name}] Sim-Aktion fehlgeschlagen: {mapping.name}{hint}",
            "warn",
        )

    def _handle_wxr_selector_snapshot(self, board_id: str, line: str) -> None:
        if self._suppress_panel_inputs_due_to_crosstalk(board_id):
            return
        runtime = self._runtimes.get(board_id)
        if not runtime:
            return
        try:
            import json

            payload = json.loads(line)
            snapshot = payload.get("wxr_sel")
            if not isinstance(snapshot, dict):
                return
        except (json.JSONDecodeError, TypeError, ValueError):
            return

        switches = runtime.wxr_switches
        switches.multiscan_man = bool(snapshot.get("msc_man", 0))
        switches.multiscan_auto = bool(snapshot.get("msc_auto", 0))
        switches.gcs_auto = bool(snapshot.get("gcs", 0))
        switches.sys1_on = bool(snapshot.get("sys1", 0))
        switches.sys2_on = bool(snapshot.get("sys2", 0))
        #region debug-point wxr-selector-snapshot
        debug_event(
            "wxr.selector.snapshot",
            board_id=str(board_id),
            multiscan_man=bool(switches.multiscan_man),
            multiscan_auto=bool(switches.multiscan_auto),
            gcs_auto=bool(switches.gcs_auto),
            sys1_on=bool(switches.sys1_on),
            sys2_on=bool(switches.sys2_on),
        )
        #endregion
        if self._lvars:
            self._apply_wxr_selectors(board_id)

    def _handle_wxr_selector_switch(
        self,
        board_id: str,
        device_name: str,
        pressed: bool,
    ) -> None:
        if self._suppress_panel_inputs_due_to_crosstalk(board_id):
            return
        self._note_pedestal_crosstalk_activity(board_id)
        runtime = self._runtimes.get(board_id)
        if not runtime:
            return

        switches = runtime.wxr_switches
        now = time.monotonic()
        prev_hw = switches.selector_hw_state.get(device_name)
        if prev_hw is not None and prev_hw == pressed:
            return
        last_at = switches.selector_last_at.get(device_name, 0.0)
        if now - last_at < WXR_SELECTOR_DEBOUNCE_SEC:
            return
        switches.selector_last_at[device_name] = now
        switches.selector_hw_state[device_name] = pressed

        if device_name == "MultiScan-MAN":
            switches.multiscan_man = pressed
        elif device_name == "MultiScan-AUTO":
            switches.multiscan_auto = pressed
        elif device_name == "GCS-Auto":
            switches.gcs_auto = pressed
        elif device_name == "SYS-1":
            switches.sys1_on = pressed
        elif device_name == "SYS-2":
            switches.sys2_on = pressed
        else:
            return

        #region debug-point wxr-selector-switch
        debug_event(
            "wxr.selector.switch",
            board_id=str(board_id),
            device_name=str(device_name),
            pressed=bool(pressed),
        )
        #endregion
        self.log_message.emit(
            f"HW <<< PED-WXR/{device_name} (Stellung)",
            "info",
        )
        if self._lvars:
            self._apply_wxr_selectors(board_id)

    def _apply_wxr_selectors(self, board_id: str) -> None:
        runtime = self._runtimes.get(board_id)
        if not runtime or not self._lvars:
            return

        switches = runtime.wxr_switches

        if switches.multiscan_man and not switches.multiscan_auto:
            multiscan = 0
        elif switches.multiscan_auto and not switches.multiscan_man:
            multiscan = 1
        else:
            multiscan = switches.last_multiscan

        gcs = 0 if switches.gcs_auto else 1
        sys_val = _wxr_sys_value(switches.sys1_on, switches.sys2_on)

        labels = {0: "MAN", 1: "AUTO"}
        sys_labels = {0: "SYS1", 1: "1+2", 2: "SYS2"}

        if multiscan is not None and switches.last_multiscan != multiscan:
            if self._set_wxr_lvar("L:S_WR_MULTISCAN", multiscan):
                switches.last_multiscan = multiscan
                self.log_message.emit(
                    f"Sim >>> PED-WXR/MultiScan → {labels.get(multiscan, multiscan)}",
                    "ok",
                )

        if switches.last_gcs != gcs:
            now_gcs = time.monotonic()
            if now_gcs - switches.gcs_last_apply_at < WXR_GCS_APPLY_MIN_SEC:
                return
            if self._set_wxr_lvar("L:S_WR_GCS", gcs):
                switches.last_gcs = gcs
                switches.gcs_last_apply_at = now_gcs
                self.log_message.emit(
                    f"Sim >>> PED-WXR/GCS → {labels.get(gcs, gcs)}",
                    "ok",
                )

        if sys_val is not None and switches.last_sys != sys_val:
            if self._set_wxr_lvar("L:S_WR_SYS", sys_val):
                switches.last_sys = sys_val
                self.log_message.emit(
                    f"Sim >>> PED-WXR/SYS → {sys_labels.get(sys_val, sys_val)}",
                    "ok",
                )

    def _set_wxr_lvar(self, name: str, value: int) -> bool:
        # WXR muss den Bridge-Worker nie mit TCP-Fallback blockieren.
        # Fast-Pfad: nur schnelle Wege, keine 2s-Timeout-Kette.
        return self._set_fenix_lvar(name, float(value), fast=True)

    def _crew_ansagen_pax_call_active(self) -> bool:
        """Crew Ansagen setzt L:CREW_ANSAGEN_PAX_CALL = 1 solange ein Sitz ruft."""
        raw = None
        if self._lvars is not None:
            try:
                raw = self._lvars.get_fast(CREW_ANSAGEN_PAX_CALL_LVAR, max_age=1.0)
            except Exception:
                raw = None
        if raw is None:
            try:
                from app.services.sim_backend.wasm_push import lvar_cache_get

                raw = lvar_cache_get(CREW_ANSAGEN_PAX_CALL_LVAR, max_age=1.0)
            except Exception:
                raw = None
        try:
            return raw is not None and float(raw) > 0.5
        except (TypeError, ValueError):
            return False

    def _maybe_ack_crew_ansagen_pax_call(
        self, runtime: BoardRuntime, mapping_name: str, *, pressed: bool
    ) -> bool:
        """Linkes ACP PA (CPT / ACP1-IN:11): Passagier-Ruf bestätigen."""
        if not pressed or mapping_name != ACP_CPT_PA_MAPPING:
            return False
        if not _is_acp_module(runtime.module_name):
            return False
        try:
            from app.services.serial_devices import canonical_module_name

            if canonical_module_name(runtime.module_name) != "ACP":
                return False
        except Exception:
            if _acp_runtime_prefix(runtime.module_name) != "ACP1":
                return False
        if not self._crew_ansagen_pax_call_active():
            return False
        self._set_fenix_lvar(CREW_ANSAGEN_PAX_CALL_ACK_LVAR, 1.0)
        self._set_fenix_lvar(CREW_ANSAGEN_PAX_CALL_LVAR, 0.0)
        self._set_fenix_lvar(ACP_CPT_PA_LED_LVAR, 0.0)
        # Mind. 1.2 s hochhalten — Crew Ansagen pollt nicht unter ~800 ms.
        self._ecam_pending_releases.append(
            (time.monotonic() + 1.2, CREW_ANSAGEN_PAX_CALL_ACK_LVAR, 0.0)
        )
        board_id = str(getattr(runtime, "board_id", "") or "")
        if board_id:
            self._acp_local_annu_feedback(board_id, mapping_name, True)
        self.log_message.emit(
            "[ACP] Passagier-Ruf bestätigt (PA links / PED-ACP1-PA).",
            "ok",
        )
        return True

    def _acp_gsx_on_ground(self) -> bool:
        backend = self._sim_backend
        if backend is None:
            return False
        try:
            raw = backend.get_simvar("SIM ON GROUND", "Bool")
        except Exception:
            return False
        if raw is None:
            return False
        try:
            return bool(int(raw))
        except (TypeError, ValueError):
            return bool(raw)

    def _pulse_acp_gsx_led(self, mapping_name: str) -> None:
        """Frueher: kurzer I_ASP_*-Puls (0.18s), der die echte Fenix-Ansage-LED
        sofort wieder ausknipste. LED-Feedback laeuft nur noch lokal ueber
        `_acp_local_annu_feedback` (Hold solange Taste gedrueckt)."""
        del mapping_name
        return

    def _should_handle_acp_gsx_mapping(self, mapping_name: str) -> bool:
        return _is_acp_gsx_mapping(mapping_name, self._acp_gsx_hotkeys)

    def _trigger_acp_gsx_hotkey(
        self, runtime: BoardRuntime, mapping_name: str, *, pressed: bool
    ) -> bool:
        #region debug-point gsx-acp-buttons:trigger-enter
        debug_event(
            "acp.gsx.trigger.enter",
            board_id=str(getattr(runtime, "board_id", "") or ""),
            module=str(runtime.module_name),
            mapping_name=str(mapping_name),
            pressed=bool(pressed),
        )
        #endregion
        if not _is_acp_module(runtime.module_name) or not pressed:
            return False
        if self._maybe_ack_crew_ansagen_pax_call(
            runtime, mapping_name, pressed=pressed
        ):
            return True
        now = time.monotonic()
        last_press_at = self._acp_gsx_last_press_at.get(mapping_name, 0.0)
        #region debug-point gsx-acp-buttons:trigger-debounce
        debug_event(
            "acp.gsx.trigger.debounce",
            mapping_name=str(mapping_name),
            now_ms=int(now * 1000),
            last_press_ms=int(last_press_at * 1000),
            delta_ms=int((now - last_press_at) * 1000),
        )
        #endregion
        if now - last_press_at < 0.14:
            return False
        self._acp_gsx_last_press_at[mapping_name] = now
        spec = self._acp_gsx_hotkeys.get(mapping_name)
        #region debug-point gsx-acp-buttons:trigger-spec
        debug_event(
            "acp.gsx.trigger.spec",
            mapping_name=str(mapping_name),
            spec_found=bool(spec is not None),
        )
        #endregion
        if spec is None:
            return False
        label, hotkey, require_ground = spec
        self._pulse_acp_gsx_led(mapping_name)
        if require_ground and not self._acp_gsx_on_ground():
            self.log_message.emit(
                f"[ACP-GSX] {mapping_name}: {label} nur am Boden.",
                "info",
            )
            return False
        if pyautogui is None and not (sys.platform == "win32" and ctypes is not None):
            if not self._acp_gsx_missing_logged:
                self._acp_gsx_missing_logged = True
                self.log_message.emit(
                    "[ACP-GSX] pyautogui fehlt - bitte `pip install pyautogui` ausfuehren.",
                    "warn",
                )
            return False
        try:
            target_title, target_ok = _ensure_gsx_target_window()
            #region debug-point gsx-acp-buttons:trigger-target
            debug_event(
                "acp.gsx.trigger.target",
                mapping_name=str(mapping_name),
                label=str(label),
                hotkey="|".join(hotkey),
                require_ground=bool(require_ground),
                target_title=str(target_title or ""),
                target_ok=bool(target_ok),
            )
            #endregion
            if not target_ok:
                # Fokussieren hat nicht geklappt (MSFS/GSX nicht im Vordergrund
                # und Umschalten fehlgeschlagen) -- die Taste trotzdem senden
                # (viele GSX-Hotkeys werden global von Couatl/FSDT abgefangen
                # und brauchen keinen Fokus). Vorher wurde hier faelschlich
                # `return False` ausgefuehrt, wodurch _send_hotkey() NIE
                # aufgerufen wurde, obwohl die Logmeldung das Gegenteil
                # behauptete -- das war die Ursache dafuer, dass GSX sich
                # nicht mehr oeffnen liess.
                self.log_message.emit(
                    f"[ACP-GSX] {mapping_name}: MSFS/GSX nicht im Vordergrund "
                    f"({target_title or 'unbekannt'}) — Sim-Taste wird trotzdem gesendet.",
                    "warn",
                )
            _send_hotkey(hotkey)
            time.sleep(0.02)
        except Exception as exc:
            #region debug-point gsx-acp-buttons:trigger-error
            debug_event(
                "acp.gsx.trigger.error",
                mapping_name=str(mapping_name),
                error=str(exc),
            )
            #endregion
            self.log_message.emit(
                f"[ACP-GSX] Hotkey fuer {mapping_name} fehlgeschlagen: {exc}",
                "warn",
            )
            return False
        #region debug-point gsx-acp-buttons:trigger-ok
        debug_event(
            "acp.gsx.trigger.ok",
            mapping_name=str(mapping_name),
            label=str(label),
            hotkey="|".join(hotkey),
            target_title=str(target_title or ""),
        )
        #endregion
        self.log_message.emit(
            f"GSX >>> ACP/{mapping_name} ({'+'.join(hotkey)}) "
            f"→ {label} [{target_title or 'MSFS'}]",
            "ok",
        )
        return True

    def _set_wxr_analog(self, name: str, value: float) -> bool:
        return self._set_fenix_lvar(name, value)

    def _fenix_wasm_live(self) -> bool:
        from app.services.wasm_interface_service import WasmInterfaceService

        if WasmInterfaceService.instance().is_connected:
            return True
        backend = self._sim_backend
        return (
            backend is not None
            and getattr(backend, "name", "") == "mobiflight_push"
            and backend.ping()
        )

    def _fenix_lvar_path_ready(self) -> bool:
        from app.services.wasm_interface_service import WasmInterfaceService

        return WasmInterfaceService.instance().is_connected

    def _log_ecam_blockers(self) -> None:
        backend = self._sim_backend
        backend_name = getattr(backend, "name", "?") if backend else "?"
        route = getattr(backend, "lvar_route", "") if backend else ""
        self.log_message.emit(
            f"ECAM-Diagnose: Sim-Backend={backend_name}, Weg={route or 'unbekannt'}",
            "warn",
        )
        from app.services.wasm_interface_service import WasmInterfaceService

        if not WasmInterfaceService.instance().is_connected:
            self.log_message.emit(
                "ECAM-Diagnose: wasm_interface.py nicht verbunden — "
                "MSFS starten (mobiflight-event-module).",
                "error",
            )

        for board_id, runtime in self._runtimes.items():
            if runtime.module_name != "PED-ECAM-SW":
                continue
            board = next((b for b in self._boards if b.id == board_id), None)
            if not board or not board.serial_port:
                continue
            mode = pro_micro_port_mode(board.serial_port, fast=True)
            if mode == "busy":
                access = describe_com_port_access(board.serial_port)
                detail = access.message or (
                    f"{board.serial_port}: COM-Port belegt — andere App schließen."
                )
                self.log_message.emit(f"ECAM-Diagnose: {detail}", "error")
            elif mode == "bootloader":
                self.log_message.emit(
                    f"ECAM-Diagnose: {board.serial_port} = Bootloader — "
                    "USB abziehen & einstecken.",
                    "error",
                )
            elif board_id not in self._serial_ports:
                self.log_message.emit(
                    f"ECAM-Diagnose: {board.serial_port} nicht verbunden.",
                    "error",
                )
            elif not runtime.hardware_ready:
                self.log_message.emit(
                    f"ECAM-Diagnose: {board.serial_port} — Firmware antwortet nicht "
                    "(PED-ECAM-SW v2.1 flashen).",
                    "error",
                )

    def _log_ecam_action_failed(self, module_name: str, mapping_name: str) -> None:
        warn_key = f"ecam-fail:{mapping_name}"
        now = time.monotonic()
        if now - self._unmapped_log_at.get(warn_key, 0.0) < 6.0:
            return
        self._unmapped_log_at[warn_key] = now
        if not self._fenix_lvar_path_ready():
            self.log_message.emit(
                f"[{module_name}] {mapping_name}: Fenix-LVar blockiert — "
                "WASM nicht geladen. MSFS neu starten.",
                "error",
            )
            self._log_ecam_blockers()
            return
        self.log_message.emit(
            f"[{module_name}] ECAM-Taste fehlgeschlagen: {mapping_name}",
            "warn",
        )

    def _execute_tcas_hardware_button(self, resolved_name: str, *, pressed: bool = True) -> bool:
        mapping = None
        for runtime in self._runtimes.values():
            if runtime.module_name != "ATC-TCAS":
                continue
            mapping = runtime.input_index.get(resolved_name)
            if mapping is not None:
                break
        if mapping is None:
            return False
        return self._execute_tcas_panel_input(resolved_name, pressed, mapping)

    def _tcas_lvar_client(self):
        from app.services.tcas_lvar_client import TcasLvarClient

        if self._sim_backend is None:
            return None
        return TcasLvarClient(self._sim_backend)

    def _execute_tcas_panel_input(
        self, resolved_name: str, pressed: bool, mapping: InputMapping
    ) -> bool:
        from app.services.tcas_commands import execute_tcas_hardware

        lvar = self._tcas_lvar_client()
        if lvar is None:
            return False
        # NICHT bei not pressed abbrechen: needs_release-Aktionen (z. B. XPDR_1
        # „System - Set“) müssen die Release-Flanke an execute_tcas_hardware
        # durchreichen (setzt S_XPDR_ATC=1). execute_tcas_hardware liefert für
        # alle anderen Tasten bei not pressed selbst False zurück.
        return execute_tcas_hardware(
            resolved_name, pressed, lvar, self._sim_backend
        )

    def _cpt_door_mf_analog_code(self, action: str, raw: int) -> str | None:
        """MobiFlight-Analogformel aus Mapping (@ 1023 / 0 max 1 min (>L:…))."""
        command = _normalized_action(action)
        match = re.search(
            r"@\s*([\d.]+)\s*/\s*0\s*max\s*([\d.]+)\s*min\s*\(>L:([^)]+)\)",
            command,
            re.IGNORECASE,
        )
        if not match:
            return None
        divisor = float(match.group(1))
        max_val = float(match.group(2))
        short = match.group(3).strip()
        if not divisor:
            return None
        return f"{int(raw)} {divisor:g} / 0 max {max_val:g} min (>L:{short})"

    def _cpt_door_write_one_lvar(
        self,
        name: str,
        value: float,
        *,
        raw: int | None,
        action: str,
        mf_only: bool = False,
        fast: bool = False,
    ) -> bool:
        from app.services.tcas_mf_writer import _write_lvar_direct, pump_fenix_settle
        from app.services.wasm_interface_service import WasmInterfaceService

        key = name if name.startswith("L:") else f"L:{name}"
        short = key[2:]
        scaled = max(0.0, min(1.0, float(value)))
        mf_settle = 0.0 if fast else 0.04

        from app.services.sim_backend.wasm_push import emit_lvar_push as _push_lvar

        if raw is not None and action:
            mf_code = self._cpt_door_mf_analog_code(action, raw)
            if mf_code:
                svc = WasmInterfaceService.instance()
                if svc.is_connected and svc.send_mf_command(
                    f"MF.SimVars.Set.1 {mf_code}",
                    settle_s=mf_settle,
                    lane="rmp",
                ):
                    _push_lvar(key, scaled)
                    if not fast:
                        pump_fenix_settle(rounds=1, settle_s=0.01)
                    return True

        svc = WasmInterfaceService.instance()
        if svc.is_connected and svc.send_mf_command(
            f"MF.SimVars.Set.1 {scaled:g} (>L:{short})",
            settle_s=0.0 if fast else 0.05,
            lane="rmp",
        ):
            _push_lvar(key, scaled)
            if not fast:
                pump_fenix_settle(rounds=1, settle_s=0.01)
            return True

        if mf_only:
            if fast:
                # Im Fast-Pfad: KEIN TCP-Fallback (_set_fenix_lvar kann über
                # WasmBridgeClient bis zu 2 s blockieren). Poti-Update wird beim
                # nächsten Poll-Interval nachgeholt.
                if _write_lvar_direct(key, scaled):
                    return True
                return False
            if self._set_fenix_lvar(key, scaled):
                pump_fenix_settle(rounds=1, settle_s=0.01)
                return True
            return False

        if _write_lvar_direct(key, scaled):
            if not fast:
                pump_fenix_settle(rounds=1, settle_s=0.01)
            return True
        if not fast and self._set_fenix_lvar(key, scaled):
            return True
        return False

    def _cpt_door_mf_action_for(self, raw: int, lvar: str) -> str:
        short = lvar[2:] if lvar.startswith("L:") else lvar
        return f"MSFS2020CustomInputAction | @ 1023 / 0 max 1 min (>L:{short})"

    def _cpt_door_mf_set_direct(self, lvar: str, value: float) -> bool:
        from app.services.wasm_interface_service import WasmInterfaceService

        short = lvar[2:] if lvar.startswith("L:") else lvar
        svc = WasmInterfaceService.instance()
        if svc.is_connected and svc.send_mf_command(
            f"MF.SimVars.Set.1 {float(value):g} (>L:{short})",
            settle_s=0.04,
            lane="rmp",
        ):
            return True
        return bool(_send_lvar_calc(self._sim_backend, f"{float(value):g} (>L:{short})"))

    def _cpt_door_write_integ_targets(
        self, raw: int, scaled: float, action_norm: str
    ) -> bool:
        """INTEG-LT (A1) → INTEG MAIN + INT LT PED.

        SimConnect-Calls: max 10 Hz (100ms). Zwischen den Writes wird nur der
        letzte Wert gespeichert. Backlight-Sync nur nach erfolgreichem Write.
        """
        now = time.monotonic()
        pct_hw = scaled * 100.0

        # Letzten Wert merken — wird nach Rate-Limit-Ablauf geschrieben
        self._integ_write_pending = (raw, scaled, action_norm, pct_hw)

        last_write = getattr(self, "_integ_write_at", 0.0)
        if now - last_write < 0.10:
            # Rate-limited: noch kein SimConnect-Call, Backlight noch nicht synced.
            # Wird beim nächsten Ablauf des Timers oder explizitem Flush nachgeholt.
            return True

        self._integ_write_at = now
        self._integ_write_pending = None
        return self._do_write_integ(raw, scaled, pct_hw)

    def _do_write_integ(self, raw: int, scaled: float, pct_hw: float) -> bool:
        """Führt den tatsächlichen SimConnect-Write + Backlight-Sync aus."""
        ok = False
        ok_ped = False
        for lvar in CPT_DOOR_INTEG_PRIMARY_LVARS:
            tgt_action = self._cpt_door_mf_action_for(raw, lvar)
            if self._cpt_door_write_one_lvar(
                lvar, scaled, raw=raw, action=tgt_action, mf_only=True, fast=True,
            ):
                ok = True
                if lvar == PEDESTAL_INT_LT_PED_LVAR:
                    ok_ped = True
        if not ok:
            if self._cpt_door_write_one_lvar(
                PEDESTAL_INT_LT_PED_LVAR, scaled, raw=raw,
                action=self._cpt_door_mf_action_for(raw, PEDESTAL_INT_LT_PED_LVAR),
                mf_only=True, fast=True,
            ):
                ok = True
                ok_ped = True
        if ok_ped and not getattr(self, "_cpt_door_integ_ped_logged", False):
            self._cpt_door_integ_ped_logged = True
            self.log_message.emit(
                "CPT-DOOR: INTEG-LT → INT LT PED (Sim-LVar).", "ok",
            )
        if ok:
            for board_id in self._rmp_board_ids():
                self._rmp_sync_backlight(board_id, force=False)
            for board_id, runtime in self._runtimes.items():
                if (
                    _is_acp_module(runtime.module_name)
                    and board_id in self._serial_ports
                ):
                    self._acp_sync_backlight(board_id, force=False)
            readback_ok = any(
                self._cpt_door_analog_readback_ok(lvar, scaled)
                for lvar in CPT_DOOR_INTEG_PROBE_LVARS
            )
            if not readback_ok:
                self._cpt_door_warn_integ_readback_once()
        return ok

    def _cpt_door_sync_pedestal_backlights(
        self, pct_hint: float | None = None
    ) -> None:
        """RMP-Backlight nach INTEG-Poti — max. alle 250ms.

        RMP/TCAS/WXR/ACP/ECAM lesen nur L:A_PED_LIGHTING_PEDESTAL (ped_only).
        pct_hint wird nicht mehr an andere Panels durchgereicht.
        """
        del pct_hint
        now = time.monotonic()
        if now - self._cpt_door_pedestal_bl_sync_at < 0.25:
            return
        self._cpt_door_pedestal_bl_sync_at = now
        for board_id in self._rmp_board_ids():
            self._rmp_sync_backlight(board_id, force=False)
        for board_id, runtime in self._runtimes.items():
            if (
                _is_acp_module(runtime.module_name)
                and board_id in self._serial_ports
            ):
                self._acp_sync_backlight(board_id, force=False)

    def _cpt_door_analog_readback_ok(self, name: str, scaled: float) -> bool:
        if not self._lvars:
            return True
        read = _tcas_lvar_percent(self._lvars, name)
        if read is None:
            return True
        return abs(read - scaled * 100.0) <= 10.0

    def _cpt_door_warn_integ_readback_once(self) -> None:
        if getattr(self, "_cpt_door_integ_write_fail_logged", False):
            return
        self._cpt_door_integ_write_fail_logged = True
        self.log_message.emit(
            "CPT-DOOR: INTEG-LT geschrieben, Sim-Readback fehlt "
            "(VC prüfen — ggf. nur INT LT PED aktiv).",
            "warn",
        )

    def _set_cpt_door_analog_lvar(
        self,
        name: str,
        value: float,
        *,
        raw: int | None = None,
        action: str = "",
        mapping_name: str = "",
    ) -> bool:
        """CPT-DOOR Poti → Fenix (MF-WASM zuerst, wie Flood)."""
        if not action or raw is None or not self._lvars:
            return False
        action_norm = _normalized_action(action)
        target = _extract_write_lvar(action_norm) or name
        scaled = _mobiflight_analog_value(action_norm, int(raw))
        if scaled is None:
            return False
        key = target if target.startswith("L:") else f"L:{target}"
        is_integ = mapping_name == "INTEG-LT" or "INTEG" in key.upper()

        if is_integ:
            return self._cpt_door_write_integ_targets(int(raw), scaled, action_norm)

        if self._cpt_door_write_one_lvar(
            key, scaled, raw=int(raw), action=action_norm, fast=True
        ):
            return True
        # Kein WasmBridgeClient-Fallback (2s Timeout) auf Poti-Pfad.
        # _write_lvar_direct ist der einzige schnelle Fallback.
        # WICHTIG: lokaler Import hier (nicht nur in _cpt_door_write_one_lvar!) --
        # ohne diesen Import war _write_lvar_direct an dieser Stelle ein
        # undefiniertere Name (NameError zur Laufzeit, pyflakes F821), der
        # diesen Poti-Fallback bei jedem Aufruf lautlos hat scheitern lassen.
        from app.services.tcas_mf_writer import _write_lvar_direct

        if _write_lvar_direct(key, scaled):
            return True
        return False

    def _cpt_door_channel_key(self, board_id: str, dev: str) -> str:
        return f"{board_id}:{dev}"

    def _cpt_door_channel_floats(self, board_id: str, dev: str) -> bool:
        """ADC schwebt (typ. 200–450) ohne je 0 oder 1023 gesehen zu haben."""
        key = self._cpt_door_channel_key(board_id, dev)
        lo, hi = self._cpt_door_analog_range.get(key, (1023, 0))
        if lo <= CPT_DOOR_ANALOG_TRUST_LOW:
            return False
        if hi >= CPT_DOOR_ANALOG_TRUST_HIGH:
            return False
        if lo >= CPT_DOOR_FLOAT_BAND_LO and hi <= CPT_DOOR_FLOAT_BAND_HI:
            return True
        if hi - lo < 130 and lo > 150:
            return True
        return False

    def _cpt_door_sim_integ_percent(self) -> float | None:
        """Captain INTEG aus Fenix (MIP INTEG* oder INT LT PED) fuer CPT-DOOR-BL."""
        if not self._lvars:
            return None
        if _ann_lt_test_active(self._lvars):
            return 100.0
        best: float | None = None
        for probe in CPT_DOOR_INTEG_PROBE_LVARS:
            pct = _tcas_lvar_percent(self._lvars, probe)
            if pct is None:
                continue
            if best is None or pct > best:
                best = pct
        return best

    def _cpt_door_backlight_percent(self, runtime: BoardRuntime) -> float:
        """Backlight nur Sim INTEG MAIN — HW-Poti schreibt per Filter erst in die Sim-LVar."""
        del runtime
        sample = self._cpt_door_sim_integ_percent()
        return sample if sample is not None else 0.0

    def _set_fenix_lvar(
        self, name: str, value: float, *, require_wasm: bool = False, fast: bool = False
    ) -> bool:
        """Fenix-LVar über PanelHubRmp (fenix_mf_write) — kein Fake-OK auf Acp/Other."""
        from app.services.fenix_mf_write import fenix_mf_set_lvar

        if fenix_mf_set_lvar(name, value, settle_s=0.0 if fast else 0.02):
            return True
        if fast:
            return False
        key = name if name.startswith("L:") else f"L:{name}"
        if value == int(value):
            calc = f"{int(value)} (>L:{key[2:]})"
        else:
            calc = f"{value:g} (>L:{key[2:]})"
        if _send_lvar_calc(self._sim_backend, calc):
            return True
        if require_wasm and not self._fenix_wasm_live():
            return False
        if not self._lvars:
            return False
        return bool(self._lvars.set(key, value))

    def _pulse_ecam_switch(self, name: str, value: float) -> bool:
        """ECAM-Korry: Fenix erwartet ++ / kurzen 0→1-Impuls (nicht nur Set=1)."""
        from app.services.fenix_mf_write import fenix_mf_calc, fenix_mf_pulse_high

        key = name if str(name).startswith("L:") else f"L:{name}"
        if fenix_mf_calc(f"({key}) ++ (>{key})", settle_s=0.05):
            return True
        if fenix_mf_pulse_high(key, settle_s=0.08):
            return True
        return self._set_fenix_lvar(key, float(value), require_wasm=False)

    def _ecam_isr_bit_from_name(self, hardware_name: str) -> int | None:
        prefix = "InputShifter:"
        if not hardware_name.startswith(prefix):
            return None
        try:
            return int(hardware_name[len(prefix) :])
        except ValueError:
            return None

    def _acp_collect_annu_diag(self, board_id: str) -> dict[str, object]:
        runtime = self._runtimes.get(board_id)
        if not runtime:
            return {}
        annu_count = sum(
            1 for bit, _ in runtime.led_mappings if bit >= ACP_BACKLIGHT_SR_BITS
        )
        lit_bits = [
            bit
            for bit, _ in runtime.led_mappings
            if bit >= ACP_BACKLIGHT_SR_BITS and runtime.led_bit_state.get(bit, 0)
        ]
        ped_raw = None
        ped_pct = None
        if self._lvars:
            try:
                from app.services.sim_backend.wasm_push import lvar_cache_get

                ped_raw = lvar_cache_get("L:A_PED_LIGHTING_PEDESTAL", max_age=5.0)
            except Exception:
                ped_raw = None
            ped_pct = _pedestal_int_lt_ped_percent(
                self._lvars, self._simvars, ped_only=True
            )
        asp_samples: dict[str, object] = {}
        for _bit, mapping in runtime.led_mappings:
            if _bit < ACP_BACKLIGHT_SR_BITS:
                continue
            src = (mapping.source or "").strip()
            if "I_ASP" not in src.upper():
                continue
            raw = _read_source_value(src, self._lvars, max_age=1.0) if self._lvars else None
            asp_samples[mapping.name] = raw
        held = int(getattr(runtime, "acp_annu_held_bit", -1) or -1)
        return {
            "module": runtime.module_name,
            "gsx_hotkeys": len(self._acp_gsx_hotkeys),
            "output_push": self._wasm_output_push_active,
            "serial_paused": self._serial_writes_paused(board_id, acp_led_write=True),
            "disco": runtime.disco_active,
            "hw_ready": runtime.hardware_ready,
            "bl_init": runtime.acp_backlight_init_done,
            "bl_pwm": runtime.acp_bl_pwm_sent,
            "an_pwm": runtime.acp_an_pwm_sent,
            "held_bit": held,
            "exclusive_until": runtime.acp_annu_exclusive_until,
            "ac_power": self._pedestal_ac_powered(),
            "ped_pct": ped_pct,
            "ped_raw": ped_raw,
            "annu_mappings": annu_count,
            "lit_bits": lit_bits,
            "asp": asp_samples,
        }

    def _acp_log_annu_diag(
        self,
        board_id: str,
        reason: str,
        *,
        level: str = "info",
        force: bool = False,
        min_interval: float = 6.0,
    ) -> None:
        now = time.monotonic()
        if not force and now - self._acp_annu_diag_logged_at.get(board_id, 0.0) < min_interval:
            return
        self._acp_annu_diag_logged_at[board_id] = now
        diag = self._acp_collect_annu_diag(board_id)
        if not diag:
            return
        asp_items = list(diag.get("asp", {}).items())
        asp_txt = ", ".join(
            f"{name}={'ON' if _asp_indicator_lit(val) else 'off'}"
            for name, val in asp_items[:5]
        )
        ped_raw = diag.get("ped_raw")
        ped_pct = diag.get("ped_pct")
        ped_txt = (
            f"{float(ped_raw):.2f}" if ped_raw is not None else "—"
        )
        pct_txt = f"{float(ped_pct):.1f}%" if ped_pct is not None else "—"
        lit_bits = diag.get("lit_bits") or []
        annu_count = int(diag.get("annu_mappings") or 0)
        held = int(diag.get("held_bit") or -1)
        msg = (
            f"[ACP-ANNU] {diag.get('module', '?')} — {reason} | "
            f"GSX={'an' if diag.get('gsx_hotkeys') else 'aus'} | "
            f"Push={'OK' if diag.get('output_push') else 'NEIN'} | "
            f"Serial={'PAUSE' if diag.get('serial_paused') else 'OK'} | "
            f"BL={diag.get('bl_pwm')} AN={diag.get('an_pwm')} | "
            f"PED={ped_txt} ({pct_txt}) | "
            f"AC={'ja' if diag.get('ac_power') else 'nein'} | "
            f"Annun {len(lit_bits)}/{annu_count} an"
        )
        if asp_txt:
            msg += f" | {asp_txt}"
        if held >= ACP_BACKLIGHT_SR_BITS:
            msg += f" | Taste-Hold bit {held}"
        self.log_message.emit(msg, level)

    def _acp_annu_bit_for_button(
        self, runtime: BoardRuntime, mapping_name: str
    ) -> int | None:
        aliases = {
            "PED-ACP1-INT": "PED-ACP1-MECH",
            "PED-ACP1-CAB": "PED-ACP1-ATT",
            "PED-ACP2-INT": "PED-ACP2-MECH",
            "PED-ACP2-CAB": "PED-ACP2-ATT",
        }
        names = (mapping_name, aliases.get(mapping_name, ""))
        for bit, mapping in runtime.led_mappings:
            if bit < ACP_BACKLIGHT_SR_BITS:
                continue
            if mapping.name in names:
                return bit
        return None

    def _acp_sync_annu_leds(
        self, board_id: str, runtime: BoardRuntime, *, force: bool = False
    ) -> bool:
        """ANNU-LEDs aus allen Sim-I_ASP_* — plus lokales Tasten-Hold."""
        if not self._lvars:
            return False
        on_sidecar = self._acp_sidecar_owns_serial(board_id, runtime)
        # Panel Hub: AcpSimLedSync + Sidecar — Bridge nicht nochmal per Hook.
        if on_sidecar and runtime.module_name in self._local_skip_modules:
            return False
        if board_id not in self._serial_ports and not on_sidecar:
            return False
        if (
            runtime.acp_backlight_init_done
            and runtime.acp_bl_pwm_sent <= 0
            and _tcas_ac_bus_powered(self._lvars)
        ):
            pct = _pedestal_int_lt_ped_percent(
                self._lvars, self._simvars, ped_only=True
            )
            if pct > TCAS_BACKLIGHT_CONFIRM_MIN_PCT:
                self._acp_sync_backlight(board_id, force=True)
        now = time.monotonic()

        if _ann_lt_test_active(self._lvars):
            changed = False
            for bit, _ in runtime.led_mappings:
                if bit < ACP_BACKLIGHT_SR_BITS:
                    continue
                if runtime.led_bit_state.get(bit) != 1:
                    runtime.led_bit_state[bit] = 1
                    changed = True
            if changed or force:
                bl = max(0, min(255, runtime.feltypaede_bl_pwm))
                an = max(ECAM_MIN_AN_PWM, min(255, bl or ECAM_DEFAULT_AN_PWM))
                if on_sidecar:
                    hook = getattr(self, "_acp_sidecar_led_hook", None)
                    if hook is not None:
                        try:
                            hook(
                                runtime.module_name,
                                sum(1 << bit for bit in range(7, 16)),
                                max(bl, ACP_ANNU_BL_FLOOR),
                                ACP_ANNU_LIT_PWM,
                                True,
                            )
                        except Exception:
                            pass
                    return changed
                hook = getattr(self, "_acp_sidecar_led_hook", None)
                if hook is not None and board_id not in self._serial_ports:
                    mask = sum(1 << bit for bit in range(7, 16))
                    try:
                        hook(runtime.module_name, mask, max(bl, ACP_ANNU_BL_FLOOR), ACP_ANNU_LIT_PWM, True)
                    except Exception:
                        pass
                    return changed
                self._acp_send_bl_an(board_id, bl, an)
            return changed

        # Lokales Hold (Taste gedrückt): nur diese LED — TX ist exklusiv.
        held = int(getattr(runtime, "acp_annu_held_bit", -1) or -1)
        if held >= ACP_BACKLIGHT_SR_BITS:
            want_bits = {held}
        else:
            # Alle lit I_ASP_* gleichzeitig (SEND + VOICE + PA/CALL).
            want_bits = set()
            for bit, mapping in runtime.led_mappings:
                if bit < ACP_BACKLIGHT_SR_BITS:
                    continue
                raw = _read_source_value(
                    mapping.source or "", self._lvars, max_age=0.5
                )
                if _asp_indicator_lit(raw):
                    want_bits.add(bit)
                s_name = (mapping.source or "").replace("L:I_", "L:S_", 1)
                if s_name != (mapping.source or ""):
                    s_raw = _read_source_value(s_name, self._lvars, max_age=0.5)
                    if _asp_indicator_lit(s_raw):
                        want_bits.add(bit)
            # Crew Ansagen: aktiver Pax-Call hält PA-LED am linken ACP (CPT).
            if (
                _acp_runtime_prefix(runtime.module_name) == "ACP1"
                and self._crew_ansagen_pax_call_active()
            ):
                pa_bit = self._acp_annu_bit_for_button(runtime, ACP_CPT_PA_MAPPING)
                if pa_bit is not None:
                    want_bits.add(pa_bit)
                    self._set_fenix_lvar(ACP_CPT_PA_LED_LVAR, 1.0)

        changed = False
        for bit, _ in runtime.led_mappings:
            if bit < ACP_BACKLIGHT_SR_BITS:
                continue
            want = 1 if bit in want_bits else 0
            if runtime.led_bit_state.get(bit) != want:
                runtime.led_bit_state[bit] = want
                changed = True

        if changed or force:
            if want_bits:
                self._acp_set_backlight_enable_bits(runtime, enabled=True)
            bl = self._acp_effective_bl_pwm(
                runtime, max(0, min(255, runtime.feltypaede_bl_pwm))
            )
            if bl <= 0 and want_bits:
                bl = max(ECAM_MIN_BL_PWM, min(255, ACP_BL_HOLD_PWM))
            an = self._acp_resolve_an_pwm(runtime, bl)
            if want_bits:
                an = max(an, ACP_ANNU_LIT_PWM)
            if on_sidecar:
                hook = getattr(self, "_acp_sidecar_led_hook", None)
                if hook is not None:
                    try:
                        hook(runtime.module_name, self._acp_build_sr_mask(runtime), bl, an, False)
                    except Exception:
                        pass
                    if want_bits:
                        self._acp_annu_keepalive_at[board_id] = now
                return changed
            hook = getattr(self, "_acp_sidecar_led_hook", None)
            if hook is not None and board_id not in self._serial_ports:
                mask = self._acp_build_sr_mask(runtime)
                try:
                    hook(runtime.module_name, mask, bl, an, False)
                except Exception:
                    pass
                if want_bits:
                    self._acp_annu_keepalive_at[board_id] = now
                return changed
            self._acp_send_bl_an(board_id, bl, an)
            if want_bits:
                self._acp_annu_keepalive_at[board_id] = now
        return changed

    def _acp_any_annu_lit(self, runtime: BoardRuntime) -> bool:
        return any(
            runtime.led_bit_state.get(bit, 0)
            for bit, _ in runtime.led_mappings
            if bit >= ACP_BACKLIGHT_SR_BITS
        )

    def _acp_annu_active(self, runtime: BoardRuntime) -> bool:
        held = int(getattr(runtime, "acp_annu_held_bit", -1) or -1)
        return held >= ACP_BACKLIGHT_SR_BITS or self._acp_any_annu_lit(runtime)

    def _acp_effective_bl_pwm(self, runtime: BoardRuntime, bl_pwm: int) -> int:
        """Feltypaede braucht mindestens ~100 BL damit Annunciatoren sichtbar sind."""
        bl = max(0, min(255, int(bl_pwm)))
        if self._acp_annu_active(runtime):
            bl = max(bl, ACP_ANNU_BL_FLOOR)
        return bl

    def _acp_resolve_an_pwm(self, runtime: BoardRuntime, bl_pwm: int) -> int:
        an = max(0, min(255, int(runtime.feltypaede_an_pwm or bl_pwm)))
        if self._acp_any_annu_lit(runtime):
            an = max(an, ACP_ANNU_LIT_PWM)
        held = int(getattr(runtime, "acp_annu_held_bit", -1) or -1)
        if held >= ACP_BACKLIGHT_SR_BITS:
            an = max(an, ACP_ANNU_LIT_PWM)
        return an

    def _acp_local_annu_feedback(
        self, board_id: str, mapping_name: str, pressed: bool
    ) -> None:
        """ANNU-LED solange Taste gehalten wird — kein kurzes Aufblitzen."""
        runtime = self._runtimes.get(board_id)
        if (
            not runtime
            or not _is_acp_module(runtime.module_name)
            or runtime.disco_active
        ):
            return
        if (
            board_id not in self._serial_ports
            and not self._acp_sidecar_owns_serial(board_id, runtime)
        ):
            return
        bit = self._acp_annu_bit_for_button(runtime, mapping_name)
        if bit is None:
            return
        if not pressed:
            if int(getattr(runtime, "acp_annu_held_bit", -1) or -1) == bit:
                runtime.acp_annu_held_bit = -1
                runtime.acp_annu_exclusive_bit = -1
                runtime.acp_annu_exclusive_until = 0.0
                self._acp_sync_annu_leds(board_id, runtime, force=True)
            return
        now = time.monotonic()
        runtime.acp_annu_held_bit = bit
        runtime.acp_annu_exclusive_bit = bit
        runtime.acp_annu_exclusive_until = now + 2.0
        self._acp_set_backlight_enable_bits(runtime, enabled=True)
        for ann_bit, _ in runtime.led_mappings:
            if ann_bit < ACP_BACKLIGHT_SR_BITS:
                continue
            runtime.led_bit_state[ann_bit] = 1 if ann_bit == bit else 0
        bl = self._acp_effective_bl_pwm(
            runtime,
            max(ECAM_MIN_BL_PWM, min(255, int(runtime.feltypaede_bl_pwm or ACP_BL_HOLD_PWM))),
        )
        an = max(ACP_ANNU_LIT_PWM, self._acp_resolve_an_pwm(runtime, bl))
        self._acp_send_bl_an(board_id, bl, an)
        self._acp_annu_keepalive_at[board_id] = time.monotonic()
        self._acp_log_annu_diag(
            board_id,
            f"Taste {mapping_name} -> LED bit {bit}",
            force=True,
            min_interval=1.5,
        )

    def _ecam_local_led_feedback(
        self, board_id: str, hardware_name: str, pressed: bool
    ) -> None:
        runtime = self._runtimes.get(board_id)
        if not runtime or board_id not in self._serial_ports:
            return
        bit = self._ecam_isr_bit_from_name(hardware_name)
        if bit is None:
            return
        led_bit = ECAM_INPUT_LED_BITS.get(bit)
        if led_bit is None:
            return
        if pressed:
            now = time.monotonic()
            hold_until = now + ECAM_LED_HOLD_SEC
            runtime.ecam_led_hold_until[led_bit] = hold_until
            runtime.ecam_led_exclusive_bit = led_bit
            runtime.ecam_led_exclusive_until = hold_until
            runtime.ecam_korry_latched_bit = led_bit
            runtime.led_bit_state[led_bit] = 1
            runtime.ecam_led_hold_until[led_bit] = hold_until
            mask = self._build_sr_mask(runtime)
            runtime.ecam_last_sent_sr_mask = mask
            self._send_sr_mask(mask, board_id)
            bl = max(ECAM_MIN_BL_PWM, runtime.feltypaede_bl_pwm or ECAM_DEFAULT_BL_PWM)
            an = self._ecam_resolve_an_pwm(runtime, bl)
            self._ecam_send_bl_an(board_id, bl, an)

    def _ecam_startup_active(self, runtime: BoardRuntime, now: float) -> bool:
        return runtime.ecam_hw_test_until > now

    def _ecam_led_bits(self, runtime: BoardRuntime) -> tuple[int, ...]:
        return tuple(sorted({bit for bit, _ in runtime.led_mappings}))

    def _apply_ecam_startup_frame(
        self, board_id: str, runtime: BoardRuntime, mask: int, bl_pwm: int, an_pwm: int
    ) -> None:
        runtime.feltypaede_bl_pwm = max(0, min(255, bl_pwm))
        runtime.feltypaede_an_pwm = max(0, min(255, an_pwm))
        for bit in self._ecam_led_bits(runtime):
            runtime.led_bit_state[bit] = 1 if (mask >> bit) & 1 else 0
        self._send_ecam_pwm(board_id, bl_pwm, an_pwm)
        self._send_sr_mask(self._build_sr_mask(runtime), board_id)

    def _apply_wxr_default_lighting(self, board_id: str) -> None:
        """WXR: eigenständiges Backlight — kein _refresh_all_leds (flackert sonst)."""
        runtime = self._runtimes.get(board_id)
        if not runtime or board_id not in self._serial_ports:
            return
        if not runtime.wxr_backlight_init_done:
            self._wxr_init_backlight(board_id)
        else:
            self._wxr_sync_backlight(board_id, force=True)

    def _wxr_board_ids(self) -> list[str]:
        return [
            board_id
            for board_id, runtime in self._runtimes.items()
            if runtime.module_name == "PED-WXR" and board_id in self._serial_ports
        ]

    def _wxr_resolve_light_percent(
        self, board_id: str | None = None
    ) -> float | None:
        """Eigenständig: nur INT LT PED — kein Probe-/TCAS-Mix."""
        del board_id
        if not self._lvars:
            return 0.0
        return _pedestal_int_lt_ped_percent(
            self._lvars, self._simvars, ped_only=True
        )

    def _wxr_pwm_from_pedestal(self) -> tuple[int, float]:
        """INT LT PED → WXR state (Mobi-Kurve; FW invertiert duty nochmal)."""
        if not self._lvars:
            return 0, 0.0
        pct = _pedestal_int_lt_ped_percent(
            self._lvars, self._simvars, ped_only=True
        )
        return _wxr_percent_to_pwm(pct), pct

    def _wxr_blt_enabled_for_pct(self, runtime: BoardRuntime, pct: float) -> bool:
        if pct >= WXR_BLT_ON_MIN_PCT:
            runtime.wxr_blt_sr_enabled = True
        elif pct <= WXR_BLT_OFF_MAX_PCT:
            runtime.wxr_blt_sr_enabled = False
        return bool(runtime.wxr_blt_sr_enabled)

    def _wxr_send_panel_backlight(
        self,
        board_id: str,
        *,
        pwm: int | None = None,
        sr_on: bool | None = None,
    ) -> None:
        """Nur Backlight_Brt — WXR-Firmware setzt SR (0xFF/0x00) selbst mit."""
        del sr_on
        runtime = self._runtimes.get(board_id)
        port = self._serial_ports.get(board_id)
        if not runtime or not port:
            return
        if pwm is not None:
            runtime.wxr_light_last_pwm = max(0, min(254, int(pwm)))
        sent_pwm = runtime.wxr_light_last_pwm if runtime.wxr_light_last_pwm >= 0 else 0
        runtime.wxr_blt_sr_enabled = sent_pwm > 0
        want = 1 if sent_pwm > 0 else 0
        for bit, _ in runtime.led_mappings:
            runtime.led_bit_state[bit] = want
        for dev in ("Backlight_BRT", "Backlight_Brt"):
            runtime.last_output_values[dev] = sent_pwm
        payload = f'{{"device":"Backlight_Brt","state":{sent_pwm}}}\n'
        try:
            port.write(payload.encode("utf-8"))
        except (serial.SerialException, OSError, PermissionError):
            pass

    def _wxr_note_light_sample(self, key: str, value: float) -> bool:
        percent = _wxr_probe_value_to_percent(key, value)
        prev = self._wxr_light_samples.get(key)
        self._wxr_light_samples[key] = percent

        if prev is not None and abs(percent - prev) < 0.2:
            return False

        best_key = None
        best_val = -1.0
        for sample_key, sample_val in self._wxr_light_samples.items():
            if sample_val > best_val:
                best_val = sample_val
                best_key = sample_key

        if best_key is None:
            return False

        if best_val <= 0.01 and prev is not None and abs(percent - prev) < 0.2:
            return False

        source_changed = (
            best_val > 0.01 and best_key != self._wxr_light_active_key
        )
        value_changed = (
            self._wxr_light_active_key == best_key
            and prev is not None
            and abs(percent - prev) >= 0.2
        )
        if not source_changed and not value_changed:
            return False

        if source_changed:
            self._wxr_light_active_key = best_key
            short = best_key.replace("(L:", "").replace("(A:", "")[:48]
            self.log_message.emit(
                f"[WXR-BL] Beleuchtungs-Quelle: {short} = {best_val:.1f}%",
                "ok",
            )
        return True

    def _wxr_sync_backlight(
        self, board_id: str, *, force: bool = False, pct_override: float | None = None
    ) -> None:
        from app.services.sim_backend.wasm_push import lvar_cache_get

        runtime = self._runtimes.get(board_id)
        if not runtime or board_id not in self._serial_ports:
            return
        if runtime.disco_active:
            return

        now = time.monotonic()
        if (
            not force
            and now - getattr(runtime, "wxr_bl_last_sync_at", 0.0) < WXR_BL_SYNC_MIN_SEC
        ):
            return

        if self._lvars is not None and not _tcas_ac_bus_powered(self._lvars):
            if runtime.wxr_light_last_pwm != 0 or runtime.wxr_blt_sr_enabled:
                runtime.wxr_light_last_pwm = 0
                runtime.wxr_blt_sr_enabled = False
                runtime.wxr_last_light_pct = 0.0
                runtime.wxr_bl_last_sync_at = now
                self._wxr_send_panel_backlight(board_id, pwm=0)
            return

        if pct_override is not None:
            percent = max(0.0, min(100.0, float(pct_override)))
            pwm = _wxr_percent_to_pwm(percent)
        else:
            pwm, percent = self._wxr_pwm_from_pedestal()

        if percent > TCAS_BACKLIGHT_CONFIRM_MIN_PCT:
            runtime.wxr_lighting_seen = True
            runtime.wxr_lighting_confirmed = True

        if not runtime.wxr_lighting_seen and not runtime.wxr_lighting_confirmed:
            if runtime.wxr_bl_hold_started_at <= 0:
                runtime.wxr_bl_hold_started_at = now
            if now - runtime.wxr_bl_hold_started_at < WXR_BL_HOLD_MAX_SEC:
                runtime.wxr_bl_last_sync_at = now
                runtime.wxr_last_light_pct = WXR_BL_HOLD_PERCENT
                self._wxr_send_panel_backlight(
                    board_id,
                    pwm=_wxr_percent_to_pwm(WXR_BL_HOLD_PERCENT),
                )
                return
        runtime.wxr_lighting_confirmed = True
        runtime.wxr_bl_hold_started_at = 0.0

        prev_pwm = runtime.wxr_light_last_pwm
        pct_changed = (
            runtime.wxr_last_light_pct < 0
            or abs(percent - runtime.wxr_last_light_pct) >= WXR_BL_PCT_DELTA
        )
        pwm_changed = prev_pwm < 0 or abs(int(prev_pwm) - int(pwm)) >= WXR_BL_PWM_DELTA
        if not force and not pct_changed and not pwm_changed:
            return

        runtime.wxr_bl_last_sync_at = now
        runtime.wxr_last_light_pct = percent
        self._wxr_send_panel_backlight(board_id, pwm=pwm)

        log_due = now - runtime.wxr_last_bl_log_at >= 8.0
        if (pct_changed or pwm_changed) and log_due:
            self._wxr_last_log_pct = percent
            runtime.wxr_last_bl_log_at = now
            ped_raw = lvar_cache_get("L:A_PED_LIGHTING_PEDESTAL", max_age=3.0)
            ped_txt = f"{float(ped_raw):.2f}" if ped_raw is not None else "—"
            self.log_message.emit(
                f"[WXR-BL] INT LT PED={ped_txt} → {percent:.1f}% → PWM {pwm} "
                f"({'an' if pwm > 0 else 'aus'})",
                "ok" if pwm > 0 else "info",
            )

    def _wxr_hold_backlight_on(self, board_id: str) -> None:
        runtime = self._runtimes.get(board_id)
        if not runtime or board_id not in self._serial_ports:
            return
        if not self._pedestal_ac_powered():
            self._pedestal_ac_backlight_off(board_id)
            return
        if self._lvars:
            pwm, pct = self._wxr_pwm_from_pedestal()
            if pwm <= 0:
                pwm = _wxr_percent_to_pwm(WXR_BL_HOLD_PERCENT)
                pct = WXR_BL_HOLD_PERCENT
        else:
            pwm = _wxr_percent_to_pwm(WXR_BL_HOLD_PERCENT)
            pct = WXR_BL_HOLD_PERCENT
        runtime.wxr_last_light_pct = pct
        self._wxr_send_panel_backlight(board_id, pwm=pwm)

    def _poll_wxr_backlight(self) -> None:
        """WXR Backlight — nur hier, nicht über _poll_leds/_poll_pwm."""
        if not self._lvars:
            return
        for board_id in self._wxr_board_ids():
            runtime = self._runtimes.get(board_id)
            if not runtime or runtime.disco_active:
                continue
            if not runtime.wxr_backlight_init_done:
                self._wxr_init_backlight(board_id)
            else:
                self._wxr_sync_backlight(board_id)

    def _wxr_sync_all_backlights(self, *, force: bool = False) -> None:
        for board_id in self._wxr_board_ids():
            self._wxr_sync_backlight(board_id, force=force)

    def _wxr_init_backlight(self, board_id: str) -> None:
        """WXR Backlight: Hold bis INT LT PED vom Sim kommt."""
        runtime = self._runtimes.get(board_id)
        if not runtime or board_id not in self._serial_ports:
            return
        runtime.wxr_backlight_init_done = True
        runtime.wxr_lighting_confirmed = False
        runtime.wxr_lighting_seen = False
        runtime.wxr_bl_hold_started_at = 0.0
        self._wxr_sync_backlight(board_id, force=True)

    def _acp_serial_write(
        self, board_id: str, payload: str, *, led_frame: bool = False
    ) -> None:
        """Sende Payload an ACP-Serial-Port (Low-Level).

        2026-07-12: guarded_write_nowait() statt blockierendem port.write()
        -- ALLE ACP-Ausgaben (SR-Maske, Backlight, Annunciator-LEDs, GSX-
        Status, IDENT-Antworten) laufen ausnahmslos ueber diese eine
        Funktion, die vom gemeinsamen Bridge-Haupt-Thread aus aufgerufen
        wird -- demselben Thread, der auch RMP-Encoder-Impulse und TCAS-
        Polling fuer ALLE Boards verarbeitet (siehe Kommentar in
        serial_devices.py: install_write_hard_timeout_guard()/_submit_nowait
        sowie _rmp_optimistic_encoder_display() weiter oben in dieser
        Datei). Der bisherige blockierende Write wartet ueber den Hardguard
        bis zu 0.5s auf das Ergebnis -- bei einem etwas langsameren/
        ausgelasteten USB-Link (mehrere Boards am selben Hub, siehe Log:
        "ACP-FO: Serial-Write kurz fehlgeschlagen (Write timeout)") haelt
        das nicht nur das ACP selbst auf, sondern JEDEN anderen Board-Zyklus
        (inkl. RMP-Rotary-Lesen) fuer dieselbe Dauer an -- ein sehr
        plausibler Mitverursacher des weiterhin gemeldeten "RMP blockiert"-
        Symptoms UND des gefuehlten "ACP-Aktion stoert TCAS" (beide haengen
        am selben Haupt-Loop). Fire-and-Forget ist hier unkritisch: ACP-
        Ausgaben (LED/Backlight/SR-Maske) werden ohnehin bei jeder
        Zustandsaenderung neu gesendet, ein einzelner verzoegerter Write
        wird vom naechsten Zyklus ueberschrieben. Echte Fehler (Port zu,
        Access denied) werden weiterhin binnen der kurzen Quick-Check-
        Wartezeit erkannt und ueber _note_serial_write_failure() gemeldet.
        """
        port = self._serial_ports.get(board_id)
        if not port or not payload:
            return
        if self._serial_writes_paused(board_id, acp_led_write=True):
            self._acp_log_annu_diag(
                board_id,
                "Serial-Write pausiert — LED-Befehl blockiert",
                level="warn",
            )
            return
        runtime = self._runtimes.get(board_id)
        self._diag_serial_tx(board_id, payload)
        try:
            data = payload.encode("utf-8")
            is_led = led_frame or (
                b"LED1:" in data and b"LED2:" in data and b"BL:" in data
            )
            if is_led:
                # Wie ECAM/Sidecar: direkt write+flush, kein Hub-Pacing davor.
                written = guarded_write_flush(port, data)
                if runtime and _is_acp_module(runtime.module_name):
                    self._acp_led_write_quiet_until[board_id] = (
                        time.monotonic() + ACP_LED_TX_QUIET_SEC
                    )
                    if written <= 0 or written < len(data):
                        self._acp_log_annu_diag(
                            board_id,
                            f"LED-Write unvollständig ({written}/{len(data)} Bytes)",
                            level="warn",
                            force=True,
                        )
                    else:
                        now = time.monotonic()
                        if (
                            now - self._acp_led_tx_logged_at.get(board_id, 0.0)
                            >= 0.35
                        ):
                            self._acp_led_tx_logged_at[board_id] = now
                            self.log_message.emit(
                                f"[ACP-LED-OK] {runtime.module_name}: "
                                f"{written} Bytes → COM",
                                "info",
                            )
            else:
                self._pedestal_serial_pace()
                guarded_write_nowait(port, data)
        except Exception as exc:
            # Gleiches Problem wie bei _rmp_serial_write (siehe dort): lautloses
            # "except (serial.SerialException, OSError): pass" hat auch unseren
            # eigenen Hard-Timeout-Watchdog verschluckt, ohne Recovery. Das ACP
            # blieb dann in einer Endlosschleife aus IDENT-Anfragen haengen (Log:
            # "IDENT:ACP 1 CPT... wiederholt x1400"), ohne dass GSX/Tasten-Befehle
            # je wirklich ankamen. Erst-Fix hat bei JEDEM Fehler sofort getrennt --
            # das war bei kurzen USB-Bus-Jitter-Blips (mehrere Panels am selben
            # Hub) zu aggressiv und hat die Verbindung staendig neu aufgerissen.
            # _note_serial_write_failure() erlaubt jetzt ein paar kurze Blips.
            self._note_serial_write_failure(board_id, runtime, exc)
            return
        self._note_serial_write_success(runtime)

    # Alias für Kompatibilität
    def _send_serial(self, board_id: str, payload: str) -> None:
        """Alias für _acp_serial_write - Abwärtskompatibilität."""
        return self._acp_serial_write(board_id, payload)

    def _send_payload(self, board_id: str, payload: str) -> None:
        """Weiterer Alias für Serial-Write - Abwärtskompatibilität."""
        return self._acp_serial_write(board_id, payload)

    def _send_command_to_serial(self, board_id: str, payload: str) -> None:
        """Kompatibilitaets-Wrapper fuer ACP/Feltypaede-Textbefehle."""
        #region debug-point acp-serial-write
        runtime = self._runtimes.get(board_id)
        if runtime and _is_acp_module(runtime.module_name):
            now = time.monotonic()
            last_dbg = self._acp_debug_write_logged_at.get(board_id, 0.0)
            if now - last_dbg >= 0.5:
                self._acp_debug_write_logged_at[board_id] = now
                debug_event(
                    "acp.serial.write",
                    board_id=str(board_id),
                    payload_preview=str(payload[:200]),
                    hardware_ready=bool(runtime.hardware_ready),
                    has_port=bool(board_id in self._serial_ports),
                )
        #endregion
        self._acp_serial_write(board_id, payload)

    def _acp_build_sr_mask(self, runtime: BoardRuntime) -> int:
        mask = 0
        for bit, value in runtime.led_bit_state.items():
            if value:
                mask |= 1 << bit
        runtime.sr_mask = mask
        return mask

    def _acp_set_backlight_enable_bits(
        self, runtime: BoardRuntime, *, enabled: bool
    ) -> bool:
        want = 1 if enabled else 0
        changed = False
        for bit in range(ACP_BACKLIGHT_SR_BITS):
            if runtime.led_bit_state.get(bit) != want:
                runtime.led_bit_state[bit] = want
                changed = True
        return changed

    def _acp_led1_backlight_mask(self, runtime: BoardRuntime) -> int:
        mask = 0
        for bit in range(ACP_BACKLIGHT_SR_BITS):
            if runtime.led_bit_state.get(bit):
                mask |= 1 << bit
        return mask & 0xFF

    def _acp_note_hw_revision(self, runtime: BoardRuntime, line: str) -> None:
        if not _is_acp_module(runtime.module_name):
            return
        match = re.search(r"HWREV:(\d+)", line, re.IGNORECASE)
        if not match:
            return
        try:
            rev = int(match.group(1))
        except ValueError:
            return
        if rev != runtime.acp_hw_revision:
            runtime.acp_hw_revision = rev
            self.log_message.emit(
                f"{runtime.module_name}: Hardware-Revision HWREV={rev} erkannt.",
                "info",
            )

    def _acp_format_sr_payload(
        self,
        runtime: BoardRuntime,
        *,
        bl: int | None = None,
        an: int | None = None,
    ) -> str:
        """ACP v2.1 Firmware: LED1=Backlight-SR, LED2=Annunciator-SR (main.cpp)."""
        from app.services.feltypaede_ecam_protocol import byte_to_bin8

        mask = self._acp_build_sr_mask(runtime)
        bl_val = max(0, min(255, int(bl if bl is not None else runtime.feltypaede_bl_pwm)))
        if an is not None:
            an_val = max(0, min(255, int(an)))
        else:
            an_val = max(
                0,
                min(
                    255,
                    int(
                        runtime.feltypaede_an_pwm
                        if runtime.feltypaede_an_pwm
                        else bl_val
                    ),
                ),
            )
        led1 = mask & 0xFF
        led2 = (mask >> 8) & 0xFF
        # Sidecar/Firmware: je Token eine Zeile + flush — zuverlässiger als
        # ein langer String ohne Newline am gemeinsamen USB-Hub.
        parts = [
            f"LED1:{byte_to_bin8(led1)};\n",
            f"LED2:{byte_to_bin8(led2)};\n",
            f"LED3:{byte_to_bin8((mask >> 16) & 0xFF)};\n",
            f"LED4:{byte_to_bin8((mask >> 24) & 0xFF)};\n",
            f"BL:{bl_val};\n",
            f"AN:{an_val};\n",
        ]
        return "".join(parts)

    def _acp_send_bl_an(
        self, board_id: str, bl_pwm: int, an_pwm: int | None = None
    ) -> None:
        """ACP BL/AN + LED1/LED2 — Backlight- und Annunciator-SR zusammen senden."""
        runtime = self._runtimes.get(board_id)
        if not runtime:
            return
        if not self._acp_sidecar_reachable(board_id, runtime):
            return
        bl = max(0, min(255, int(bl_pwm)))
        if an_pwm is None:
            an = self._acp_resolve_an_pwm(runtime, bl)
        else:
            an = max(0, min(255, int(an_pwm)))
        runtime.feltypaede_bl_pwm = bl
        runtime.feltypaede_an_pwm = an
        runtime.acp_bl_pwm_sent = bl
        runtime.acp_an_pwm_sent = an
        mask = self._acp_build_sr_mask(runtime)
        # Panel Hub: Sidecar hält COM (local_skip) — BL/AN NUR über Hook.
        if (
            runtime.module_name in self._local_skip_modules
            or self._acp_sidecar_owns_serial(board_id, runtime)
        ):
            hook = getattr(self, "_acp_sidecar_led_hook", None)
            if hook is not None:
                try:
                    hook(runtime.module_name, mask, bl, an, False)
                except Exception as exc:
                    _log.debug("ACP sidecar BL hook %s: %s", runtime.module_name, exc)
            now = time.monotonic()
            if now - self._acp_led_tx_logged_at.get(board_id, 0.0) >= 2.5:
                self._acp_led_tx_logged_at[board_id] = now
                self.log_message.emit(
                    f"[ACP-BL] {runtime.module_name}: Sidecar BL={bl} AN={an} "
                    f"(INT LT PED)",
                    "ok",
                )
            return
        if board_id in self._serial_ports:
            payload = self._acp_format_sr_payload(runtime, bl=bl, an=an)
            self._acp_serial_write(board_id, payload, led_frame=True)
        else:
            hook = getattr(self, "_acp_sidecar_led_hook", None)
            if hook is not None:
                try:
                    hook(runtime.module_name, mask, bl, an, False)
                except Exception:
                    pass
        now = time.monotonic()
        if now - self._acp_led_tx_logged_at.get(board_id, 0.0) >= 1.2:
            self._acp_led_tx_logged_at[board_id] = now
            self.log_message.emit(
                f"[ACP-LED-TX] {runtime.module_name}: "
                f"LED1=0x{mask & 0xFF:02X} LED2=0x{(mask >> 8) & 0xFF:02X} "
                f"BL={bl} AN={an}",
                "ok",
            )

    def _acp_hold_backlight_on(self, board_id: str) -> None:
        runtime = self._runtimes.get(board_id)
        if not runtime or board_id not in self._serial_ports:
            return
        if runtime.acp_connect_hold_logged:
            return
        if not self._pedestal_rmp_stable_for_acp():
            runtime.acp_bl_hold_deferred_at = time.monotonic() + 2.0
        else:
            runtime.acp_bl_hold_deferred_at = 0.0
        if not self._pedestal_ac_powered():
            self._acp_log_annu_diag(
                board_id,
                "Backlight-Hold übersprungen — AC aus oder LVars fehlen",
                level="warn",
                force=True,
            )
            self._pedestal_ac_backlight_off(board_id)
            return
        if self._lvars:
            pct = _pedestal_int_lt_ped_percent(
                self._lvars, self._simvars, ped_only=True
            )
            pwm = self._acp_effective_bl_pwm(
                runtime,
                max(ECAM_MIN_BL_PWM, _acp_pwm_from_percent(pct)),
            )
        else:
            pwm = self._acp_effective_bl_pwm(
                runtime, max(ECAM_MIN_BL_PWM, min(255, int(ACP_BL_HOLD_PWM)))
            )
        an_pwm = self._acp_resolve_an_pwm(runtime, pwm)
        if self._acp_annu_active(runtime):
            an_pwm = max(an_pwm, ACP_ANNU_LIT_PWM)
        self._acp_set_backlight_enable_bits(runtime, enabled=True)
        runtime.acp_last_sr_mask_sent = self._acp_build_sr_mask(runtime)
        prefix = _acp_runtime_prefix(runtime.module_name)
        for dev in (f"{prefix}-BLT-BRT", f"{prefix}-ANNU"):
            runtime.last_output_values[dev] = pwm
        self._acp_send_bl_an(board_id, pwm, an_pwm)
        runtime.acp_connect_hold_logged = True
        self._acp_log_annu_diag(
            board_id,
            "Connect-Hold BL/AN gesendet",
            force=True,
        )
        self._acp_schedule_connect_led_probe(board_id)
        self._acp_connect_led_probe(board_id)

    def _acp_mux_raw_actionable(self, raw: int, delta: int) -> bool:
        """Schwimmende MUX-Werte (~155–390) nur bei klarer Poti-Bewegung."""
        if delta >= ACP_MUX_REAL_POT_DELTA:
            return True
        if delta < ACP_MUX_FORWARD_MIN_DELTA:
            return False
        if ACP_MUX_NOISE_RAW_LO <= int(raw) <= ACP_MUX_NOISE_RAW_HI:
            return False
        return True

    def _acp_schedule_connect_led_probe(self, board_id: str) -> None:
        """Kurzer All-Annun-ON-Test nach Connect — sichtbar ob SR/PWM lebt."""
        from PySide6.QtCore import QTimer

        QTimer.singleShot(400, lambda bid=board_id: self._acp_connect_led_probe(bid))

    def _acp_connect_led_probe(self, board_id: str) -> None:
        runtime = self._runtimes.get(board_id)
        if (
            not runtime
            or board_id not in self._serial_ports
            or runtime.disco_active
            or self._serial_writes_paused(board_id, acp_led_write=True)
        ):
            return
        saved = dict(runtime.led_bit_state)
        self._acp_set_backlight_enable_bits(runtime, enabled=True)
        for bit, _ in runtime.led_mappings:
            if bit >= ACP_BACKLIGHT_SR_BITS:
                runtime.led_bit_state[bit] = 1
        self._acp_send_bl_an(board_id, 200, 255)
        self.log_message.emit(
            f"[ACP-LED-PROBE] {runtime.module_name}: Alle Annunciatoren kurz AN "
            "(Hardware-Test nach Connect)",
            "info",
        )

        def _restore() -> None:
            rt = self._runtimes.get(board_id)
            if not rt or board_id not in self._serial_ports:
                return
            rt.led_bit_state.clear()
            rt.led_bit_state.update(saved)
            self._acp_sync_annu_leds(board_id, rt, force=True)

        from PySide6.QtCore import QTimer

        QTimer.singleShot(500, _restore)

    def _acp_init_backlight(self, board_id: str) -> None:
        runtime = self._runtimes.get(board_id)
        if not runtime or not self._acp_sidecar_reachable(board_id, runtime):
            return
        runtime.acp_backlight_init_done = True
        self._acp_sync_backlight(board_id, force=True)

    def _acp_turn_backlight_off(self, board_id: str, runtime: BoardRuntime) -> None:
        if runtime.acp_bl_pwm_sent == 0 and not any(
            runtime.led_bit_state.get(bit, 0) for bit in range(ACP_BACKLIGHT_SR_BITS)
        ):
            return
        runtime.acp_lighting_confirmed = False
        runtime.acp_bl_hold_started_at = 0.0
        runtime.acp_bl_pwm_sent = 0
        runtime.acp_an_pwm_sent = 0
        runtime.acp_last_light_pct = 0.0
        runtime.feltypaede_bl_pwm = 0
        runtime.feltypaede_an_pwm = 0
        self._acp_set_backlight_enable_bits(runtime, enabled=False)
        self._acp_send_bl_an(board_id, 0, 0)

    def _acp_sync_backlight(self, board_id: str, *, force: bool = False) -> None:
        """ACP Backlight — nur L:A_PED_LIGHTING_PEDESTAL (kein OVD/INTEG-Fallback)."""
        runtime = self._runtimes.get(board_id)
        if (
            not runtime
            or not _is_acp_module(runtime.module_name)
            or not self._acp_sidecar_reachable(board_id, runtime)
            or runtime.disco_active
        ):
            return
        if not self._lvars:
            return
        # Sidecar-ACP: kein RMP-Output-Gate — sonst bleibt BL ewig dunkel.
        if (
            runtime.module_name not in self._local_skip_modules
            and not _rmp_outputs_active(runtime, time.monotonic())
        ):
            return

        now = time.monotonic()
        if (
            not force
            and now - getattr(runtime, "acp_bl_last_sync_at", 0.0) < ACP_BL_SYNC_MIN_SEC
        ):
            return
        runtime.acp_bl_last_sync_at = now

        if not _tcas_ac_bus_powered(self._lvars):
            if runtime.acp_bl_pwm_sent != 0 or any(
                runtime.led_bit_state.get(bit, 0) for bit in range(ACP_BACKLIGHT_SR_BITS)
            ):
                self._acp_turn_backlight_off(board_id, runtime)
                self.log_message.emit(
                    "[ACP-BL] AC-Strom aus → Backlight aus.",
                    "info",
                )
            return

        pct = _pedestal_int_lt_ped_percent(
            self._lvars, self._simvars, ped_only=True
        )

        if pct <= TCAS_BACKLIGHT_CONFIRM_MIN_PCT:
            if not runtime.acp_lighting_seen and runtime.acp_bl_pwm_sent > 0:
                self._acp_sync_annu_leds(board_id, runtime, force=force)
                return
            held = int(getattr(runtime, "acp_annu_held_bit", -1) or -1)
            annu_active = (
                held >= ACP_BACKLIGHT_SR_BITS or self._acp_any_annu_lit(runtime)
            )
            had_bl = runtime.acp_bl_pwm_sent != 0 or any(
                runtime.led_bit_state.get(bit, 0) for bit in range(ACP_BACKLIGHT_SR_BITS)
            )
            if not annu_active:
                self._acp_set_backlight_enable_bits(runtime, enabled=False)
            else:
                self._acp_set_backlight_enable_bits(runtime, enabled=True)
            hold_bl = 0 if not annu_active else self._acp_effective_bl_pwm(
                runtime, max(ECAM_MIN_BL_PWM, min(255, ACP_BL_HOLD_PWM))
            )
            runtime.feltypaede_bl_pwm = hold_bl
            runtime.acp_bl_pwm_sent = hold_bl
            runtime.acp_last_light_pct = pct
            # Panel-BL dimmen — Annunciatoren (SEND/VOICE) separat synchen.
            self._acp_sync_annu_leds(board_id, runtime, force=True)
            if had_bl and not runtime.acp_ped_low_logged:
                runtime.acp_ped_low_logged = True
                self._acp_log_annu_diag(
                    board_id,
                    "INT LT PED niedrig — Panel-BL aus, Annunciatoren getrennt",
                    level="info",
                    force=True,
                )
            return

        if runtime.acp_ped_low_logged:
            runtime.acp_ped_low_logged = False

        runtime.acp_lighting_confirmed = True
        runtime.acp_lighting_seen = True
        runtime.acp_bl_hold_started_at = 0.0
        self._acp_set_backlight_enable_bits(runtime, enabled=True)
        pwm = _acp_pwm_from_percent(pct)
        pct_changed = (
            runtime.acp_last_light_pct < 0
            or abs(pct - runtime.acp_last_light_pct) >= 0.15
        )
        pwm_changed = runtime.acp_bl_pwm_sent < 0 or abs(runtime.acp_bl_pwm_sent - pwm) >= 1
        if not force and not pwm_changed and not pct_changed:
            return

        runtime.acp_last_light_pct = pct
        prefix = _acp_runtime_prefix(runtime.module_name)
        runtime.last_output_values[f"{prefix}-BLT-BRT"] = pwm
        runtime.last_output_values[f"{prefix}-ANNU"] = pwm
        if self._acp_annu_active(runtime):
            pwm = self._acp_effective_bl_pwm(runtime, pwm)
        runtime.feltypaede_bl_pwm = pwm
        an_pwm = self._acp_resolve_an_pwm(runtime, pwm)
        if self._acp_annu_active(runtime):
            an_pwm = max(an_pwm, ACP_ANNU_LIT_PWM)
        self._acp_send_bl_an(board_id, pwm, an_pwm)
        self._acp_sync_annu_leds(board_id, runtime, force=force)

        last_log = self._acp_bl_log_pct.get(board_id, -999.0)
        if abs(pct - last_log) >= 0.5:
            self._acp_bl_log_pct[board_id] = pct
            from app.services.sim_backend.wasm_push import lvar_cache_get

            ped_raw = lvar_cache_get("L:A_PED_LIGHTING_PEDESTAL", max_age=3.0)
            ped_txt = f"{float(ped_raw):.2f}" if ped_raw is not None else "—"
            _log.debug(
                "[ACP-BL] INT LT PED=%s → %.1f%% → PWM %s (%s)",
                ped_txt,
                pct,
                pwm,
                "an" if pwm > 0 else "aus",
            )

    def _rmp_serial_write(self, board_id: str, payload: str) -> None:
        port = self._serial_ports.get(board_id)
        runtime = self._runtimes.get(board_id)
        if not port or not payload:
            return
        if self._serial_writes_paused(board_id):
            return
        if runtime and _is_rmp_module(runtime.module_name) and runtime.rmp_maq_mode:
            lines: list[str] = []
            for line in payload.splitlines(keepends=True):
                stripped = line.lstrip()
                if stripped.startswith("{") or '"device"' in stripped or '"disp"' in stripped:
                    continue
                lines.append(line)
            payload = "".join(lines)
            if not payload.strip():
                return
        self._diag_serial_tx(board_id, payload)
        try:
            # 2026-07-12: guarded_write_nowait() statt blockierendem
            # port.write() -- _rmp_serial_write() ist die GEMEINSAME
            # Schreibfunktion fuer ALLE RMP-Ausgaben (SR-Maske, Backlight,
            # IDENT-Anfragen, State) und lief bisher weiterhin blockierend,
            # obwohl NUR der reine Anzeige-Text-Pfad
            # (_rmp_optimistic_encoder_display) bereits umgestellt war --
            # jeder Aufruf hier konnte also weiterhin bis zu 0.5s den
            # gemeinsamen Bridge-Haupt-Thread anhalten (siehe
            # _acp_serial_write() weiter oben fuer die volle Begruendung).
            # Passt exakt zum weiterhin gemeldeten "RMP dreht kurz, dann
            # blockiert" trotz des vorherigen Fixes.
            self._pedestal_serial_pace()
            guarded_write_nowait(port, payload.encode("utf-8"))
        except Exception as exc:
            # War bisher "except (serial.SerialException, OSError): pass" -- das
            # hat JEDEN Schreibfehler lautlos verschluckt, inkl. unserem eigenen
            # Hard-Timeout-Watchdog-Guard (_HardOpenTimeout ist ein OSError), der
            # bei haengenden USB-Treibern auslöst. Ohne Meldung UND ohne Disconnect
            # blieb der Port "halb offen": _rmp_request_ident() hat alle 0.45s
            # erneut versucht zu schreiben, ist aber immer wieder lautlos
            # gescheitert — eine Endlosschleife ohne jede Recovery, die das Panel
            # (z.B. RMP rechts nach einem USB-Hänger) fuer den Rest der Sitzung
            # tot liegen liess ("Warte auf IDENT" ohne Ende).
            # Erst-Fix hat bei JEDEM Fehler sofort getrennt -- das war bei kurzen
            # USB-Bus-Jitter-Blips (mehrere Panels am selben Hub) zu aggressiv und
            # hat die Verbindung staendig neu aufgerissen, statt sie stabil zu
            # halten. _note_serial_write_failure() erlaubt jetzt ein paar kurze
            # Blips, bevor wirklich getrennt wird.
            self._note_serial_write_failure(board_id, runtime, exc)
            return
        self._note_serial_write_success(runtime)

    def _rmp_request_ident(self, board_id: str, *, force: bool = False) -> None:
        runtime = self._runtimes.get(board_id)
        if not runtime or not _is_rmp_module(runtime.module_name):
            return
        now = time.monotonic()
        if not force and now - runtime.rmp_ident_retry_at < 0.45:
            return
        runtime.rmp_ident_retry_at = now
        # Nur REQ — kein VER. VER/IDENT zeigt auf dem RMP-Display 5 s die
        # Firmware-Version (FRM/PCB) und wirkt wie ein Neustart. Das initiale
        # VER beim COM-Open reicht fuer die erste IDENT-Erkennung; Wiederholungen
        # duerfen den Encoder/Tasten-Betrieb nicht staendig unterbrechen.
        self._rmp_serial_write(board_id, "REQ;\n")

    def _rmp_resolve_led_bit(
        self, runtime: BoardRuntime, bit: int, mapping: OutputMapping
    ) -> int | None:
        ann_key = _rmp_mapping_annunciator_key(mapping.name or "")
        if ann_key == "ADF":
            return 1 if self._rmp_annunciator_hw_state(runtime, "ADF") else 0
        if ann_key in ("ILS", "MLS"):
            return None
        src = (mapping.source or "").strip()
        if src:
            output_value = _resolve_output_value(
                mapping, self._lvars, self._simvars, fast=True
            )
            return _rmp_sr_led_value(mapping, output_value)
        if bit in RMP_BLT_SR_BITS:
            return None
        if mapping.transform:
            return 0
        output_value = _resolve_output_value(
            mapping, self._lvars, self._simvars, fast=True
        )
        return _rmp_sr_led_value(mapping, output_value)

    def _note_rmp_hw_activity(self, board_id: str, *, extend_sec: float = 1.2) -> None:
        runtime = self._runtimes.get(board_id)
        if not runtime or not _is_rmp_module(runtime.module_name):
            return
        now = time.monotonic()
        runtime.rmp_hw_activity_until = max(
            float(runtime.rmp_hw_activity_until or 0.0),
            now + extend_sec,
        )

    def _any_rmp_serial_active(self, now: float) -> bool:
        """Captain/FO aktiv — nur für RMP-zu-RMP Live-Sync (nicht TCAS)."""
        if self._rmp_any_encoder_busy(now):
            return True
        for _bid, rt in self._runtimes.items():
            if not _is_rmp_module(rt.module_name):
                continue
            if now < float(rt.rmp_display_burst_until or 0.0):
                return True
            if now < float(rt.rmp_hw_activity_until or 0.0):
                return True
            if rt.rmp_pending_channel_bit is not None:
                return True
            if now < float(rt.rmp_channel_led_hold_until or 0.0):
                return True
            if rt.rmp_encoder_pending:
                return True
        return False

    def _rmp_other_board_serial_active(self, board_id: str, now: float) -> bool:
        for bid, rt in self._runtimes.items():
            if bid == board_id or not _is_rmp_module(rt.module_name):
                continue
            if now < float(rt.rmp_encoder_edit_until or 0.0):
                return True
            if now < float(rt.rmp_display_burst_until or 0.0):
                return True
            if now < float(rt.rmp_hw_activity_until or 0.0):
                return True
            if rt.rmp_pending_channel_bit is not None:
                return True
            if now < float(rt.rmp_channel_led_hold_until or 0.0):
                return True
            if rt.rmp_encoder_pending:
                return True
        return False

    def _rmp_board_needs_live_sync(
        self, board_id: str, runtime: BoardRuntime, now: float
    ) -> bool:
        """Nur dieses RMP refreshen — kein Poll-Spam auf FO wenn Captain dreht."""
        if self._rmp_other_board_serial_active(board_id, now):
            return False
        if now < float(runtime.rmp_hw_activity_until or 0.0):
            return True
        if now < float(runtime.rmp_display_burst_until or 0.0):
            return True
        if now < float(runtime.rmp_encoder_edit_until or 0.0):
            return True
        if runtime.rmp_pending_channel_bit is not None:
            return True
        if now < float(runtime.rmp_channel_led_hold_until or 0.0):
            return True
        if runtime.rmp_encoder_pending:
            return True
        return False

    def _rmp_ensure_blt_for_annunciators(
        self, board_id: str, runtime: BoardRuntime
    ) -> None:
        """Kanal-LEDs brauchen BLT-SR + PWM — nur bei echtem LED-Update auf diesem Board."""
        if not _rmp_panel_powered(runtime):
            return
        if runtime.rmp_blt_sr_enabled and int(runtime.rmp_bl_pwm_sent or 0) > 0:
            return
        if not self._pedestal_ac_powered():
            return
        self._rmp_hold_backlight_on(board_id)

    def _send_rmp_sr(self, board_id: str) -> None:
        runtime = self._runtimes.get(board_id)
        if not runtime:
            return
        pwm = int(runtime.rmp_bl_pwm_sent or 0)
        if runtime.rmp_blt_sr_enabled and pwm > 0:
            # FO/CPT: SR-only ohne PWM löscht Panel-BL auf mancher Firmware.
            self._rmp_send_panel_backlight(board_id, include_sr=True)
            return
        mask = self._build_sr_mask(runtime)
        self._rmp_serial_write(board_id, build_rmp_sr_json(mask))

    def _send_rmp_pwm(
        self, board_id: str, pwm: int, *, light_pct: float | None = None
    ) -> None:
        runtime = self._runtimes.get(board_id)
        if not runtime:
            return
        pwm = max(0, min(255, int(pwm)))
        if light_pct is not None:
            runtime.rmp_last_light_pct = float(light_pct)
        for target in ("Backlight_BRT", "Backlight_Brt"):
            runtime.last_output_values[target] = pwm
        self._rmp_serial_write(board_id, build_rmp_panel_bl_command(bl_pwm=pwm))

    def _send_rmp_ils_mls(self, board_id: str, ils_on: bool, mls_on: bool) -> None:
        runtime = self._runtimes.get(board_id)
        if not runtime:
            return
        ils_i = 1 if ils_on else 0
        mls_i = 1 if mls_on else 0
        if (
            runtime.last_output_values.get("ILS_SEL") == ils_i
            and runtime.last_output_values.get("MLS_SEL") == mls_i
        ):
            return
        runtime.last_output_values["ILS_SEL"] = ils_i
        runtime.last_output_values["MLS_SEL"] = mls_i
        self._rmp_serial_write(
            board_id, build_rmp_led3_command(ils=ils_on, mls=mls_on)
        )

    def _rmp_poll_indicator_outputs(self, board_id: str) -> None:
        runtime = self._runtimes.get(board_id)
        if not runtime or not runtime.hardware_ready:
            return
        if not _rmp_outputs_active(runtime, time.monotonic()):
            return
        found = False
        for mapping in runtime.pwm_outputs:
            target = _normalize_output_pin(
                mapping.pin or mapping.device or mapping.name
            )
            if target not in ("ILS_SEL", "MLS_SEL"):
                continue
            found = True
            break
        if not found:
            return
        ils_on = self._rmp_annunciator_hw_state(runtime, "ILS")
        mls_on = self._rmp_annunciator_hw_state(runtime, "MLS")
        self._send_rmp_ils_mls(board_id, ils_on, mls_on)

    def _rmp_refresh_annunciator_leds(self, board_id: str, *, force: bool = False) -> None:
        runtime = self._runtimes.get(board_id)
        if not runtime or not self._lvars or not runtime.hardware_ready:
            return
        if not _rmp_outputs_active(runtime, time.monotonic()):
            return
        # Fallback-Poll — Live-Updates kommen per I_PED_RMP-Push
        now = time.monotonic()
        attr_key = f"_rmp_annu_last_at_{board_id}"
        if not force and now - getattr(self, attr_key, 0.0) < 0.12:
            return
        setattr(self, attr_key, now)
        changed = False
        channel_hold = now < runtime.rmp_channel_led_hold_until
        if runtime.rmp_pending_channel_bit is not None:
            self._rmp_reconcile_pending_channel_leds(board_id, runtime)
            channel_hold = True
        for bit, mapping in runtime.led_mappings:
            if channel_hold and _rmp_is_channel_led_mapping(mapping):
                continue
            if bit in RMP_BLT_SR_BITS:
                continue
            new_val = self._rmp_resolve_led_bit(runtime, bit, mapping)
            if new_val is None:
                continue
            if runtime.led_bit_state.get(bit) != new_val:
                runtime.led_bit_state[bit] = new_val
                changed = True
        if changed:
            self._rmp_ensure_blt_for_annunciators(board_id, runtime)
            self._send_rmp_sr(board_id)
        self._rmp_sync_hw_annunciators(board_id, runtime)
        self._rmp_send_host_online(board_id, online=True)

    def _rmp_blt_enabled_for_pct(self, runtime: BoardRuntime, pct: float) -> bool:
        """Hysterese — BLT-Kanaele nicht bei jedem LVar-Rauschen an/aus."""
        if pct >= RMP_BLT_ON_MIN_PCT:
            runtime.rmp_blt_sr_enabled = True
        elif pct <= RMP_BLT_OFF_MAX_PCT:
            runtime.rmp_blt_sr_enabled = False
        return bool(runtime.rmp_blt_sr_enabled)

    def _rmp_sync_hw_annunciators(self, board_id: str, runtime: BoardRuntime) -> None:
        """ADF/ILS/MLS — ausschließlich Fenix I_PED_* (Sim-Sync)."""
        runtime.rmp_momentary_until.clear()
        runtime.rmp_momentary_led.clear()
        runtime.led_bit_state[RMP_ADF_SR_BIT] = (
            1 if self._rmp_annunciator_hw_state(runtime, "ADF") else 0
        )
        self._send_rmp_ils_mls(
            board_id,
            self._rmp_annunciator_hw_state(runtime, "ILS"),
            self._rmp_annunciator_hw_state(runtime, "MLS"),
        )

    def _rmp_send_panel_backlight(
        self,
        board_id: str,
        *,
        pwm: int | None = None,
        blt_on: bool | None = None,
        include_sr: bool = True,
    ) -> None:
        """BL + LED1/LED2 atomar — getrennte Writes flackern am Panel."""
        runtime = self._runtimes.get(board_id)
        if not runtime or board_id not in self._serial_ports:
            return
        if pwm is not None:
            runtime.rmp_bl_pwm_sent = max(0, min(255, int(pwm)))
            for target in ("Backlight_BRT", "Backlight_Brt"):
                runtime.last_output_values[target] = runtime.rmp_bl_pwm_sent
        sent_pwm = runtime.rmp_bl_pwm_sent
        if sent_pwm is None or sent_pwm < 0:
            sent_pwm = 0
        if blt_on is not None:
            runtime.rmp_blt_sr_enabled = bool(blt_on)
            want = 1 if blt_on else 0
            for bit in RMP_BLT_SR_BITS:
                runtime.led_bit_state[bit] = want
            if not blt_on:
                runtime.rmp_momentary_led.clear()
                for bit in list(runtime.led_bit_state):
                    if bit not in RMP_BLT_SR_BITS:
                        runtime.led_bit_state[bit] = 0
        self._rmp_sync_hw_annunciators(board_id, runtime)
        # Panel-BL (BL:) + Segment-Helligkeit (DISP_BL:) — beides an INT LT PED.
        parts = [build_rmp_bl_command(bl_pwm=int(sent_pwm))]
        if include_sr:
            parts.append(build_rmp_sr_json(self._build_sr_mask(runtime)))
        self._rmp_serial_write(board_id, "".join(parts))

    def _rmp_sync_blt_sr(self, board_id: str, *, on: bool) -> None:
        """SR Bits 8–13 (Panel-Backlight-Kanaele) — PWM allein reicht nicht."""
        runtime = self._runtimes.get(board_id)
        if not runtime:
            return
        if runtime.rmp_blt_sr_enabled == bool(on) and all(
            runtime.led_bit_state.get(bit) == (1 if on else 0)
            for bit in RMP_BLT_SR_BITS
        ):
            return
        self._rmp_send_panel_backlight(board_id, blt_on=on)

    def _rmp_hold_backlight_on(self, board_id: str) -> None:
        runtime = self._runtimes.get(board_id)
        if not runtime or board_id not in self._serial_ports:
            return
        if not self._pedestal_ac_powered():
            self._pedestal_ac_backlight_off(board_id)
            return
        pwm = _rmp_panel_pwm_from_percent(RMP_BL_HOLD_PERCENT)
        runtime.rmp_last_light_pct = RMP_BL_HOLD_PERCENT
        self._rmp_send_panel_backlight(board_id, pwm=pwm, blt_on=True)

    def _rmp_init_backlight(self, board_id: str) -> None:
        runtime = self._runtimes.get(board_id)
        if not runtime or board_id not in self._serial_ports:
            return
        runtime.rmp_backlight_init_done = True
        runtime.rmp_bl_hold_started_at = 0.0
        runtime.rmp_momentary_led.clear()
        runtime.rmp_momentary_until.clear()
        for bit in list(runtime.led_bit_state):
            if bit not in RMP_BLT_SR_BITS:
                runtime.led_bit_state[bit] = 0
        runtime.led_bit_state[RMP_ADF_SR_BIT] = 0
        self._send_rmp_ils_mls(board_id, False, False)
        self._rmp_serial_write(board_id, "LED3:00;\n")
        self._send_rmp_sr(board_id)
        self._rmp_ensure_max7219_brightness(board_id, force=True)
        self._rmp_hold_backlight_on(board_id)
        self._rmp_sync_backlight(board_id, force=True)
        if self._lvars:
            self._rmp_refresh_annunciator_leds(board_id, force=True)

    def _rmp_sync_backlight(
        self,
        board_id: str,
        *,
        force: bool = False,
    ) -> None:
        from app.services.sim_backend.wasm_push import lvar_cache_get

        runtime = self._runtimes.get(board_id)
        if not runtime or board_id not in self._serial_ports:
            return
        if runtime.disco_active:
            return
        if not self._lvars:
            return

        if not _rmp_panel_powered(runtime):
            if runtime.rmp_bl_pwm_sent != 0 or runtime.rmp_blt_sr_enabled:
                runtime.rmp_bl_pwm_sent = 0
                runtime.rmp_blt_sr_enabled = False
                runtime.rmp_last_light_pct = 0.0
                for bit in RMP_BLT_SR_BITS:
                    runtime.led_bit_state[bit] = 0
                runtime.rmp_momentary_led.clear()
                self._rmp_send_panel_backlight(board_id, pwm=0, blt_on=False)
                self._send_rmp_ils_mls(board_id, False, False)
                self._rmp_ensure_max7219_brightness(board_id, visible=False)
            return

        now = time.monotonic()
        if (
            not force
            and now - getattr(runtime, "rmp_bl_last_sync_at", 0.0) < RMP_BL_SYNC_MIN_SEC
        ):
            return

        if not _tcas_ac_bus_powered(self._lvars):
            if runtime.rmp_bl_pwm_sent != 0 or runtime.rmp_blt_sr_enabled:
                runtime.rmp_bl_pwm_sent = 0
                runtime.rmp_blt_sr_enabled = False
                runtime.rmp_last_light_pct = 0.0
                if not runtime.rmp_lighting_seen:
                    runtime.rmp_lighting_confirmed = False
                for bit in RMP_BLT_SR_BITS:
                    runtime.led_bit_state[bit] = 0
                runtime.rmp_momentary_led.clear()
                runtime.rmp_bl_last_sync_at = now
                self._rmp_send_panel_backlight(board_id, pwm=0, blt_on=False)
                self._send_rmp_ils_mls(board_id, False, False)
                self._rmp_ensure_max7219_brightness(board_id, visible=False)
                self.log_message.emit("[RMP-BL] AC-Strom aus → Backlight aus.", "info")
            return

        pct = _pedestal_int_lt_ped_percent(
            self._lvars, self._simvars, ped_only=True
        )
        if pct > TCAS_BACKLIGHT_CONFIRM_MIN_PCT:
            runtime.rmp_lighting_confirmed = True
            runtime.rmp_lighting_seen = True

        if not runtime.rmp_lighting_seen and not runtime.rmp_lighting_confirmed:
            if runtime.rmp_bl_hold_started_at <= 0:
                runtime.rmp_bl_hold_started_at = now
            if now - runtime.rmp_bl_hold_started_at < TCAS_BACKLIGHT_HOLD_MAX_SEC:
                runtime.rmp_bl_last_sync_at = now
                pwm = _rmp_panel_pwm_from_percent(RMP_BL_HOLD_PERCENT)
                self._rmp_send_panel_backlight(
                    board_id, pwm=pwm, blt_on=True
                )
                runtime.rmp_last_light_pct = RMP_BL_HOLD_PERCENT
                return

        runtime.rmp_lighting_confirmed = True
        runtime.rmp_bl_hold_started_at = 0.0
        prev_blt = runtime.rmp_blt_sr_enabled
        blt_on = self._rmp_blt_enabled_for_pct(runtime, pct)
        pwm = 0 if not blt_on else _rmp_panel_pwm_from_percent(pct)
        prev_pwm = runtime.rmp_bl_pwm_sent
        pct_changed = (
            runtime.rmp_last_light_pct < 0
            or abs(pct - runtime.rmp_last_light_pct) >= RMP_BL_PCT_DELTA
        )
        pwm_changed = prev_pwm < 0 or abs(int(prev_pwm) - int(pwm)) >= RMP_BL_PWM_DELTA
        blt_changed = prev_blt != blt_on or any(
            runtime.led_bit_state.get(bit, -1) != (1 if blt_on else 0)
            for bit in RMP_BLT_SR_BITS
        )
        if not force and not pct_changed and not pwm_changed and not blt_changed:
            return

        runtime.rmp_bl_last_sync_at = now
        runtime.rmp_last_light_pct = pct
        self._rmp_send_panel_backlight(board_id, pwm=pwm, blt_on=blt_on)

        now_log = time.monotonic()
        last_log_at = self._rmp_last_log_at.get(board_id, 0.0)
        if (force or pwm != prev_pwm) and now_log - last_log_at >= 1.5:
            self._rmp_last_log_pct[board_id] = pct
            self._rmp_last_log_at[board_id] = now_log
            ped_raw = lvar_cache_get("L:A_PED_LIGHTING_PEDESTAL", max_age=3.0)
            ped_txt = f"{float(ped_raw):.2f}" if ped_raw is not None else "—"
            self.log_message.emit(
                f"[RMP-BL] {runtime.module_name}: INT LT PED={ped_txt} → "
                f"{pct:.1f}% → PWM {pwm} ({'an' if pwm > 0 else 'aus'})",
                "ok",
            )

    def _ecam_wasm_leds_ready(self) -> bool:
        return bool(getattr(self._sim_backend, "wasm_lvars_ready", False))

    def _ecam_any_korry_lit(self, runtime: BoardRuntime) -> bool:
        return any(
            runtime.led_bit_state.get(bit, 0)
            for bit, _ in runtime.led_mappings
            if bit < 14
        )

    def _ecam_resolve_pedestal_bl_pwm(self) -> int:
        """INT LT PED → Pin 6 + LED3/4 (Main- + Switching-BL), nicht Annu Pin 5."""
        if not self._lvars:
            # Ohne Sim-Daten bleibt ECAM lokal sichtbar (eigenständiges Panel).
            return ECAM_DEFAULT_BL_PWM
        if _tcas_ac_bus_confirmed_off(self._lvars, max_age=2.0):
            return 0
        pct = self._ecam_resolve_pedestal_percent()
        if pct is None:
            # Kein valides Readback (z. B. direkt nach Sim-Start):
            # ECAM nicht dunkel schalten, sondern sichtbar halten.
            return ECAM_DEFAULT_BL_PWM
        return _ecam_pedestal_bl_pwm_from_percent(pct)

    def _ecam_resolve_an_pwm(self, runtime: BoardRuntime, bl_pwm: int) -> int:
        """Pin 5 nur für Korry-Annu — nie vom INT-LT-Poti."""
        del bl_pwm
        if self._ecam_any_korry_lit(runtime):
            return ECAM_AN_HOLD_PWM
        return 0

    def _ecam_hold_backlight_on(self, board_id: str) -> None:
        runtime = self._runtimes.get(board_id)
        if not runtime or board_id not in self._serial_ports:
            return
        self._ecam_send_bl_an(board_id, ECAM_DEFAULT_BL_PWM, 0)

    def _ecam_resolve_pedestal_pwm(self, board_id: str) -> tuple[int, int]:
        """BL aus INT LT PED; AN separat (Korry/Hold)."""
        runtime = self._runtimes.get(board_id)
        bl = self._ecam_resolve_pedestal_bl_pwm()
        if runtime is None:
            an = 0 if bl <= 0 else ECAM_DEFAULT_AN_PWM
        else:
            an = self._ecam_resolve_an_pwm(runtime, bl)
        return bl, an

    def _ecam_sync_backlight(self, board_id: str, *, force: bool = False) -> None:
        runtime = self._runtimes.get(board_id)
        if not runtime or board_id not in self._serial_ports:
            return
        if runtime.disco_active:
            return
        now = time.monotonic()
        if self._ecam_startup_active(runtime, now):
            return

        if not self._lvars:
            # Standalone-Fallback: kein Sim-Readback -> Backlight nicht hart ausschalten.
            self._ecam_hold_backlight_on(board_id)
            return

        if _tcas_ac_bus_confirmed_off(self._lvars, max_age=2.0):
            if force or runtime.feltypaede_bl_pwm != 0 or runtime.feltypaede_an_pwm != 0:
                self._ecam_send_bl_an(board_id, 0, 0)
            return

        pct = self._ecam_resolve_pedestal_percent()
        if pct is None:
            self._ecam_hold_backlight_on(board_id)
            return
        if pct > TCAS_BACKLIGHT_CONFIRM_MIN_PCT:
            runtime.ecam_lighting_seen = True

        if not runtime.ecam_lighting_seen:
            if runtime.ecam_bl_hold_started_at <= 0:
                runtime.ecam_bl_hold_started_at = now
            if now - runtime.ecam_bl_hold_started_at < TCAS_BACKLIGHT_HOLD_MAX_SEC:
                self._ecam_hold_backlight_on(board_id)
                return

        bl = self._ecam_resolve_pedestal_bl_pwm()
        an = self._ecam_resolve_an_pwm(runtime, bl)
        if (
            not force
            and runtime.feltypaede_bl_pwm == bl
            and runtime.feltypaede_an_pwm == an
        ):
            self._sync_ecam_switching_backlight(board_id)
            return
        self._ecam_send_bl_an(board_id, bl, an)

    def _ecam_resolve_pedestal_percent(self) -> float | None:
        """Robuster INT LT PED Readback (LVar/SimVar/Push-Cache)."""
        if not self._lvars:
            return None
        if _ann_lt_test_active(self._lvars):
            return 100.0

        ped = _tcas_lvar_percent(self._lvars, PEDESTAL_INT_LT_PED_LVAR)
        if ped is not None:
            return ped

        # Fallback: SIM-Poti aus Backend-SimVar-Client.
        if self._simvars is not None:
            for idx in (85, 15, 86):
                raw = self._simvars.get(f"LIGHT POTENTIOMETER:{idx}", "Percent")
                if raw is not None:
                    return max(0.0, min(100.0, float(raw)))

        # Zusätzlicher Fallback aus Push-Cache (wenn SimVar-Client noch nicht bereit ist).
        from app.services.sim_backend.wasm_push import lvar_cache_get

        for key in (
            "(A:LIGHT POTENTIOMETER:85, Percent)",
            "(A:LIGHT POTENTIOMETER:15, Percent)",
            "(A:LIGHT POTENTIOMETER:86, Percent)",
        ):
            raw = lvar_cache_get(key, max_age=999.0)
            if raw is not None:
                return max(0.0, min(100.0, float(raw)))

        return None

    def _ecam_send_bl_an(
        self, board_id: str, bl_pwm: int, an_pwm: int | None = None
    ) -> None:
        """ECAM: LED1–4 + BL (Pin 6) + AN (Pin 5) in einem Feltypaede-Frame."""
        runtime = self._runtimes.get(board_id)
        port = self._serial_ports.get(board_id)
        if not runtime or not port:
            return
        bl = max(0, min(255, int(bl_pwm)))
        if an_pwm is None:
            an = self._ecam_resolve_an_pwm(runtime, bl)
        else:
            an = max(0, min(255, int(an_pwm)))
        runtime.feltypaede_bl_pwm = bl
        runtime.feltypaede_an_pwm = an
        mask = self._build_sr_mask(runtime)
        runtime.ecam_last_sent_sr_mask = mask
        payload = mask_to_led_command(mask, bl=bl, an=an) + "\n"
        try:
            port.write(payload.encode("utf-8"))
            # Compatibility fallback for older Pro-Mini ECAM builds:
            # keep explicit device PWM path alive in addition to LEDx/BL/AN frame.
            port.write(f'{{"device":"Backlight_Brt","state":{bl}}}\n'.encode("utf-8"))
            port.write(f'{{"device":"Annu_BRT","state":{an}}}\n'.encode("utf-8"))
        except (serial.SerialException, OSError):
            pass

    def _send_ecam_pwm(self, board_id: str, bl: int, an: int) -> None:
        """PWM Pin 6/5 + SR (U4/U7 Backlight-Kanaele)."""
        self._ecam_send_bl_an(board_id, bl, an)

    def _sync_ecam_switching_backlight(self, board_id: str) -> None:
        """SR Maske: Korry + Main-BL (LED3) + Switching-BL (LED4, 4 Bit)."""
        runtime = self._runtimes.get(board_id)
        if not runtime or board_id not in self._serial_ports:
            return
        mask = self._build_sr_mask(runtime)
        if mask == runtime.ecam_last_sent_sr_mask:
            return
        runtime.ecam_last_sent_sr_mask = mask
        self._send_sr_mask(mask, board_id)

    def _sync_ecam_pedestal_lighting(self, board_id: str) -> None:
        """Backlight aus PED LT — unabhängig von TCAS/ACP/WXR."""
        runtime = self._runtimes.get(board_id)
        if not runtime or board_id not in self._serial_ports:
            return
        if self._ecam_startup_active(runtime, time.monotonic()):
            return
        if self._lvars and self._ecam_wasm_leds_ready():
            self._ecam_sync_backlight(board_id, force=True)
        else:
            self._force_ecam_pwm_on(board_id)

    def _force_ecam_pwm_on(self, board_id: str) -> None:
        """PWM Pin 6 (BL) + Pin 5 (AN) und Backlight-SR."""
        self._ecam_hold_backlight_on(board_id)

    def _poll_ecam_hw_test(self, now: float) -> None:
        for board_id, runtime in self._runtimes.items():
            if runtime.module_name != "PED-ECAM-SW":
                continue
            if board_id not in self._serial_ports:
                continue
            if runtime.ecam_hw_test_until <= 0:
                continue
            if now >= runtime.ecam_hw_test_until:
                runtime.ecam_hw_test_until = 0.0
                runtime.ecam_startup_started_at = 0.0
                runtime.led_bit_state.clear()
                runtime.sr_mask = 0
                runtime.ecam_last_sent_sr_mask = -1
                self._force_ecam_pwm_on(board_id)
                if self._lvars and self._ecam_wasm_leds_ready():
                    self._refresh_all_leds(board_id, force=True)
                if runtime.feltypaede_input_state and not runtime.ecam_switches_initialized:
                    self._init_ecam_switch_positions(
                        board_id, runtime.feltypaede_input_state
                    )
                    runtime.ecam_switches_initialized = True
                self.log_message.emit(
                    "PED-ECAM-SW: Starttest fertig — Annu + Tasten-Backlight aktiv.",
                    "ok",
                )
                continue

            if runtime.ecam_startup_started_at <= 0:
                runtime.ecam_startup_started_at = now
            elapsed = now - runtime.ecam_startup_started_at
            led_bits = self._ecam_led_bits(runtime)
            end_off = ECAM_STARTUP_END_OFF_SEC
            chase_end = max(
                ECAM_STARTUP_ALL_ON_SEC + ECAM_STARTUP_STEP_SEC,
                runtime.ecam_hw_test_until - runtime.ecam_startup_started_at - end_off,
            )

            if elapsed < ECAM_STARTUP_ALL_ON_SEC:
                mask = sum(1 << bit for bit in led_bits)
                bl_pwm, an_pwm = 255, 255
            elif elapsed < chase_end and led_bits:
                step = int((elapsed - ECAM_STARTUP_ALL_ON_SEC) / ECAM_STARTUP_STEP_SEC)
                bit = led_bits[step % len(led_bits)]
                mask = 1 << bit
                bl_pwm, an_pwm = 255, 255
            else:
                mask = 0
                bl_pwm, an_pwm = 255, 255

            if (
                runtime.sr_mask != mask
                or runtime.feltypaede_bl_pwm != bl_pwm
                or runtime.feltypaede_an_pwm != an_pwm
            ):
                self._apply_ecam_startup_frame(board_id, runtime, mask, bl_pwm, an_pwm)

    def _warn_ecam_wasm_missing(self) -> None:
        if self._fenix_wasm_live():
            return
        for runtime in self._runtimes.values():
            if runtime.module_name != "PED-ECAM-SW" or runtime.ecam_wasm_warned:
                continue
            runtime.ecam_wasm_warned = True
            self.log_message.emit(
                "PED-ECAM-SW: wasm_interface.py nicht verbunden — "
                "MSFS starten (mobiflight-event-module im Community-Ordner).",
                "warn",
            )

    def _poll_ecam_pending_releases(self, now: float) -> None:
        if not self._ecam_pending_releases:
            return
        pending: list[tuple[float, str, float]] = []
        for due_at, target, value in self._ecam_pending_releases:
            if not target:
                continue
            if now >= due_at:
                self._set_fenix_lvar(target, value)
            else:
                pending.append((due_at, target, value))
        self._ecam_pending_releases = pending

    def _wake_panel(self, board_id: str) -> None:
        runtime = self._runtimes.get(board_id)
        if not runtime or board_id not in self._serial_ports:
            return
        runtime.rmp_power_on = True
        if self._lvars and _is_rmp_module(runtime.module_name):
            profile = self._rmp_profile_for_runtime(runtime)
            _send_fenix_rmp_literal(
                self._sim_backend, profile.power_lvar, 0.0
            )
        self._wake_panel_hardware(board_id)

    def _wake_panel_hardware(self, board_id: str) -> None:
        runtime = self._runtimes.get(board_id)
        if not runtime or board_id not in self._serial_ports:
            return

        runtime.rmp_power_on = True
        runtime.rmp_goodbye_until = 0.0
        if not _is_rmp_module(runtime.module_name):
            runtime.last_display_text.clear()
        runtime.last_output_values.clear()
        self._clear_splash_now(board_id)
        if runtime.module_name == "PED-ECAM-SW":
            runtime.led_bit_state.clear()
            runtime.sr_mask = 0
            if not self._ecam_startup_active(runtime, time.monotonic()):
                self._apply_ecam_default_lighting(board_id)
        elif runtime.module_name in OHP_BRIDGE_MODULES:
            self._hyd_fuel_sync_backlight(board_id, force=True)
        elif runtime.module_name == "PED-WXR":
            self._apply_wxr_default_lighting(board_id)
        elif _is_rmp_module(runtime.module_name):
            runtime.rmp_backlight_init_done = False
            runtime.rmp_bl_pwm_sent = -1
            runtime.rmp_lighting_confirmed = False
            runtime.rmp_leds_synced = True
            runtime.rmp_power_on = True
            self._rmp_send_host_online(board_id, online=True)
            self._rmp_init_backlight(board_id)
        elif _is_acp_module(runtime.module_name):
            if not runtime.acp_backlight_init_done:
                self._acp_init_backlight(board_id)
            else:
                self._acp_sync_backlight(board_id, force=True)
        if self._lvars:
            self._refresh_all_displays(board_id)
            self._refresh_all_leds(board_id, force=True)
            if runtime.module_name != "PED-WXR":
                self._flush_pwm_outputs(board_id)
            elif not runtime.wxr_lighting_confirmed:
                self._wxr_hold_backlight_on(board_id)
        else:
            self._flush_board_outputs(board_id)
        if runtime.module_name == "ATC-TCAS":
            runtime.tcas_lighting_confirmed = False
            self._prime_tcas_hardware(board_id)

    def _power_off_panel_hardware(self, board_id: str) -> None:
        runtime = self._runtimes.get(board_id)
        if runtime and _is_rmp_module(runtime.module_name):
            runtime.rmp_power_on = False
            runtime.rmp_leds_synced = False
            runtime.rmp_backlight_init_done = False
            runtime.rmp_bl_pwm_sent = -1
            runtime.rmp_lighting_confirmed = False
            for bit in list(runtime.led_bit_state):
                runtime.led_bit_state[bit] = 0
            self._rmp_force_outputs_off(board_id)
            self._flush_serial(board_id)
            return
        self._send_sr_mask(0, board_id)
        self._blank_displays(board_id)
        for device in (
            "Backlight_BRT",
            "Backlight_Brt",
            HYD_FUEL_BACKLIGHT_DEVICE,
            HYD_FUEL_ANNUNCIATOR_DEVICE,
            "ILS_SEL",
            "MLS_SEL",
            "LED_ATC_FAIL",
        ):
            self._send_device_pwm(device, 0, board_id)
        self._flush_serial(board_id)

    @Slot()
    def shutdown_hardware_now(self) -> None:
        self._shutting_down = True
        self._shutdown_all_panels()

    def _shutdown_cpt_door_panel(self, board_id: str) -> None:
        port = self._serial_ports.get(board_id)
        if not port:
            return
        payload = build_cpt_door_command(led1=0, led2=0, bl=0)
        try:
            port.write(payload.encode("utf-8"))
        except (serial.SerialException, OSError):
            pass

    def _shutdown_all_panels(self) -> None:
        if self._lvars:
            for runtime in self._runtimes.values():
                if not _is_rmp_module(runtime.module_name):
                    continue
                seat = (getattr(runtime.mapping, "pilot_seat", "") or "").upper()
                module = (runtime.module_name or "").strip().upper()
                profile = get_rmp_profile(
                    "fo" if seat == "FO" or module == "RMP-FO" else "captain"
                )
                try:
                    _send_fenix_rmp_literal(
                        self._sim_backend, profile.power_lvar, 1.0
                    )
                except Exception:
                    # Shutdown must never abort on failing WASM writes.
                    pass
        for board_id in list(self._serial_ports.keys()):
            runtime = self._runtimes.get(board_id)
            if runtime and runtime.module_name == "CPT-DOOR":
                self._shutdown_cpt_door_panel(board_id)
                self._flush_serial(board_id)
                continue
            if runtime and runtime.module_name == "ATC-TCAS":
                self._tcas_power_off_hardware(board_id)
                self._flush_serial(board_id)
                continue
            if runtime and runtime.module_name == "PED-ECAM-SW":
                self._power_off_panel_hardware(board_id)
                self._flush_serial(board_id)
                continue
            if runtime:
                runtime.rmp_power_on = False
                runtime.rmp_goodbye_until = 0.0
                runtime.rmp_momentary_led.clear()
                runtime.rmp_momentary_until.clear()
                for bit in list(runtime.led_bit_state):
                    runtime.led_bit_state[bit] = 0
                runtime.last_display_text.clear()
            self._send_sr_mask(0, board_id)
            self._blank_displays(board_id)
            for device in (
                "Backlight_BRT",
                "Backlight_Brt",
                HYD_FUEL_BACKLIGHT_DEVICE,
                HYD_FUEL_ANNUNCIATOR_DEVICE,
                "ILS_SEL",
                "MLS_SEL",
                "LED_ATC_FAIL",
            ):
                self._send_device_pwm(device, 0, board_id)
            self._flush_serial(board_id)
        time.sleep(0.2)
        if self._shutting_down:
            for board_id in list(self._serial_ports.keys()):
                self._disconnect_serial(board_id, "Panel Hub beendet")

    def _flush_serial(self, board_id: str) -> None:
        pass  # flush() kann auf nicht-responsivem Port ewig blockieren — kein-op

    def _force_tcas_squawk_sync(self, board_id: str) -> None:
        runtime = self._runtimes.get(board_id)
        if not runtime or runtime.module_name != "ATC-TCAS":
            return
        if board_id not in self._serial_ports:
            return
        if self._tcas_user_editing(runtime):
            return
        text = self._resolve_tcas_boot_display(runtime)
        compact = text.strip().replace(" ", "")
        if self._is_tcas_boot_garbage_display(compact) or not compact:
            ack_text = self._tcas_hw_ack_display(runtime)
            if ack_text:
                text = ack_text
                compact = text.strip().replace(" ", "")
        previous = (runtime.last_display_text.get(0) or "").strip().replace(" ", "")
        pending = (getattr(runtime, "tcas_disp_pending_text", "") or "").strip().replace(
            " ", ""
        )
        # Schon korrekt (oder gerade rausgeschrieben) — kein USB/Log-Flood.
        if compact and (previous == compact or pending == compact):
            return
        ack_compact = (
            (getattr(runtime, "tcas_hw_ack_text", "") or "").strip().replace(" ", "")
        )
        if compact and ack_compact == compact and self._tcas_has_valid_hw_ack(
            runtime, max_age=90.0
        ):
            runtime.tcas_disp_pending_text = ""
            runtime.last_display_text[0] = (
                getattr(runtime, "tcas_hw_ack_text", "") or compact
            )
            return
        sync_key = f"{board_id}:force-squawk"
        now_guard = time.monotonic()
        if now_guard - self._unmapped_log_at.get(sync_key, 0.0) < 25.0:
            return
        self._unmapped_log_at[sync_key] = now_guard
        self._tcas_disp_hw_reset(board_id)
        runtime.tcas_force_disp_resend = False
        runtime.tcas_disp_override = None
        runtime.tcas_edit_char_count = -1
        runtime.tcas_display_burst_until = time.monotonic() + 1.0
        runtime.last_display_text.pop(0, None)
        runtime.tcas_disp_pending_text = compact
        self._send_display(0, text, board_id, force_log=False)
        self._tcas_disp_hw_refresh(board_id)
        log_key = f"{board_id}:squawk-sync"
        now = time.monotonic()
        prev = (getattr(self, "_tcas_squawk_log_last", {}) or {}).get(log_key)
        if prev != compact or now - float(
            (getattr(self, "_tcas_squawk_log_at", {}) or {}).get(log_key, 0.0)
        ) >= 12.0:
            if not hasattr(self, "_tcas_squawk_log_last"):
                self._tcas_squawk_log_last = {}
                self._tcas_squawk_log_at = {}
            self._tcas_squawk_log_last[log_key] = compact
            self._tcas_squawk_log_at[log_key] = now
            self.log_message.emit(
                f"ATC-TCAS: Squawk-Sync → Panel «{text}»",
                "info",
            )

    def _tcas_has_valid_hw_ack(
        self, runtime: BoardRuntime, *, max_age: float = 120.0
    ) -> bool:
        ack_text = (getattr(runtime, "tcas_hw_ack_text", "") or "").strip().replace(
            " ", ""
        )
        ack_at = float(getattr(runtime, "tcas_hw_ack_at", 0.0) or 0.0)
        if not ack_text or not ack_at:
            return False
        if time.monotonic() - ack_at > max_age:
            return False
        return not self._is_tcas_boot_garbage_display(ack_text)

    def _tcas_hw_ack_display(self, runtime: BoardRuntime) -> str | None:
        if not self._tcas_has_valid_hw_ack(runtime):
            return None
        text = (getattr(runtime, "tcas_hw_ack_text", "") or "").strip()
        compact = text.replace(" ", "")
        if not compact or self._is_tcas_boot_garbage_display(compact):
            return None
        return text[:4].ljust(4) if len(text) <= 4 else text

    def _tcas_note_hardware_ack(
        self, board_id: str, runtime: BoardRuntime, ack_text: str
    ) -> None:
        text = (ack_text or "").strip()
        compact = text.replace(" ", "")
        runtime.tcas_hw_ack_text = text
        runtime.tcas_hw_ack_at = time.monotonic()
        if not compact or self._is_tcas_boot_garbage_display(compact):
            runtime.tcas_display_stuck_boot = True
            runtime.tcas_display_stuck_since = time.monotonic()
            return
        pending = (getattr(runtime, "tcas_disp_pending_text", "") or "").strip().replace(
            " ", ""
        )
        if pending and pending != compact:
            runtime.tcas_display_stuck_boot = True
            runtime.tcas_display_stuck_since = time.monotonic()
            return
        runtime.tcas_disp_pending_text = ""
        runtime.last_display_text[0] = text
        runtime.tcas_display_stuck_boot = False
        runtime.tcas_display_stuck_since = 0.0
        self._tcas_startup_resync_due_at.pop(board_id, None)
        self._tcas_startup_resync_attempts.pop(board_id, None)

    def _recover_tcas_startup(self, board_id: str, *, power_cycle: bool = False) -> None:
        """Robuster Startup-Recover fuer TCAS (z. B. 8.8.8.8 bleibt stehen)."""
        runtime = self._runtimes.get(board_id)
        if not runtime or runtime.module_name != "ATC-TCAS":
            return
        if board_id not in self._serial_ports:
            return
        if self._tcas_user_editing(runtime):
            return
        startup_window = (
            time.monotonic() - float(runtime.tcas_serial_opened_at or 0.0) < 90.0
        )
        if self._tcas_has_valid_hw_ack(runtime) and not startup_window:
            if not getattr(runtime, "tcas_display_stuck_boot", False):
                runtime.tcas_display_stuck_boot = False
                return
        now = time.monotonic()
        if now < float(getattr(self, "_usb_bus_calm_until", 0.0) or 0.0):
            return
        # Kein panel_power-Cycle — stört RMP/ACP-USB (nur Squawk/Backlight-Resync).
        self._prime_tcas_hardware(board_id)
        self._send_splash_clear(board_id)
        self._force_tcas_squawk_sync(board_id)
        time.sleep(0.04)
        self._force_tcas_squawk_sync(board_id)
        self._schedule_tcas_display_burst(board_id, seconds=1.4)
        runtime.tcas_display_dirty = True
        runtime.last_display_text.pop(0, None)

    def _prime_tcas_hardware(self, board_id: str) -> None:
        runtime = self._runtimes.get(board_id)
        if not runtime or board_id not in self._serial_ports:
            return
        self._tcas_disp_hw_reset(board_id)
        if not runtime.last_display_text.get(0):
            boot_text = None
            if self._lvars:
                boot_text = self._resolve_tcas_boot_display(runtime)
            if not boot_text or self._is_tcas_boot_garbage_display(
                boot_text.strip().replace(" ", "")
            ):
                boot_text = self._tcas_hw_ack_display(runtime)
            if boot_text and not self._is_tcas_boot_garbage_display(
                boot_text.strip().replace(" ", "")
            ):
                self._send_display(0, boot_text, board_id)
        runtime.tcas_bl_hold_logged = False
        self._apply_tcas_backlight(board_id, force=True)
        self._sync_tcas_atc_fail_led(board_id, force=True)

    def _tcas_disp_hw_reset(self, board_id: str) -> None:
        """Panel aus Setup/MAX7219-Test — Text kommt separat via _send_display()."""
        runtime = self._runtimes.get(board_id)
        if not runtime or board_id not in self._serial_ports:
            return
        now = time.monotonic()
        if now - float(getattr(runtime, "tcas_disp_reset_at", 0.0) or 0.0) < 0.08:
            return
        runtime.tcas_disp_reset_at = now
        for payload in (
            b'{"panel_power":1}\n',
            b'{"msfs":1}\n',
            b'{"exit_setup":1}\n',
            b'{"splash":0}\n',
            b'{"disp_brt":12}\n',
            b'{"max7219_reset":1}\n',
            b'{"disp_refresh":1}\n',
            b'{"disp_refresh":1}\n',
        ):
            self._tcas_serial_write_immediate(board_id, payload)
        runtime.tcas_panel_power_on = True
        runtime.tcas_msfs_flag_sent = 1
        runtime.tcas_disp_bl_sent = TCAS_MAX7219_BRIGHTNESS
        try:
            guarded_flush(self._serial_ports[board_id])
        except (serial.SerialException, OSError, PermissionError):
            pass

    def _tcas_disp_hw_refresh(self, board_id: str) -> None:
        """MAX7219 nach Squawk-Text — nie vor leerem host_display."""
        runtime = self._runtimes.get(board_id)
        if not runtime or board_id not in self._serial_ports:
            return
        pending = (getattr(runtime, "tcas_disp_pending_text", "") or "").strip()
        shown = (runtime.last_display_text.get(0) or "").strip()
        if not pending and not shown:
            return
        self._tcas_serial_write_immediate(board_id, b'{"disp_refresh":1}\n')
        try:
            guarded_flush(self._serial_ports[board_id])
        except (serial.SerialException, OSError, PermissionError):
            pass

    def _sync_tcas_atc_fail_led(self, board_id: str, *, force: bool = False) -> None:
        runtime = self._runtimes.get(board_id)
        if (
            not runtime
            or runtime.module_name != "ATC-TCAS"
            or board_id not in self._serial_ports
            or runtime.tcas_maq_mode
            or runtime.disco_active
            or not self._lvars
        ):
            return
        value = _resolve_tcas_atc_fail(self._lvars, max_age=0.0)
        if not force and runtime.last_output_values.get("LED_ATC_FAIL") == value:
            return
        runtime.last_output_values["LED_ATC_FAIL"] = value
        self._send_device_pwm("LED_ATC_FAIL", value, board_id)

    def _tcas_note_light_sample(self, key: str, value: float) -> bool:
        # NUR INT LT PED zählt für das TCAS-Backlight. Andere Lichtquellen
        # (OVD, Poti 15/85/86) dürfen den Wert nicht auf Dauer-100 % ziehen.
        if "A_PED_LIGHTING_PEDESTAL" not in _normalize_subscribe_key(key):
            return False
        pct = _tcas_light_value_to_percent(key, value)
        prev = self._tcas_light_samples.get("PED")
        self._tcas_light_samples["PED"] = pct
        if prev is not None and abs(pct - prev) < 0.15:
            return False
        return True

    def _tcas_resolve_light_percent(self) -> float:
        # Maßgeblich ist allein INT LT PED (A_PED_LIGHTING_PEDESTAL).
        if self._lvars:
            return max(0.0, min(100.0, _tcas_integral_lighting_percent(
                self._lvars, self._simvars
            )))
        return self._tcas_light_samples.get("PED", 0.0)

    def _tcas_apply_lighting_to_boards(self, *, force: bool = False) -> None:
        for board_id, runtime in self._runtimes.items():
            if (
                runtime.module_name != "ATC-TCAS"
                or board_id not in self._serial_ports
                or runtime.disco_active
                or not self._tcas_ac_powered(board_id)
            ):
                continue
            self._apply_tcas_backlight(board_id, force=force)

    def _tcas_ensure_max7219_brightness(
        self,
        board_id: str,
        *,
        force: bool = False,
        visible: bool = True,
    ) -> None:
        """MAX7219-Segmentanzeige — unabhängig von Label-Backlight (INT LT)."""
        runtime = self._runtimes.get(board_id)
        if not runtime or board_id not in self._serial_ports:
            return
        if runtime.tcas_maq_mode or runtime.tcas_fw_settings_active:
            return
        level = TCAS_MAX7219_BRIGHTNESS if visible else 0
        prev = getattr(runtime, "tcas_disp_bl_sent", -1)
        if level == prev and not force:
            return
        runtime.tcas_disp_bl_sent = level
        self._tcas_serial_write_immediate(
            board_id, f'{{"disp_brt":{level}}}\n'
        )

    def _tcas_hold_backlight_on(self, board_id: str, *, force: bool = False) -> None:
        """SR + PWM an bis Fenix INT LT LVar/SimVar geliefert wird."""
        runtime = self._runtimes.get(board_id)
        if not runtime or board_id not in self._serial_ports:
            return
        if runtime.module_name != "ATC-TCAS":
            return
        if not self._pedestal_ac_powered():
            # Direkt dimmen — _pedestal_ac_backlight_off → _apply_tcas_backlight → Rekursion.
            if runtime.tcas_bl_pwm_sent != 0 or runtime.tcas_sr_mask_sent != 0:
                runtime.tcas_bl_pwm_sent = 0
                runtime.tcas_sr_mask_sent = 0
                runtime.tcas_last_light_pct = 0.0
                runtime.tcas_lighting_confirmed = False
                for bit in range(8):
                    runtime.led_bit_state[bit] = 0
                self._tcas_serial_write_immediate(
                    board_id, b'{"device":"Backlight_Brt","state":0}\n'
                )
                self._tcas_serial_write_immediate(board_id, b'{"sr":0}\n')
            return
        pwm = TCAS_BACKLIGHT_HOLD_PWM
        now = time.monotonic()
        if (
            not force
            and runtime.tcas_bl_pwm_sent == pwm
            and runtime.tcas_sr_mask_sent == 0xFF
            and now - runtime.tcas_bl_hold_last_send < 2.0
        ):
            return
        runtime.tcas_bl_hold_last_send = now
        runtime.tcas_bl_pwm_sent = pwm
        runtime.last_output_values["Backlight_Brt"] = pwm
        runtime.tcas_sr_mask_sent = 0xFF
        for bit in range(8):
            runtime.led_bit_state[bit] = 1
        if runtime.tcas_maq_mode:
            self._sync_maq_atc_outputs(board_id, force=force)
            if not runtime.tcas_bl_hold_logged:
                runtime.tcas_bl_hold_logged = True
                self.log_message.emit(
                    f"[TCAS-BL] hold PWM {pwm} — warte auf INT LT PED/OH",
                    "info",
                )
            return
        self._tcas_serial_write_immediate(
            board_id, f'{{"device":"Backlight_Brt","state":{pwm}}}\n'
        )
        self._tcas_serial_write_immediate(board_id, b'{"sr":255}\n')
        if not runtime.tcas_bl_hold_logged:
            runtime.tcas_bl_hold_logged = True
            self.log_message.emit(
                f"[TCAS-BL] hold PWM {pwm} — warte auf INT LT PED/OH",
                "info",
            )

    def _resolve_tcas_pwm_from_mapping(
        self, runtime: BoardRuntime
    ) -> tuple[int, float] | None:
        if not self._lvars:
            return None
        for mapping in runtime.pwm_outputs:
            pin = _normalize_output_pin(
                mapping.pin or mapping.device or mapping.name
            )
            if pin != "Backlight_Brt":
                continue
            raw = _read_source_value(mapping.source or "", self._lvars, max_age=999.0)
            if raw is None:
                return None
            pct = max(0.0, min(100.0, float(raw)))
            if pct <= TCAS_BACKLIGHT_CONFIRM_MIN_PCT:
                return None
            pwm = _tcas_integral_percent_to_pwm(pct)
            return pwm, pct
        return None

    def _apply_maq_tcas_backlight(
        self, board_id: str, *, force: bool = False
    ) -> None:
        """MAQ ATC.ino — BL/LED1 über build_maq_atc_command, nicht JSON."""
        if not self._lvars:
            return
        runtime = self._runtimes.get(board_id)
        if (
            not runtime
            or runtime.module_name != "ATC-TCAS"
            or board_id not in self._serial_ports
            or not runtime.tcas_maq_mode
            or runtime.disco_active
            or runtime.tcas_fw_settings_active
        ):
            return
        if not _tcas_ac_bus_powered(self._lvars):
            if runtime.tcas_bl_pwm_sent != 0 or runtime.tcas_sr_mask_sent != 0:
                runtime.tcas_bl_pwm_sent = 0
                runtime.tcas_sr_mask_sent = 0
                runtime.tcas_last_light_pct = 0.0
                runtime.tcas_lighting_confirmed = False
                for bit in range(8):
                    runtime.led_bit_state[bit] = 0
                runtime.last_output_values["Backlight_Brt"] = 0
                self._sync_maq_atc_outputs(board_id, force=True)
            return
        if not self._tcas_ac_powered(board_id):
            return
        now = time.monotonic()
        pct = self._tcas_resolve_light_percent()
        if pct > TCAS_BACKLIGHT_CONFIRM_MIN_PCT:
            runtime.tcas_lighting_seen = True
        if not runtime.tcas_lighting_seen and not runtime.tcas_lighting_confirmed:
            if runtime.tcas_bl_hold_started_at <= 0:
                runtime.tcas_bl_hold_started_at = now
            if now - runtime.tcas_bl_hold_started_at < TCAS_BACKLIGHT_HOLD_MAX_SEC:
                self._tcas_hold_backlight_on(board_id, force=force)
                return
        runtime.tcas_lighting_confirmed = True
        runtime.tcas_bl_hold_started_at = 0.0
        pwm = _tcas_integral_percent_to_pwm(pct)
        previous = runtime.tcas_bl_pwm_sent
        pct_changed = (
            runtime.tcas_last_light_pct < 0
            or abs(pct - runtime.tcas_last_light_pct) >= 0.15
        )
        pwm_changed = previous < 0 or abs(int(previous) - int(pwm)) >= 1
        runtime.tcas_last_light_pct = pct
        runtime.tcas_bl_pwm_sent = pwm
        runtime.last_output_values["Backlight_Brt"] = pwm
        if force or pwm_changed or pct_changed:
            self._sync_maq_atc_outputs(board_id, force=force)
            last_log = self._tcas_bl_log_pct.get(board_id, -999.0)
            if force or abs(pct - last_log) >= 0.5:
                self._tcas_bl_log_pct[board_id] = pct
                ped_raw = self._lvars.get_fast(
                    "L:A_PED_LIGHTING_PEDESTAL", max_age=3.0
                )
                ped_txt = f"{float(ped_raw):.2f}" if ped_raw is not None else "—"
                _log.debug(
                    "[TCAS-BL/MAQ] INT LT PED=%s → %.1f%% → PWM %s",
                    ped_txt,
                    pct,
                    pwm,
                )

    def _apply_tcas_backlight(
        self,
        board_id: str,
        *,
        force: bool = False,
    ) -> None:
        """Eigenständig: nur INT LT PED (A_PED_LIGHTING_PEDESTAL) → PWM + SR."""
        runtime = self._runtimes.get(board_id)
        if runtime and runtime.tcas_maq_mode:
            self._apply_maq_tcas_backlight(board_id, force=force)
            return
        if not self._lvars:
            return
        if (
            not runtime
            or runtime.module_name != "ATC-TCAS"
            or board_id not in self._serial_ports
            or runtime.disco_active
            or runtime.tcas_fw_settings_active
        ):
            return
        if self._lvars is not None and not _tcas_ac_bus_powered(self._lvars):
            if runtime.tcas_bl_pwm_sent != 0 or runtime.tcas_sr_mask_sent != 0:
                runtime.tcas_bl_pwm_sent = 0
                runtime.tcas_sr_mask_sent = 0
                runtime.tcas_last_light_pct = 0.0
                runtime.tcas_lighting_confirmed = False
                for bit in range(8):
                    runtime.led_bit_state[bit] = 0
                self._tcas_serial_write_immediate(
                    board_id, b'{"device":"Backlight_Brt","state":0}\n'
                )
                self._tcas_serial_write_immediate(board_id, b'{"sr":0}\n')
            return
        if not self._tcas_ac_powered(board_id):
            return
        now = time.monotonic()
        pct = self._tcas_resolve_light_percent()
        if pct > TCAS_BACKLIGHT_CONFIRM_MIN_PCT:
            runtime.tcas_lighting_seen = True

        # Solange INT LT PED noch nie gepusht wurde: kurz hell halten,
        # damit man im Dunkeln sieht dass das Panel lebt.
        if not runtime.tcas_lighting_seen and not runtime.tcas_lighting_confirmed:
            if runtime.tcas_bl_hold_started_at <= 0:
                runtime.tcas_bl_hold_started_at = now
            if now - runtime.tcas_bl_hold_started_at < TCAS_BACKLIGHT_HOLD_MAX_SEC:
                self._tcas_hold_backlight_on(board_id, force=force)
                return

        runtime.tcas_lighting_confirmed = True
        runtime.tcas_bl_hold_started_at = 0.0
        on = _tcas_backlight_is_on(pct)
        pwm = _tcas_integral_percent_to_pwm(pct)  # active-low: niedrig=hell, 0=aus

        previous = runtime.tcas_bl_pwm_sent
        pct_changed = (
            runtime.tcas_last_light_pct < 0
            or abs(pct - runtime.tcas_last_light_pct) >= 0.15
        )
        pwm_changed = previous < 0 or abs(int(previous) - int(pwm)) >= 1
        runtime.tcas_last_light_pct = pct
        runtime.tcas_bl_pwm_sent = pwm
        runtime.last_output_values["Backlight_Brt"] = pwm
        if force or pwm_changed or pct_changed:
            self._tcas_serial_write_immediate(
                board_id, f'{{"device":"Backlight_Brt","state":{pwm}}}\n'
            )
            self._tcas_serial_write_immediate(
                board_id, b'{"sr":255}\n' if on else b'{"sr":0}\n'
            )
            last_log = self._tcas_bl_log_pct.get(board_id, -999.0)
            if force or abs(pct - last_log) >= 0.5:
                self._tcas_bl_log_pct[board_id] = pct
                ped_raw = None
                if self._lvars:
                    ped_raw = self._lvars.get_fast(
                        "L:A_PED_LIGHTING_PEDESTAL", max_age=3.0
                    )
                ped_txt = f"{float(ped_raw):.2f}" if ped_raw is not None else "—"
                _log.debug(
                    "[TCAS-BL] INT LT PED=%s → %.1f%% → PWM %s (%s)",
                    ped_txt,
                    pct,
                    pwm,
                    "an" if on else "aus",
                )
        self._sync_tcas_sr_leds(
            board_id, force=force or pct_changed, percent=pct
        )

    def _apply_deferred_backlight_syncs(self) -> None:
        """Backlight nach LVar-Push-Batch — max. ein Serial-Roundtrip pro Panel-Typ."""
        if self._tcas_bl_dirty:
            self._tcas_bl_dirty = False
            self._poll_tcas_integral_backlight()
            self._poll_rmp_backlight()
        if self._wxr_bl_dirty:
            self._wxr_bl_dirty = False
            for wxr_id in self._wxr_board_ids():
                runtime = self._runtimes.get(wxr_id)
                if (
                    runtime
                    and not runtime.disco_active
                    and wxr_id in self._serial_ports
                ):
                    if runtime.wxr_backlight_init_done:
                        self._wxr_sync_backlight(wxr_id, force=True)
                    else:
                        self._wxr_init_backlight(wxr_id)
        if self._cpt_door_bl_dirty:
            self._cpt_door_bl_dirty = False
            for cd_id, cd_rt in self._runtimes.items():
                if cd_rt.module_name == "CPT-DOOR" and cd_id in self._serial_ports:
                    self._sync_cpt_door_outputs(cd_id)

    def _poll_tcas_integral_backlight(self) -> None:
        """Nur TCAS — ACP/RMP haben eigene Backlight-Polls."""
        if not self._lvars:
            return
        for board_id, runtime in self._runtimes.items():
            if board_id not in self._serial_ports:
                continue
            if runtime.module_name == "ATC-TCAS":
                self._apply_tcas_backlight(board_id)

    def _acp_sidecar_reachable(self, board_id: str, runtime: BoardRuntime) -> bool:
        """ACP über Sidecar-Hook (Panel Hub) — ohne Bridge-COM."""
        if board_id in self._serial_ports:
            return True
        if not _is_acp_module(runtime.module_name):
            return False
        if runtime.module_name not in self._local_skip_modules:
            return False
        return getattr(self, "_acp_sidecar_led_hook", None) is not None

    def _acp_sidecar_owns_serial(self, board_id: str, runtime: BoardRuntime) -> bool:
        """Sidecar hält COM — Bridge darf keine SR/BL/AN mehr schreiben."""
        if not _is_acp_module(runtime.module_name):
            return False
        if runtime.module_name in self._local_skip_modules:
            return True
        return (
            board_id not in self._serial_ports
            and self._acp_sidecar_reachable(board_id, runtime)
        )

    def _acp_board_ids(self) -> list[str]:
        out: list[str] = []
        for board_id, runtime in self._runtimes.items():
            if not _is_acp_module(runtime.module_name):
                continue
            # Sidecar-ACP (Panel Hub skip): trotzdem BL syncen via Hook.
            if runtime.module_name in self._local_skip_modules:
                if self._acp_sidecar_reachable(board_id, runtime):
                    out.append(board_id)
                continue
            if board_id in self._serial_ports:
                out.append(board_id)
        return out

    def _poll_acp_backlight(self) -> None:
        """ACP Captain + FO — jedes Board eigenständig (eigener COM, kein TCAS-Coupling)."""
        if not self._lvars:
            return
        now = time.monotonic()
        for board_id in self._acp_board_ids():
            runtime = self._runtimes.get(board_id)
            if not runtime or runtime.disco_active:
                continue
            if runtime.acp_led_sync_due_at > 0.0 and now >= runtime.acp_led_sync_due_at:
                runtime.acp_led_sync_due_at = 0.0
                self._refresh_all_leds(board_id, force=True)
            if not runtime.acp_backlight_init_done:
                self._acp_init_backlight(board_id)
            else:
                self._acp_sync_backlight(board_id)
            last = self._acp_annu_keepalive_at.get(board_id, 0.0)
            if now - last >= ACP_ANNU_LED_KEEPALIVE_SEC:
                self._acp_annu_keepalive_at[board_id] = now
                self._acp_sync_annu_leds(board_id, runtime, force=True)

    def _poll_rmp_backlight(self) -> None:
        """RMP Backlight getrennt von TCAS-Polling."""
        if not self._lvars:
            return
        now = time.monotonic()
        for board_id in self._rmp_board_ids():
            runtime = self._runtimes.get(board_id)
            if not runtime:
                continue
            # Init nur bei Connect/AC — sonst wacht FO auf wenn Captain dreht.
            if not runtime.rmp_backlight_init_done:
                continue
            if not self._rmp_board_needs_live_sync(board_id, runtime, now):
                continue
            self._rmp_sync_backlight(board_id)

    def _rmp_board_ids(self) -> list[str]:
        return [
            board_id
            for board_id, runtime in self._runtimes.items()
            if _is_rmp_module(runtime.module_name) and board_id in self._serial_ports
        ]

    def _rmp_sync_all_backlights(self, *, force: bool = False) -> None:
        for board_id in self._rmp_board_ids():
            self._rmp_sync_backlight(board_id, force=force)

    def _rmp_effective_light_pct(self, runtime: BoardRuntime) -> float:
        if runtime.rmp_lighting_confirmed and runtime.rmp_last_light_pct >= 0:
            return runtime.rmp_last_light_pct
        return 0.0

    def _rmp_send_host_online(self, board_id: str, *, online: bool) -> None:
        self._rmp_serial_write(board_id, build_rmp_state_command(online=online))

    def _rmp_ensure_max7219_brightness(
        self,
        board_id: str,
        *,
        force: bool = False,
        visible: bool | None = None,
    ) -> None:
        """MAX7219-Frequenzanzeige — Helligkeit unabhängig von Panel-Backlight (INT LT)."""
        runtime = self._runtimes.get(board_id)
        if not runtime or board_id not in self._serial_ports:
            return
        if visible is None:
            # Frequenzziffern immer an, sobald Panel ON — nicht an AC-Bus koppeln.
            # Sonst bleibt MAX7219 schwarz (User: „Display tot“), obwohl DISP>>> im Log steht.
            visible = _rmp_panel_powered(runtime)
        disp_bl = RMP_MAX7219_BRIGHTNESS if visible else 0
        prev = getattr(runtime, "rmp_disp_bl_sent", -1)
        if disp_bl == prev and not force:
            return
        runtime.rmp_disp_bl_sent = disp_bl
        self._rmp_serial_write(board_id, build_rmp_disp_bl_command(disp_bl=disp_bl))

    def _rmp_refresh_display_brightness(self, board_id: str) -> None:
        self._rmp_ensure_max7219_brightness(board_id)

    def _poll_tcas_atc_fail_leds(self) -> None:
        if not self._lvars:
            return
        for board_id, runtime in self._runtimes.items():
            if board_id not in self._serial_ports:
                continue
            if runtime.module_name != "ATC-TCAS" or runtime.tcas_maq_mode:
                continue
            self._sync_tcas_atc_fail_led(board_id)

    def _poll_tcas_rotary_leds(self) -> None:
        if not self._lvars:
            return
        for board_id, runtime in self._runtimes.items():
            if board_id not in self._serial_ports:
                continue
            if runtime.module_name != "ATC-TCAS" or runtime.tcas_maq_mode:
                continue
            self._sync_tcas_rotary_leds(board_id)

    def _poll_tcas_xpndr(self) -> None:
        if not self._lvars:
            return
        has_tcas = any(
            runtime.module_name == "ATC-TCAS"
            for runtime in self._runtimes.values()
        )
        if not has_tcas:
            return
        if not self._tcas_lvars_ready:
            _ensure_tcas_xpndr_lvars(self._lvars)
            self._tcas_lvars_ready = True
        if float(self._lvars.get_fast("L:XPNDR_act", max_age=0.0) or 0.0) > 0:
            _process_tcas_xpndr_act(self._lvars, self._simvars, self._sim_backend)
        timeout = self._lvars.get_fast("L:XPNDR_timeout", max_age=0.0)
        if timeout is not None and float(timeout) > 0:
            _poll_tcas_timeout(self._lvars, self._simvars)

    def _sync_tcas_sr_leds(
        self,
        board_id: str,
        *,
        force: bool = False,
        percent: float | None = None,
    ) -> None:
        """Shift-Register: Positions-LEDs (Sim) + Label-Backlight (INT LT / Poti)."""
        runtime = self._runtimes.get(board_id)
        if (
            not runtime
            or runtime.module_name != "ATC-TCAS"
            or board_id not in self._serial_ports
            or runtime.tcas_maq_mode
            or not self._tcas_ac_powered(board_id)
        ):
            return
        pwm = int(runtime.last_output_values.get("Backlight_Brt", 0) or 0)
        if percent is None and self._lvars:
            percent = _tcas_integral_lighting_percent(self._lvars, self._simvars)
        bl_mask = _tcas_backlight_sr_mask(pwm, percent)
        pos_mask = 0
        if self._lvars:
            from app.services.tcas_lvars import tcas_rotary_led_mask

            pos_mask = tcas_rotary_led_mask(self._lvars, max_age=0.2)
        if pwm >= 20 or (percent is not None and float(percent) > 0.5):
            combined = 0xFF
        else:
            combined = pos_mask | bl_mask
        if not force and runtime.tcas_sr_mask_sent == combined:
            return
        runtime.tcas_sr_mask_sent = combined
        for bit in range(8):
            runtime.led_bit_state[bit] = 1 if (combined >> bit) & 1 else 0
        self._send_sr_mask(self._build_sr_mask(runtime), board_id)

    def _sync_tcas_backlight_shift(
        self,
        board_id: str,
        *,
        force: bool = False,
        percent: float | None = None,
    ) -> None:
        self._sync_tcas_sr_leds(board_id, force=force, percent=percent)

    def _sync_tcas_rotary_leds(self, board_id: str, *, force: bool = False) -> None:
        self._sync_tcas_sr_leds(board_id, force=force)

    def _clear_splash_now(self, board_id: str) -> None:
        runtime = self._runtimes.get(board_id)
        if not runtime:
            return
        runtime.splash_cleared = True
        runtime.splash_clear_at = 0.0
        self._send_splash_clear(board_id)

    def _show_goodbye(self, board_id: str) -> None:
        runtime = self._runtimes.get(board_id)
        if not runtime or board_id not in self._serial_ports:
            return

        runtime.rmp_goodbye_until = time.monotonic() + RMP_GOODBYE_SECONDS
        runtime.rmp_leds_synced = False
        runtime.rmp_momentary_led.clear()
        runtime.rmp_backlight_init_done = False
        runtime.rmp_bl_pwm_sent = -1
        for bit in list(runtime.led_bit_state):
            runtime.led_bit_state[bit] = 0
        runtime.last_output_values.pop("ILS_SEL", None)
        runtime.last_output_values.pop("MLS_SEL", None)
        self._send_display(0, RMP_GOODBYE_LEFT, board_id)
        self._send_display(1, RMP_GOODBYE_RIGHT, board_id)
        runtime.last_display_text[0] = RMP_GOODBYE_LEFT
        runtime.last_display_text[1] = RMP_GOODBYE_RIGHT
        self._rmp_apply_hardware_dark(board_id, clear_displays=False)

    def _poll_goodbye(self, now: float) -> None:
        for board_id, runtime in self._runtimes.items():
            if board_id not in self._serial_ports or runtime.rmp_goodbye_until <= 0:
                continue
            if now < runtime.rmp_goodbye_until:
                continue
            runtime.rmp_goodbye_until = 0.0
            if _is_rmp_module(runtime.module_name):
                self._rmp_apply_hardware_dark(board_id, clear_displays=True)
                runtime.last_display_text.clear()
            else:
                self._blank_displays(board_id)
                self._send_device_pwm("Backlight_BRT", 0, board_id)

    def _rmp_apply_hardware_dark(
        self, board_id: str, *, clear_displays: bool = True
    ) -> None:
        """RMP-LEDs/BL aus — Panel bleibt online (STATE:01), Inputs laufen weiter."""
        runtime = self._runtimes.get(board_id)
        port = self._serial_ports.get(board_id)
        if not runtime or not port:
            return
        runtime.rmp_leds_synced = False
        runtime.rmp_momentary_led.clear()
        for bit in list(runtime.led_bit_state):
            runtime.led_bit_state[bit] = 0
        runtime.last_output_values.pop("ILS_SEL", None)
        runtime.last_output_values.pop("MLS_SEL", None)
        try:
            port.write(
                build_rmp_dark_commands(clear_displays=clear_displays).encode("utf-8")
            )
        except (serial.SerialException, OSError):
            pass

    def _blank_displays(self, board_id: str) -> None:
        runtime = self._runtimes.get(board_id)
        if not runtime:
            return
        blank = "    " if runtime.module_name == "ATC-TCAS" else "       "
        for module, _mapping in runtime.display_mappings:
            self._send_display(module, blank, board_id)
            runtime.last_display_text[module] = blank

    def _refresh_all_outputs(self, board_id: str) -> None:
        runtime = self._runtimes.get(board_id)
        if not runtime or board_id not in self._serial_ports:
            return
        runtime.last_output_values.clear()
        runtime.last_display_text.clear()
        self._refresh_all_leds(board_id, force=True)
        self._flush_pwm_outputs(board_id)
        self._clear_splash_now(board_id)
        self._refresh_all_displays(board_id)

    def _apply_ecam_default_lighting(self, board_id: str) -> None:
        self._sync_ecam_pedestal_lighting(board_id)

    def _prefetch_ecam_output_lvars(self, runtime: BoardRuntime) -> None:
        if self._lvars is None:
            return
        names: list[str] = []
        for _bit, mapping in runtime.led_mappings:
            lvar = _extract_lvar(mapping.source or "")
            if lvar and lvar not in names:
                names.append(lvar)
        for mapping in runtime.pwm_outputs:
            lvar = _extract_lvar(mapping.source or "")
            if lvar and lvar not in names:
                names.append(lvar)
        if ECAM_PEDESTAL_LVAR not in names:
            names.append(ECAM_PEDESTAL_LVAR)
        if not names:
            return
        backend = self._sim_backend
        batch_get = getattr(backend, "batch_get_lvars", None) if backend else None
        if batch_get is not None:
            try:
                batch_get(names)
            except Exception:
                pass

    def _poll_leds(self) -> None:
        if not self._lvars:
            return

        now = time.monotonic()
        for board_id, runtime in self._runtimes.items():
            if board_id not in self._serial_ports or not runtime.led_mappings:
                continue
            if runtime.disco_active:
                continue
            if runtime.module_name == "PED-ECAM-SW" and self._ecam_startup_active(
                runtime, now
            ):
                continue
            if runtime.module_name == "ATC-TCAS":
                continue
            if runtime.module_name == "CPT-DOOR":
                continue
            if not _rmp_outputs_active(runtime, now):
                continue

            if _is_rmp_module(runtime.module_name):
                if not self._rmp_board_needs_live_sync(board_id, runtime, now):
                    total = len(runtime.led_mappings)
                    runtime.led_cursor = (runtime.led_cursor + self._leds_per_tick) % total
                    continue

            total = len(runtime.led_mappings)

            # WXR Backlight ausschließlich über _poll_wxr_backlight / _wxr_sync_backlight
            if runtime.module_name == "PED-WXR":
                runtime.led_cursor = (runtime.led_cursor + self._leds_per_tick) % total
                continue

            if _is_acp_module(runtime.module_name):
                self._acp_sync_annu_leds(board_id, runtime)
                continue

            if runtime.module_name == "PED-ECAM-SW":
                wasm_ready = self._ecam_wasm_leds_ready()
                if wasm_ready:
                    self._prefetch_ecam_output_lvars(runtime)
                changed = False
                for bit, mapping in runtime.led_mappings:
                    if bit >= 14:
                        continue
                    hold_until = runtime.ecam_led_hold_until.get(bit, 0.0)
                    if now < hold_until:
                        new_val = 1
                    elif wasm_ready:
                        output_value = _resolve_output_value(
                            mapping, self._lvars, None, fast=True
                        )
                        new_val = 1 if output_value else 0
                    else:
                        continue
                    if runtime.led_bit_state.get(bit) != new_val:
                        runtime.led_bit_state[bit] = new_val
                        changed = True
                if changed:
                    self._ecam_sync_backlight(board_id, force=True)
                continue

            if runtime.module_name == "FLOOD-LT":
                want = 1 if _tcas_ac_bus_powered(self._lvars) else 0
                needs_sr_send = any(
                    runtime.led_bit_state.get(bit, -1) != want
                    for bit, _ in runtime.led_mappings
                )
                if needs_sr_send:
                    for bit, _ in runtime.led_mappings:
                        runtime.led_bit_state[bit] = want
                    self._send_sr_mask(self._build_sr_mask(runtime), board_id)
                runtime.led_cursor = (runtime.led_cursor + self._leds_per_tick) % total
                continue

            if runtime.module_name in OHP_BRIDGE_MODULES:
                freeze_until = float(getattr(runtime, "hyd_led_freeze_until", 0.0))
                ac_on = bool(_tcas_ac_bus_powered(self._lvars))
                ac_prev = bool(getattr(runtime, "hyd_ac_power_prev", ac_on))
                ac_changed_at = float(getattr(runtime, "hyd_ac_power_changed_at", now))
                if ac_on != ac_prev:
                    ac_prev = ac_on
                    ac_changed_at = now
                    setattr(runtime, "hyd_ac_power_prev", ac_prev)
                    setattr(runtime, "hyd_ac_power_changed_at", ac_changed_at)
                    freeze_until = now + 0.25
                    setattr(runtime, "hyd_led_freeze_until", freeze_until)
                ann_raw = _ann_lt_test_active(self._lvars)
                ann_false_since = float(getattr(runtime, "hyd_ann_test_false_since", 0.0))
                ann_mode = bool(getattr(runtime, "hyd_ann_test_mode", False))
                if ann_raw:
                    ann_mode = True
                    ann_false_since = 0.0
                else:
                    if ann_mode:
                        if ann_false_since <= 0.0:
                            ann_false_since = now
                        elif now - ann_false_since >= 0.8:
                            ann_mode = False
                            ann_false_since = 0.0
                setattr(runtime, "hyd_ann_test_false_since", ann_false_since)
                ann_test = ann_mode
                ann_prev = bool(getattr(runtime, "hyd_ann_test_mode", False))
                if ann_test != ann_prev:
                    setattr(runtime, "hyd_ann_test_mode", ann_test)
                    freeze_until = now + (0.15 if ann_test else 0.35)
                    setattr(runtime, "hyd_led_freeze_until", freeze_until)
                known_values = 0
                if not ac_on:
                    # Bei EXT PWR/AC OFF LEDs sofort aus — kein Nachblinken.
                    for bit, _mapping in runtime.led_mappings:
                        runtime.led_bit_state[bit] = 0
                    known_values = len(runtime.led_mappings)
                elif ann_test:
                    # ANN LT TEST stabil: alle gemappten LEDs dauerhaft EIN.
                    for bit, _mapping in runtime.led_mappings:
                        runtime.led_bit_state[bit] = 1
                    known_values = len(runtime.led_mappings)
                elif now >= freeze_until:
                    for bit, mapping in runtime.led_mappings:
                        # Hyd-Leds robust lesen (nicht nur fast-path), da Push-Names
                        # je nach Firmware/Session verzögert ankommen können.
                        output_value = _resolve_output_value(
                            mapping, self._lvars, None, fast=False
                        )
                        if output_value is None:
                            continue
                        known_values += 1
                        new_val = 1 if output_value else 0
                        if runtime.led_bit_state.get(bit) != new_val:
                            runtime.led_bit_state[bit] = new_val
                min_known_required = max(8, int(len(runtime.led_mappings) * 0.5))
                if known_values == 0 and not ann_test and now >= freeze_until:
                    # Falls noch keine LED-LVars im Cache sind, gezielt nachziehen.
                    self._ensure_board_output_lvars_subscribed(board_id)
                    dbg_key = f"hyd-led-none:{board_id}"
                    last_dbg = self._unmapped_log_at.get(dbg_key, 0.0)
                    if now - last_dbg >= 5.0:
                        self._unmapped_log_at[dbg_key] = now
                        self.log_message.emit(
                            f"{runtime.module_name}: LED-LVars liefern aktuell keine Werte (known=0) — Subscription/Prefix wird erneut geprüft.",
                            "warn",
                        )
                # Bei zu wenigen validen LED-Werten keine SR-Maske neu treiben,
                # sonst flackert das komplette Panel bei kurzen Push-Lücken.
                if not ann_test and known_values < min_known_required:
                    runtime.led_cursor = (runtime.led_cursor + self._leds_per_tick) % total
                    continue

                prev_mask = int(runtime.sr_mask)
                mask = 0
                for bit, value in runtime.led_bit_state.items():
                    if 0 <= int(bit) < 32 and value:
                        mask |= 1 << int(bit)
                mask &= 0xFFFFFFFF
                if mask != prev_mask:
                    candidate_mask = int(getattr(runtime, "hyd_sr_candidate_mask", prev_mask))
                    candidate_since = float(getattr(runtime, "hyd_sr_candidate_since", now))
                    if mask != candidate_mask:
                        setattr(runtime, "hyd_sr_candidate_mask", mask)
                        setattr(runtime, "hyd_sr_candidate_since", now)
                    elif now - candidate_since >= 0.12:
                        runtime.sr_mask = mask
                        self._send_sr_mask(mask, board_id)
                        setattr(runtime, "hyd_sr_candidate_mask", mask)
                        setattr(runtime, "hyd_sr_candidate_since", now)
                        dbg_key = f"hyd-led-mask:{board_id}"
                        last_dbg = self._unmapped_log_at.get(dbg_key, 0.0)
                        if now - last_dbg >= 2.0:
                            self._unmapped_log_at[dbg_key] = now
                            self.log_message.emit(
                                f"{runtime.module_name} LED Sync: known={known_values}, sr=0x{mask:08X}",
                                "info",
                            )
                else:
                    setattr(runtime, "hyd_sr_candidate_mask", mask)
                    setattr(runtime, "hyd_sr_candidate_since", now)
                runtime.led_cursor = (runtime.led_cursor + self._leds_per_tick) % total
                continue

            if _is_rmp_module(runtime.module_name) and self._lvars:
                self._rmp_sync_hw_annunciators(board_id, runtime)
                changed = False
                channel_hold = now < runtime.rmp_channel_led_hold_until
                if runtime.rmp_pending_channel_bit is not None:
                    self._rmp_reconcile_pending_channel_leds(board_id, runtime)
                    channel_hold = True
                for bit, mapping in runtime.led_mappings:
                    if not runtime.rmp_leds_synced:
                        runtime.rmp_leds_synced = True
                    if bit in RMP_BLT_SR_BITS:
                        continue
                    if channel_hold and _rmp_is_channel_led_mapping(mapping):
                        continue
                    new_val = self._rmp_resolve_led_bit(runtime, bit, mapping)
                    if new_val is None:
                        continue
                    if runtime.led_bit_state.get(bit) != new_val:
                        runtime.led_bit_state[bit] = new_val
                        changed = True
                if changed:
                    self._rmp_ensure_blt_for_annunciators(board_id, runtime)
                    self._send_rmp_sr(board_id)
                runtime.led_cursor = (runtime.led_cursor + self._leds_per_tick) % total
                continue

            changed = False
            for offset in range(min(self._leds_per_tick, total)):
                bit, mapping = runtime.led_mappings[
                    (runtime.led_cursor + offset) % total
                ]
                output_value = _resolve_output_value(mapping, self._lvars, None, fast=True)
                new_val = 1 if output_value else 0
                if runtime.led_bit_state.get(bit) != new_val:
                    runtime.led_bit_state[bit] = new_val
                    changed = True

            runtime.led_cursor = (runtime.led_cursor + self._leds_per_tick) % total
            if changed:
                self._send_sr_mask(self._build_sr_mask(runtime), board_id)

    def _emit_direct_button(self, board_id: str, device_name: str, pressed: bool) -> None:
        runtime = self._runtimes.get(board_id)
        if runtime and runtime.module_name in PEDESTAL_CROSSTALK_PANELS:
            self._note_pedestal_crosstalk_activity(board_id)
        import json

        payload = json.dumps(
            {"device": device_name, "state": 1 if pressed else 0},
            separators=(",", ":"),
        )
        self._handle_input_line(payload, board_id)

    def _on_maq_atc_board_ready(self, board_id: str, line: str) -> None:
        runtime = self._runtimes.get(board_id)
        if not runtime or board_id not in self._serial_ports:
            return
        if runtime.hardware_ready and runtime.tcas_maq_mode:
            return

        panel_name = parse_ident_panel(line) or "ATC-TCAS"
        if panel_name != runtime.module_name:
            self.log_message.emit(
                f"Falscher COM-Port: erwartet „{runtime.module_name}“, "
                f"Firmware meldet „{panel_name}“. Bitte COM-Port neu zuweisen.",
                "error",
            )
            self._disconnect_serial(board_id, "Falsches Panel auf COM-Port")
            return

        fw_label = parse_maq_atc_firmware_label(line)
        runtime.tcas_maq_mode = True
        runtime.ecam_feltypaede_mode = True
        runtime.ecam_firmware_version = f"MAQ {fw_label}"
        runtime.hardware_ready = True
        runtime.splash_cleared = True
        runtime.disco_active = False
        runtime.led_bit_state.clear()
        runtime.sr_mask = 0
        self.log_message.emit(
            f"{runtime.module_name}: MAQ-Firmware bereit (v{fw_label}) — "
            "LED1/DSP/STATE-Protokoll aktiv.",
            "ok",
        )
        self._warn_unexpected_panel_firmware(board_id, runtime.module_name, fw_label)
        self._sync_maq_atc_outputs(board_id, force=True, online=True)

    def _resolve_maq_atc_display(
        self, runtime: BoardRuntime, *, max_age: float = 0.05
    ) -> tuple[str, int, str]:
        if not self._lvars:
            return ("", 4, "")
        clr = self._lvars.get_fast("L:XPNDR_clr", max_age=max_age)
        if clr is not None and float(clr) > 0:
            pos = int(self._lvars.get_fast("L:XPNDR_pos", max_age=max_age) or 0)
            temp = int(self._lvars.get_fast("L:XPNDR_temp", max_age=max_age) or 0)
            code = f"{temp:04d}"[-4:]
            if pos <= 0:
                return ("", 0, "")
            if pos >= 4:
                return (code, 4, code)
            return ("", pos, code[:pos])
        freq = _read_tcas_squawk(self._lvars, self._simvars, max_age)
        if freq is not None and freq != 8000:
            code = f"{freq:04d}"[-4:]
            runtime.tcas_squawk_cache = int(freq)
            return (code, 4, code)
        if freq == 8000:
            runtime.tcas_squawk_cache = None
            return ("", 4, "")
        if runtime.tcas_squawk_cache is not None:
            code = f"{runtime.tcas_squawk_cache:04d}"[-4:]
            return (code, 4, code)
        return ("", 4, "")

    def _sync_maq_atc_outputs(
        self,
        board_id: str,
        *,
        force: bool = False,
        online: bool | None = None,
    ) -> None:
        runtime = self._runtimes.get(board_id)
        port = self._serial_ports.get(board_id)
        if not runtime or not port or not runtime.tcas_maq_mode:
            return

        bl = runtime.last_output_values.get("Backlight_Brt")
        if bl is None and self._lvars:
            bl = _resolve_tcas_integral_backlight(self._lvars, self._simvars)
            runtime.last_output_values["Backlight_Brt"] = bl
        bl = int(bl or 0)

        atc_fail = runtime.last_output_values.get("LED_ATC_FAIL")
        if atc_fail is None and self._lvars:
            atc_fail = _resolve_tcas_atc_fail(self._lvars)
            runtime.last_output_values["LED_ATC_FAIL"] = atc_fail
        atc_fail = bool(atc_fail)

        pct = (
            _tcas_integral_lighting_percent(self._lvars, self._simvars)
            if self._lvars
            else 0.0
        )
        pos_mask = 0
        if self._lvars:
            from app.services.tcas_lvars import tcas_rotary_led_mask

            pos_mask = tcas_rotary_led_mask(self._lvars, max_age=0.2)
        bl_mask = _tcas_backlight_sr_mask(bl, pct)
        if bl >= 20 or _tcas_backlight_is_on(pct):
            led1 = 0xFF
        else:
            led1 = pos_mask | bl_mask
        runtime.tcas_sr_mask_sent = led1
        for bit in range(8):
            runtime.led_bit_state[bit] = 1 if (led1 >> bit) & 1 else 0

        dsp1, dsp2, dsp3 = self._resolve_maq_atc_display(runtime, max_age=0.0)
        msfs_online = online
        if msfs_online is None:
            msfs_online = True

        payload = build_maq_atc_command(
            led1=led1,
            atc_fail=atc_fail,
            bl=bl,
            dsp1=dsp1,
            dsp2=dsp2,
            dsp3=dsp3,
            online=msfs_online,
        )
        if not force and payload == runtime.maq_atc_last_cmd:
            return
        runtime.maq_atc_last_cmd = payload
        try:
            port.write(payload.encode("utf-8"))
        except (serial.SerialException, OSError):
            pass

    def _cpt_door_hold_backlight_on(self, board_id: str, *, force: bool = False) -> None:
        """SR + PWM an bis Fenix Captain INTEG/FLOOD MAIN geliefert wird."""
        runtime = self._runtimes.get(board_id)
        port = self._serial_ports.get(board_id)
        if not runtime or not port or runtime.module_name != "CPT-DOOR":
            return
        pwm = TCAS_BACKLIGHT_HOLD_PWM
        hw_bl = _cpt_door_hw_bl_pwm(pwm)
        if not force and runtime.cpt_door_bl_pwm_sent == hw_bl:
            return
        led1 = cpt_door_bl_all_panels_mask()
        payload = build_cpt_door_command(led1=led1, led2=0, bl=hw_bl)
        runtime.cpt_door_bl_pwm_sent = hw_bl
        runtime.maq_atc_last_cmd = payload.strip()
        runtime.last_output_values["Backlight_Brt"] = pwm
        try:
            port.write(payload.encode("utf-8"))
            self._cpt_door_serial_at = time.monotonic()
        except (serial.SerialException, OSError):
            pass
        if not runtime.cpt_door_bl_hold_logged:
            runtime.cpt_door_bl_hold_logged = True
            swap_note = ""
            if CPT_DOOR_SWAP_FLOOD_LR or CPT_DOOR_SWAP_BL_SR_LR:
                swap_note = " (Flachband L/R-Korrektur aktiv)"
            self.log_message.emit(
                f"[CPT-DOOR-BL] hold PWM {pwm} — warte auf INTEG/Flood-Poti"
                f"{swap_note}.",
                "info",
            )

    def _on_cpt_door_board_ready(self, board_id: str, line: str) -> None:
        runtime = self._runtimes.get(board_id)
        if not runtime or board_id not in self._serial_ports:
            return
        if runtime.hardware_ready:
            return
        fw_label = parse_cpt_door_firmware_label(line)
        hardware_sn = self._publish_hardware_identity(board_id, line, "CPT-DOOR")
        runtime.hardware_ready = True
        runtime.splash_cleared = True
        runtime.disco_active = False
        runtime.feltypaede_idle_learned = False
        runtime.feltypaede_input_state = 0
        runtime.cpt_door_lighting_seen = False
        runtime.cpt_door_lighting_confirmed = False
        runtime.cpt_door_ped_live = False
        runtime.cpt_door_bl_hold_started_at = 0.0
        runtime.cpt_door_bl_hold_logged = False
        runtime.cpt_door_bl_pwm_sent = -1
        runtime.cpt_door_last_light_pct = -1.0
        runtime.cpt_door_last_led1_sent = -1
        runtime.last_output_values.clear()
        runtime.maq_atc_last_cmd = ""
        self.log_message.emit(
            f"{runtime.module_name}: CPT_DOOR-Firmware bereit (v{fw_label}) — "
            "MAQ aktiv. Hub: FO → Captain → CPT-DOOR (USB). "
            "Alles ueber Flachband — Capt/FO ohne eigene BL-Anschluesse. "
            "Potis A0/A1/A2 + Backlight SR/PWM muessen auf Ribbon-Steckern durch. "
            "IN1:0-5=Tuer-Schalter, LED1=SR-Bits (5916 am Door, steuert auch Capt/FO ueber Flachband), BL=PWM Pin9."
            + (f" SN {hardware_sn}." if hardware_sn else "."),
            "ok",
        )
        runtime.cpt_door_bl_hold_started_at = time.monotonic()
        self._cpt_door_hold_backlight_on(board_id, force=True)
        # Kein LED1=0xFF-Burst mehr beim Connect — blockierte RMP/ACP kurz nachdem
        # Door nachträglich attached (User: RMP hängt bei 122.x → Bridge tot).
        self._sync_virtual_flood_lt_active()

    def _publish_hardware_identity(self, board_id: str, line: str, panel: str) -> str:
        board = next((b for b in self._boards if b.id == board_id), None)
        if board is None or not board.serial_port:
            return ""
        hardware_sn = parse_hardware_serial_line(line)
        set_live_port_identity(
            board.serial_port,
            panel,
            hardware_sn=hardware_sn,
        )
        if hardware_sn:
            prev = normalize_hardware_serial(board.module_serial)
            board.module_serial = hardware_sn
            if prev != hardware_sn:
                self.module_serial_changed.emit(board_id, hardware_sn)
        return hardware_sn

    def _on_rmp_maq_board_ready(self, board_id: str, line: str) -> None:
        from app.services.maq_ident import parse_maq_ident_line

        runtime = self._runtimes.get(board_id)
        if not runtime or board_id not in self._serial_ports:
            return
        ident = parse_maq_ident_line(line)
        is_maq_fw = bool(ident.is_maq) if ident else is_rmp_maq_ident_line(line)
        if runtime.hardware_ready:
            fw_label = parse_rmp_firmware_label(line)
            if fw_label:
                runtime.rmp_firmware_version = fw_label
            runtime.rmp_ident_wait_since = 0.0
            family_ready = (ident.firmware_family if ident else "") or ""
            if is_maq_fw or family_ready in {"feltypaede", "maq"} or bool(fw_label):
                runtime.rmp_maq_mode = True
            if runtime.rmp_power_on is not False:
                runtime.rmp_power_on = True
            if _rmp_outputs_active(runtime, time.monotonic()):
                self._rmp_send_host_online(board_id, online=True)
                runtime.rmp_leds_synced = True
                if not runtime.rmp_backlight_init_done:
                    self._rmp_init_backlight(board_id)
                elif runtime.rmp_lighting_confirmed:
                    self._rmp_sync_backlight(board_id)
                if self._lvars:
                    self._refresh_all_leds(board_id, force=True)
            return
        panel = (ident.panel if ident else None) or parse_ident_panel(line) or "RMP"
        # WICHTIG: NICHT hart gegen "RMP" vergleichen -- das schlug fuer die
        # First-Officer-RMP (meldet sich als "RMP-FO") IMMER fehl und trennte
        # das Board sofort wieder ("Falscher COM-Port"), sobald dessen IDENT
        # hier (dank Fix in is_rmp_ident_line oben) ueberhaupt erst ankam.
        # panel_matches_board_module() kennt die RMP/RMP-FO- (und ACP/ACP-FO-)
        # Kompatibilitaet bereits korrekt.
        if not panel_matches_board_module(panel, runtime.module_name):
            self.log_message.emit(
                f"Falscher COM-Port: erwartet „{runtime.module_name}“, Firmware meldet „{panel}“.",
                "error",
            )
            self._disconnect_serial(board_id, "Falsches Panel auf COM-Port")
            return
        if not _is_rmp_module(runtime.module_name):
            self.log_message.emit(
                f"{runtime.module_name}: Firmware meldet RMP — "
                "Tab PCBs → Aktualisieren (Port-Zuordnung).",
                "error",
            )
            self._disconnect_serial(board_id, "Falsches Panel auf COM-Port")
            return
        fw_label = parse_rmp_firmware_label(line)
        runtime.rmp_firmware_version = fw_label
        # runtime.module_name statt hart "RMP" -- fuer die First-Officer-RMP
        # (module_name == "RMP-FO") soll die Live-Port-Identitaet auch als
        # "RMP-FO" getaggt werden, nicht faelschlich als Captain-RMP.
        hardware_sn = self._publish_hardware_identity(board_id, line, runtime.module_name)
        # Feltypaede-Desktop (v1.8) spricht dasselbe DSP/STATE/IN1-Protokoll wie
        # MAQ. Ohne rmp_maq_mode=True entfallen Display-Poll + Boot-Resync →
        # MAX7219 bleibt nach dem 5s-Starttext leer (Encoder wirken tot).
        family = (ident.firmware_family if ident else "") or ""
        runtime.rmp_maq_mode = bool(
            is_maq_fw or family in {"feltypaede", "maq"} or bool(fw_label)
        )
        runtime.rmp_ident_wait_since = 0.0
        runtime.hardware_ready = True
        runtime.splash_cleared = True
        runtime.disco_active = False
        runtime.rmp_input_state = 0
        runtime.rmp_inputs_initialized = False
        runtime.rmp_leds_synced = False
        runtime.led_bit_state.clear()
        for bit, _ in runtime.led_mappings:
            runtime.led_bit_state[bit] = 0
        runtime.sr_mask = 0
        runtime.last_output_values.clear()
        self._send_rmp_ils_mls(board_id, False, False)
        self._send_rmp_sr(board_id)
        runtime.rmp_backlight_init_done = False
        runtime.rmp_bl_pwm_sent = -1
        runtime.rmp_blt_sr_enabled = False
        runtime.rmp_lighting_confirmed = False
        runtime.rmp_lighting_seen = False
        now_ready = time.monotonic()
        runtime.input_suppress_until = now_ready + RMP_INPUT_GRACE_SEC
        runtime.rmp_mode_button_suppress_until = now_ready + 1.2
        runtime.button_edge_state.clear()
        runtime.button_last_at.clear()
        runtime.button_burst_at.clear()
        runtime.button_burst_suppress_until.clear()
        runtime.rmp_encoder_last_at.clear()
        runtime.rmp_encoder_last_hw_delta.clear()
        runtime.rmp_encoder_last_hw_at.clear()
        runtime.rmp_standby_last_hz = None
        runtime.rmp_encoder_burst_at.clear()
        runtime.encoder_burst_suppress_until = 0.0
        runtime.encoder_burst_warned = False
        runtime.rmp_local_hz.clear()
        runtime.rmp_encoder_edit_until = 0.0
        runtime.rmp_encoder_last_step_at = 0.0
        runtime.rmp_momentary_led.clear()
        runtime.rmp_momentary_until.clear()
        runtime.rmp_pending_channel_bit = None
        runtime.rmp_pending_channel_until = 0.0
        runtime.rmp_channel_led_hold_until = 0.0
        now_ready = time.monotonic()
        runtime.rmp_display_resync_base_at = now_ready
        runtime.rmp_display_resync_phase = 0
        runtime.rmp_display_resync_at = now_ready + RMP_BOOT_MSG_CLEAR_SEC
        runtime.rmp_display_resync_done = False
        self._rmp_send_host_online(board_id, online=True)
        seat = parse_rmp_pilot_seat(line)
        seat_label = parse_rmp_seat_label(line)
        seat, seat_label = _resolve_board_seat(runtime, seat, seat_label)
        seat_info = ""
        if seat_label:
            seat_info = f" — {seat_label}"
        elif seat:
            seat_info = f" — {seat}"
        self.log_message.emit(
            (
                f"{runtime.module_name}: MAQ-Firmware bereit (v{fw_label}{seat_info}) — "
                "IN1/IN2/RT1/RT2-Protokoll aktiv"
                if is_maq_fw
                else f"{runtime.module_name}: Desktop-Firmware erkannt "
                f"(v{fw_label or '?'}{seat_info}) — Text-Protokoll aktiv "
                "(Display-Poll/Resync an)."
            )
            + (f", SN {hardware_sn}" if hardware_sn else "")
            + ".",
            "ok",
        )
        if not is_maq_fw and fw_label:
            self._warn_unexpected_panel_firmware(board_id, "RMP", fw_label)
        if seat or seat_label:
            self.board_seat_changed.emit(board_id, seat or "CPT", seat_label)
        rmp_online = [
            rt.module_name
            for bid, rt in self._runtimes.items()
            if _is_rmp_module(rt.module_name) and bid in self._serial_ports
        ]
        if rmp_online:
            self._ensure_mobiflight_ohp_rmp_disabled()
        if len(rmp_online) >= 2:
            info_key = "rmp:dual:split"
            if time.monotonic() - self._unmapped_log_at.get(info_key, 0.0) >= 60.0:
                self._unmapped_log_at[info_key] = time.monotonic()
                self.log_message.emit(
                    "RMP: Captain (RMP1) und FO (RMP2) laufen beide — strikt getrennt "
                    "(keine Kreuz-LVars).",
                    "ok",
                )
        if runtime.rmp_power_on is not False:
            runtime.rmp_power_on = True
        runtime.rmp_leds_synced = True
        self._ensure_board_output_lvars_subscribed(board_id)
        if self._pedestal_ac_powered():
            self._rmp_init_backlight(board_id)
            self._rmp_ensure_max7219_brightness(board_id)
            self._rmp_subscribe_encoder_lvars()
            if self._lvars:
                runtime.last_display_text.clear()
                self._refresh_all_leds(board_id, force=True)
                self._flush_pwm_outputs(board_id)
                self._rmp_refresh_annunciator_leds(board_id, force=True)
        else:
            self._pedestal_ac_power_off(board_id)

    def _poll_rmp_display_resync(self, now: float) -> None:
        """Nach VER-Boottext (FRM/PCb, 5 s) Frequenzen erneut — sonst bleibt MAX7219 leer."""
        if not self._lvars:
            return
        for board_id in self._rmp_board_ids():
            runtime = self._runtimes.get(board_id)
            if (
                not runtime
                or not runtime.hardware_ready
                or runtime.rmp_display_resync_base_at <= 0.0
            ):
                continue
            phase = int(runtime.rmp_display_resync_phase)
            if phase >= len(RMP_BOOT_RESYNC_DELAYS):
                runtime.rmp_display_resync_done = True
                continue
            due_at = runtime.rmp_display_resync_base_at + RMP_BOOT_RESYNC_DELAYS[phase]
            if now < due_at:
                continue
            runtime.rmp_display_resync_phase = phase + 1
            if phase + 1 >= len(RMP_BOOT_RESYNC_DELAYS):
                runtime.rmp_display_resync_done = True
            if self._rmp_standby_local_active(runtime):
                self._rmp_send_host_online(board_id, online=True)
                self._rmp_ensure_max7219_brightness(board_id, force=True)
                self._rmp_flush_optimistic_standby_display(board_id, runtime)
                self._rmp_refresh_display_module(board_id, 0, force=True)
            else:
                self._rmp_send_host_online(board_id, online=True)
                self._rmp_ensure_max7219_brightness(board_id, force=True)
                for mod, _ in runtime.display_mappings:
                    self._rmp_refresh_display_module(board_id, mod, force=True)
            self._rmp_refresh_annunciator_leds(board_id, force=True)
            if phase + 1 >= len(RMP_BOOT_RESYNC_DELAYS):
                self.log_message.emit(
                    f"{runtime.module_name}: Frequenzanzeige nach Firmware-Starttext neu gesendet.",
                    "ok",
                )

    def _rmp_process_on_switch(self, board_id: str, mask: int, now: float) -> None:
        """ON/OFF-Schalter — immer verarbeiten (auch bei ausgeschaltetem RMP)."""
        runtime = self._runtimes.get(board_id)
        if not runtime:
            return
        raw_on = bool((mask >> RMP_ON_SWITCH_BIT) & 1)
        switch_on = rmp_on_switch_is_on(raw_on)
        mapping = runtime.input_index.get("IS-Keys:13")

        if not runtime.rmp_inputs_initialized:
            runtime.rmp_goodbye_until = 0.0
            runtime.rmp_leds_synced = True
            if switch_on:
                runtime.rmp_power_on = True
                if not runtime.hardware_ready:
                    self._wake_panel_hardware(board_id)
                elif self._lvars and mapping:
                    self._rmp_send_mf_action(mapping.action_on)
            return

        prev_raw = bool((runtime.rmp_input_state >> RMP_ON_SWITCH_BIT) & 1)
        if raw_on == prev_raw:
            return
        last_at = runtime.feltypaede_bit_last_at.get(RMP_ON_SWITCH_BIT, 0.0)
        if now - last_at < FELTYPAEDE_BIT_DEBOUNCE_SEC:
            return
        runtime.feltypaede_bit_last_at[RMP_ON_SWITCH_BIT] = now

        if not switch_on and now < runtime.rmp_power_off_suppress_until:
            return

        if mapping is None:
            return

        if switch_on:
            runtime.rmp_power_on = True
            runtime.rmp_goodbye_until = 0.0
            runtime.rmp_leds_synced = True
            self._rmp_send_host_online(board_id, online=True)
            self._wake_panel_hardware(board_id)
            action = mapping.action_on
        else:
            runtime.rmp_power_on = False
            runtime.rmp_leds_synced = False
            runtime.rmp_momentary_led.clear()
            self._show_goodbye(board_id)
            action = mapping.action_off

        if self._rmp_send_mf_action(action):
            runtime.rmp_power_sim_sync_suppress_until = now + 0.65
            self._log_sim_ok(runtime, mapping.name)
        else:
            self.log_message.emit(
                f"{runtime.module_name}: Sim fehlgeschlagen: {mapping.name} — MSFS/WASM verbunden?",
                "warn",
            )

    def _rmp_board_for_power_lvar(self, lvar_key: str) -> tuple[str, BoardRuntime] | None:
        key = _normalize_subscribe_key(lvar_key).upper()
        for board_id in self._rmp_board_ids():
            runtime = self._runtimes.get(board_id)
            if not runtime:
                continue
            profile = self._rmp_profile_for_runtime(runtime)
            if profile is None:
                continue
            norm_power = _normalize_subscribe_key(profile.power_lvar).upper()
            if norm_power == key or norm_power.replace("L:", "") == key.replace("L:", ""):
                return board_id, runtime
        return None

    def _rmp_sync_power_from_sim(self, lvar_key: str, value: float) -> None:
        """Sim RMP ON/OFF (L:S_PED_RMP*_POWER) → Hardware ein/aus."""
        now = time.monotonic()
        match = self._rmp_board_for_power_lvar(lvar_key)
        if match is None:
            return
        board_id, runtime = match
        if now < float(getattr(runtime, "rmp_power_sim_sync_suppress_until", 0.0) or 0.0):
            return
        if board_id not in self._serial_ports:
            return
        sim_on = float(value) <= 0.5
        hw_on = runtime.rmp_power_on is not False
        if sim_on and not hw_on:
            runtime.rmp_power_on = True
            runtime.rmp_goodbye_until = 0.0
            runtime.rmp_leds_synced = True
            self._rmp_send_host_online(board_id, online=True)
            self._wake_panel_hardware(board_id)
            self.log_message.emit(
                f"{runtime.module_name}: Sim ON → Panel eingeschaltet.",
                "ok",
            )
        elif not sim_on and hw_on:
            runtime.rmp_power_on = False
            runtime.rmp_leds_synced = False
            self._power_off_panel_hardware(board_id)
            self.log_message.emit(
                f"{runtime.module_name}: Sim OFF → Panel ausgeschaltet.",
                "ok",
            )

    def _rmp_force_outputs_off(self, board_id: str) -> None:
        self._rmp_apply_hardware_dark(board_id, clear_displays=True)

    def _rmp_subscribe_encoder_lvars(self) -> None:
        """E_PED_RMP* bei WASM registrieren — sonst bleibt Encoder-Zähler bei 0."""
        from app.services.wasm_interface_service import WasmInterfaceService

        names = sorted(rmp_encoder_lvar_names())
        if not names:
            return
        live = set(names)
        iface = WasmInterfaceService.instance()
        if iface.is_connected:
            iface.subscribe_lvars(names, live_names=live)
        backend = self._sim_backend
        if backend is not None and hasattr(backend, "subscribe_lvars"):
            try:
                backend.subscribe_lvars(names, live_names=live)
            except TypeError:
                backend.subscribe_lvars(names)

    def _handle_rmp_maq_status_line(self, board_id: str, line: str) -> None:
        runtime = self._runtimes.get(board_id)
        if not runtime or not _is_rmp_module(runtime.module_name):
            return
        if not runtime.hardware_ready:
            if is_rmp_ident_line(line):
                runtime.rmp_ident_wait_since = 0.0
                self._on_rmp_maq_board_ready(board_id, line)
                return
            now = time.monotonic()
            if runtime.rmp_ident_wait_since <= 0.0:
                runtime.rmp_ident_wait_since = now
            self._rmp_request_ident(board_id)
            waited = now - runtime.rmp_ident_wait_since
            # IDENT bleibt aus, aber IN1/IN2 kommen — sonst sind Tasten/Encoder
            # für immer tot (kein HW <<<, kein Sim >>>).
            if (
                waited > 2.5
                and is_rmp_maq_status_line(line)
                and parse_rmp_input_mask(line) is not None
            ):
                warn_key = f"rmp-ident-fallback:{board_id}"
                if now - self._unmapped_log_at.get(warn_key, 0.0) >= 8.0:
                    self._unmapped_log_at[warn_key] = now
                    self.log_message.emit(
                        f"{runtime.module_name}: IDENT fehlt — Status akzeptiert "
                        "(Tasten/Encoder aktiv; bitte RMP neu flashen wenn Displays leer).",
                        "warn",
                    )
                runtime.rmp_ident_wait_since = 0.0
                runtime.hardware_ready = True
                runtime.rmp_maq_mode = True
                runtime.rmp_power_on = True
                runtime.splash_cleared = True
                runtime.input_suppress_until = now + 0.05
                self._rmp_subscribe_encoder_lvars()
                # Fall through — Statuszeile sofort verarbeiten.
            else:
                if waited > 2.5:
                    warn_key = f"rmp-ident-wait:{board_id}"
                    if now - self._unmapped_log_at.get(warn_key, 0.0) >= 8.0:
                        self._unmapped_log_at[warn_key] = now
                        self.log_message.emit(
                            "RMP: Warte auf IDENT (Desktop-Firmware v1.7) — "
                            "falls dauerhaft: Tab „Firmware Flashen“ → RMP neu flashen.",
                            "warn",
                        )
                return
        if not runtime.feltypaede_status_seen:
            runtime.feltypaede_status_seen = True
            self.log_message.emit(
                f"{runtime.module_name}: Status empfangen — Tasten/Encoder aktiv.",
                "ok",
            )

        # Diagnose nur bei geänderter Statuszeile — idle IN1/IN2/RT spammt sonst alle 2s.
        preview = line if len(line) <= 160 else line[:157] + "…"
        if preview != runtime.rmp_last_status_line:
            runtime.rmp_last_status_line = preview
            self.log_message.emit(
                f"{runtime.module_name} RAW: {preview}",
                "info",
            )

        mask = parse_rmp_input_mask(line)
        if mask is not None:
            now = time.monotonic()
            self._rmp_process_on_switch(board_id, mask, now)

            if not runtime.rmp_inputs_initialized:
                runtime.rmp_inputs_initialized = True
                runtime.rmp_input_state = mask
            elif _rmp_inputs_active(runtime, now):
                changed = runtime.rmp_input_state ^ mask
                for bit, hw_name in RMP_BIT_TO_HARDWARE.items():
                    if bit == RMP_ON_SWITCH_BIT:
                        continue
                    if not ((changed >> bit) & 1):
                        continue
                    pressed = bool((mask >> bit) & 1)
                    last_at = runtime.feltypaede_bit_last_at.get(bit, 0.0)
                    debounce = (
                        RMP_MODE_BUTTON_DEBOUNCE_SEC
                        if bit in RMP_MODE_BUTTON_BITS
                        else RMP_BUTTON_DEBOUNCE_SEC
                    )
                    if now < runtime.rmp_mode_button_suppress_until and bit in RMP_MODE_BUTTON_BITS:
                        continue
                    if now - last_at < debounce:
                        continue
                    runtime.feltypaede_bit_last_at[bit] = now
                    mapping = runtime.input_index.get(hw_name)
                    if mapping is None:
                        continue
                    try:
                        self._rmp_execute_button(
                            board_id, runtime, mapping, pressed=pressed
                        )
                        self._note_rmp_panel_activity(board_id)
                        self._note_rmp_hw_activity(board_id)
                    except Exception as exc:
                        self.log_message.emit(
                            f"{runtime.module_name}: Taste {mapping.name}: {exc}",
                            "error",
                        )
                runtime.rmp_input_state = mask
            elif mask != runtime.rmp_input_state:
                runtime.rmp_input_state = mask

        if not _rmp_inputs_active(runtime, time.monotonic()):
            return

        enc_deltas = coalesce_rmp_encoder_deltas(parse_rmp_encoder_deltas(line))
        enc_now = time.monotonic()
        enc_deltas = self._rmp_filter_encoder_crosstalk(
            board_id, runtime, enc_deltas, enc_now
        )
        enc_deltas = {
            hw: self._rmp_filter_encoder_bounce(runtime, hw, int(d), enc_now)
            for hw, d in enc_deltas.items()
        }
        enc_deltas = {k: v for k, v in enc_deltas.items() if v}
        if enc_deltas:
            runtime.rmp_encoder_burst_at.append(enc_now)
        if self._rmp_encoder_burst_blocks(runtime, enc_now):
            runtime.rmp_encoder_pending.clear()
            self._rmp_flush_pending_encoders(board_id, runtime, enc_now)
            return
        if not enc_deltas:
            self._rmp_flush_pending_encoders(board_id, runtime, enc_now)
            return
        nonzero = {k: v for k, v in enc_deltas.items() if v}
        if nonzero:
            diag_key = f"{board_id}:enc:hw"
            if enc_now - self._unmapped_log_at.get(diag_key, 0.0) >= 2.0:
                self._unmapped_log_at[diag_key] = enc_now
                self.log_message.emit(
                    f"{runtime.module_name}: Encoder HW {nonzero}",
                    "info",
                )

        if not self._rmp_wasm_connected():
            warn_key = f"{board_id}:enc:offline"
            if enc_now - self._unmapped_log_at.get(warn_key, 0.0) >= 8.0:
                self._unmapped_log_at[warn_key] = enc_now
                self.log_message.emit(
                    f"{runtime.module_name}: Dual-Encoder — MSFS/WASM nicht verbunden.",
                    "warn",
                )
            # Deltas parken — nicht verwerfen (Reconnect).
            for hw_name, delta in enc_deltas.items():
                if delta == 0:
                    continue
                enc_key = f"{board_id}:rmp_enc:{hw_name}"
                pending_cap = self._rmp_encoder_pending_cap(hw_name)
                pending_delta = runtime.rmp_encoder_pending.get(enc_key, 0) + delta
                if pending_delta > pending_cap:
                    pending_delta = pending_cap
                elif pending_delta < -pending_cap:
                    pending_delta = -pending_cap
                runtime.rmp_encoder_pending[enc_key] = pending_delta
            return

        self._rmp_touch_standby_hz_baseline(runtime)

        for hw_name, delta in enc_deltas.items():
            if delta == 0:
                continue
            mapping = runtime.input_index.get(hw_name)
            if not mapping:
                warn_key = f"{board_id}:enc:{hw_name}"
                if enc_now - self._unmapped_log_at.get(warn_key, 0.0) >= 8.0:
                    self._unmapped_log_at[warn_key] = enc_now
                    self.log_message.emit(
                        f"{runtime.module_name}: Kein Mapping für Encoder „{hw_name}“",
                        "warn",
                    )
                continue
            enc_key = f"{board_id}:rmp_enc:{hw_name}"
            pending_cap = self._rmp_encoder_pending_cap(hw_name)
            min_gap = (
                RMP_INNER_ENCODER_MIN_INTERVAL_SEC
                if hw_name == "Freq_SEL"
                else RMP_OUTER_ENCODER_MIN_INTERVAL_SEC
            )
            # Pending max begrenzen — Außenring max ±1 MHz pro Tick.
            pending_delta = runtime.rmp_encoder_pending.get(enc_key, 0) + delta
            if pending_delta > pending_cap:
                pending_delta = pending_cap
            elif pending_delta < -pending_cap:
                pending_delta = -pending_cap
            if (
                min_gap > 0
                and enc_now - runtime.rmp_encoder_last_at.get(enc_key, 0.0) < min_gap
            ):
                runtime.rmp_encoder_pending[enc_key] = pending_delta
                continue
            # Ein oder mehrere Detents pro MF-Befehl (Catch-up bei schnellem Drehen).
            magnitude = min(abs(pending_delta), self._rmp_encoder_step_cap(hw_name))
            step = magnitude if pending_delta > 0 else -magnitude
            remainder = pending_delta - step
            if remainder == 0:
                runtime.rmp_encoder_pending.pop(enc_key, None)
            else:
                runtime.rmp_encoder_pending[enc_key] = remainder
            delta = step
            action = mapping.action_right if delta > 0 else mapping.action_left
            if not action:
                continue
            # VHF: unter 118 nicht an MF schicken (Original-RMP stoppt dort).
            if not self._rmp_encoder_step_in_band(
                runtime, hw_name=hw_name, direction=delta
            ):
                runtime.rmp_encoder_pending.pop(enc_key, None)
                continue
            runtime.rmp_mode_button_suppress_until = enc_now + 0.04
            # Kurzes Edit-Fenster (Optimistic Display / TCAS-Resync) — blockiert ACP nicht.
            runtime.rmp_encoder_edit_until = max(
                runtime.rmp_encoder_edit_until,
                enc_now + RMP_ENCODER_EDIT_HOLD_SEC,
            )
            applied = self._rmp_apply_encoder_steps(
                board_id,
                runtime,
                action,
                abs(step),
                direction=1 if step > 0 else -1,
            )
            if applied:
                self._rmp_optimistic_encoder_display(
                    board_id, runtime, hw_name, step
                )
                self._rmp_flush_optimistic_standby_display(board_id, runtime)
                if str(hw_name).upper() in {"FREQ_XFER", "FREQ_TRANSFER", "FREQ_SWAP"}:
                    self._rmp_refresh_display_module(board_id, 0, force=True)
                runtime.rmp_encoder_last_at[enc_key] = enc_now
                runtime.rmp_encoder_fail_count.pop(enc_key, None)
                self._rmp_clear_xfer_hold(runtime)
                self._note_rmp_panel_activity(board_id)
                self._note_rmp_hw_activity(board_id)
                runtime.rmp_display_burst_until = max(
                    runtime.rmp_display_burst_until,
                    enc_now + RMP_DISPLAY_BURST_SEC,
                )
                runtime.rmp_encoder_edit_until = enc_now + RMP_ENCODER_EDIT_HOLD_SEC
                self._rmp_lock_encoder_ring(board_id, runtime, hw_name, enc_now)
                self._rmp_touch_standby_hz_baseline(runtime)
                self._log_sim_ok(
                    runtime,
                    mapping.name,
                    detail="+" if delta > 0 else "-",
                )
            else:
                if self._rmp_encoder_stale_verify_recovered(
                    runtime, hw_name, delta
                ):
                    runtime.rmp_encoder_pending.pop(enc_key, None)
                    runtime.rmp_encoder_fail_count.pop(enc_key, None)
                    runtime.rmp_local_hz.pop(RMP_STDBY_DISPLAY_MODULE, None)
                    self._rmp_refresh_display_module(
                        board_id, RMP_STDBY_DISPLAY_MODULE, force=True
                    )
                    if str(hw_name).upper() in {"FREQ_XFER", "FREQ_TRANSFER", "FREQ_SWAP"}:
                        self._rmp_refresh_display_module(board_id, 0, force=True)
                    runtime.rmp_encoder_last_at[enc_key] = enc_now
                    self._note_rmp_panel_activity(board_id)
                    self._note_rmp_hw_activity(board_id)
                    continue
                fails = int(runtime.rmp_encoder_fail_count.get(enc_key, 0)) + 1
                runtime.rmp_encoder_fail_count[enc_key] = fails
                runtime.rmp_encoder_last_at[enc_key] = enc_now
                if fails < RMP_ENCODER_MAX_FAILS:
                    cap = self._rmp_encoder_pending_cap(hw_name)
                    new_pending = runtime.rmp_encoder_pending.get(enc_key, 0) + delta
                    if new_pending > cap:
                        new_pending = cap
                    elif new_pending < -cap:
                        new_pending = -cap
                    runtime.rmp_encoder_pending[enc_key] = new_pending
                else:
                    # Endlos-Retry flutet den MF-Command-Buffer → echte Blockade.
                    runtime.rmp_encoder_pending.pop(enc_key, None)
                    runtime.rmp_encoder_fail_count.pop(enc_key, None)
                warn_key = f"{board_id}:enc:fail"
                if enc_now - self._unmapped_log_at.get(warn_key, 0.0) >= 8.0:
                    self._unmapped_log_at[warn_key] = enc_now
                    if not self._rmp_wasm_connected():
                        self.log_message.emit(
                            f"{runtime.module_name}: Encoder — MSFS/WASM nicht verbunden.",
                            "warn",
                        )
                    else:
                        self.log_message.emit(
                            f"{runtime.module_name}: Encoder — Frequenz konnte nicht an MSFS gesendet werden.",
                            "warn",
                        )

        self._rmp_flush_pending_encoders(board_id, runtime, enc_now)

    def _rmp_other_encoder_hw(self, hw_name: str) -> str:
        return "Freq_SEL-B" if hw_name == "Freq_SEL" else "Freq_SEL"

    def _rmp_lock_encoder_ring(
        self,
        board_id: str,
        runtime: BoardRuntime,
        hw_name: str,
        enc_now: float,
    ) -> None:
        """Nach einem Detent den anderen Ring kurz sperren (Crosstalk)."""
        runtime.rmp_encoder_lock_hw = hw_name
        runtime.rmp_encoder_lock_until = enc_now + RMP_ENCODER_CROSSTALK_LOCK_SEC
        other = self._rmp_other_encoder_hw(hw_name)
        runtime.rmp_encoder_pending.pop(f"{board_id}:rmp_enc:{other}", None)

    def _rmp_filter_encoder_crosstalk(
        self,
        board_id: str,
        runtime: BoardRuntime,
        enc_deltas: dict[str, int],
        enc_now: float,
    ) -> dict[str, int]:
        """Innen/Außen nicht gleichzeitig an Fenix senden."""
        if not enc_deltas:
            return enc_deltas
        filtered = {k: int(v) for k, v in enc_deltas.items() if int(v)}
        if not filtered:
            return {}

        inner = int(filtered.get("Freq_SEL", 0))
        outer = int(filtered.get("Freq_SEL-B", 0))
        # Gleicher Frame: Außen gewinnt (typischer Geister-Tick am Innenring).
        if inner and outer:
            filtered = {"Freq_SEL-B": outer}
            runtime.rmp_encoder_pending.pop(f"{board_id}:rmp_enc:Freq_SEL", None)
            diag_key = f"{board_id}:enc:xtalk-frame"
            if enc_now - self._unmapped_log_at.get(diag_key, 0.0) >= 4.0:
                self._unmapped_log_at[diag_key] = enc_now
                self.log_message.emit(
                    f"{runtime.module_name}: Encoder-Crosstalk — Innen-Tick verworfen "
                    f"(außen={outer:+d}, innen={inner:+d}).",
                    "info",
                )

        lock_hw = (runtime.rmp_encoder_lock_hw or "").strip()
        if lock_hw and enc_now < float(runtime.rmp_encoder_lock_until or 0.0):
            dropped = {
                k: v for k, v in filtered.items() if k != lock_hw
            }
            filtered = {k: v for k, v in filtered.items() if k == lock_hw}
            if dropped:
                diag_key = f"{board_id}:enc:xtalk-lock"
                if enc_now - self._unmapped_log_at.get(diag_key, 0.0) >= 4.0:
                    self._unmapped_log_at[diag_key] = enc_now
                    self.log_message.emit(
                        f"{runtime.module_name}: Encoder-Crosstalk — "
                        f"{', '.join(dropped)} gesperrt (aktiv={lock_hw}).",
                        "info",
                    )
        return filtered

    def _rmp_encoder_pending_cap(self, hw_name: str) -> int:
        return 1

    def _rmp_encoder_step_cap(self, hw_name: str) -> int:
        return (
            RMP_OUTER_ENCODER_STEP_MAX
            if hw_name == "Freq_SEL-B"
            else RMP_ENCODER_STEP_MAX
        )

    def _rmp_filter_encoder_bounce(
        self,
        runtime: BoardRuntime,
        hw_name: str,
        delta: int,
        enc_now: float,
    ) -> int:
        """Geister-Detents (RT1/RT2 flackern ±1 ohne echtes Drehen)."""
        if delta == 0 or hw_name not in {"Freq_SEL-B", "Freq_SEL"}:
            return delta
        last_delta = int(runtime.rmp_encoder_last_hw_delta.get(hw_name, 0))
        last_at = float(runtime.rmp_encoder_last_hw_at.get(hw_name, 0.0))
        window = RMP_ENCODER_BOUNCE_SUPPRESS_SEC
        if hw_name == "Freq_SEL":
            window = max(window, 0.12)
        if (
            last_delta != 0
            and delta == -last_delta
            and enc_now - last_at < window
        ):
            return 0
        runtime.rmp_encoder_last_hw_delta[hw_name] = int(delta)
        runtime.rmp_encoder_last_hw_at[hw_name] = enc_now
        return delta

    def _rmp_touch_standby_hz_baseline(self, runtime: BoardRuntime) -> None:
        profile = self._rmp_profile_for_runtime(runtime)
        if profile is None:
            return
        hz = self._rmp_read_freq_hz(profile.standby_lvar, max_age=0.0)
        if hz is not None:
            runtime.rmp_standby_last_hz = int(hz)

    def _rmp_encoder_stale_verify_recovered(
        self,
        runtime: BoardRuntime,
        hw_name: str,
        direction: int,
    ) -> bool:
        """MF meldete Fehlschlag, Fenix-STBY hat sich aber schon bewegt — kein Retry."""
        if direction == 0:
            return False
        profile = self._rmp_profile_for_runtime(runtime)
        if profile is None:
            return False
        from app.services.rmp_lvars import RMP_INNER_STEP_HZ, RMP_OUTER_STEP_HZ

        step_hz = (
            RMP_INNER_STEP_HZ if hw_name == "Freq_SEL" else RMP_OUTER_STEP_HZ
        )
        last = runtime.rmp_standby_last_hz
        sim_hz = self._rmp_read_freq_hz(profile.standby_lvar, max_age=0.0)
        if sim_hz is None or last is None:
            return False
        if hw_name == "Freq_SEL-B":
            before_mhz = int(last) // 1000
            after_mhz = int(sim_hz) // 1000
            if direction > 0:
                ok = after_mhz > before_mhz
            else:
                ok = after_mhz < before_mhz
        else:
            delta = int(sim_hz) - int(last)
            expected = int(direction) * int(step_hz)
            tol = max(25, abs(expected) // 5)
            if expected > 0:
                ok = step_hz - tol <= delta <= expected + tol
            else:
                ok = expected - tol <= delta <= -step_hz + tol
        if ok:
            runtime.rmp_standby_last_hz = int(sim_hz)
        return ok

    def _rmp_flush_pending_encoders(
        self, board_id: str, runtime: BoardRuntime, enc_now: float
    ) -> None:
        """Gesammelte Encoder-Ticks nach min_gap nachholen (auch ohne neuen RT-Frame)."""
        if not runtime.rmp_encoder_pending:
            return
        for enc_key, pending_delta in list(runtime.rmp_encoder_pending.items()):
            if pending_delta == 0:
                runtime.rmp_encoder_pending.pop(enc_key, None)
                continue
            try:
                hw_name = enc_key.split(":rmp_enc:", 1)[1]
            except IndexError:
                runtime.rmp_encoder_pending.pop(enc_key, None)
                continue
            lock_hw = (runtime.rmp_encoder_lock_hw or "").strip()
            if (
                lock_hw
                and hw_name != lock_hw
                and enc_now < float(runtime.rmp_encoder_lock_until or 0.0)
            ):
                continue
            min_gap = (
                RMP_INNER_ENCODER_MIN_INTERVAL_SEC
                if hw_name == "Freq_SEL"
                else RMP_OUTER_ENCODER_MIN_INTERVAL_SEC
            )
            if enc_now - runtime.rmp_encoder_last_at.get(enc_key, 0.0) < min_gap:
                continue
            mapping = runtime.input_index.get(hw_name)
            if not mapping:
                runtime.rmp_encoder_pending.pop(enc_key, None)
                continue
            # Catch-up: pro Tick begrenzt (Außenring immer 1 MHz).
            magnitude = min(
                abs(pending_delta), self._rmp_encoder_step_cap(hw_name)
            )
            step = magnitude if pending_delta > 0 else -magnitude
            remainder = pending_delta - step
            if remainder == 0:
                runtime.rmp_encoder_pending.pop(enc_key, None)
            else:
                runtime.rmp_encoder_pending[enc_key] = remainder
            delta = step
            action = mapping.action_right if delta > 0 else mapping.action_left
            if not action:
                continue
            if not self._rmp_encoder_step_in_band(
                runtime, hw_name=hw_name, direction=delta
            ):
                continue
            runtime.rmp_encoder_edit_until = max(
                runtime.rmp_encoder_edit_until,
                enc_now + RMP_ENCODER_EDIT_HOLD_SEC,
            )
            applied = self._rmp_apply_encoder_steps(
                board_id,
                runtime,
                action,
                abs(step),
                direction=1 if step > 0 else -1,
            )
            if applied:
                self._rmp_optimistic_encoder_display(
                    board_id, runtime, hw_name, step
                )
                self._rmp_flush_optimistic_standby_display(board_id, runtime)
                if str(hw_name).upper() in {"FREQ_XFER", "FREQ_TRANSFER", "FREQ_SWAP"}:
                    self._rmp_refresh_display_module(board_id, 0, force=True)
                runtime.rmp_encoder_last_at[enc_key] = enc_now
                runtime.rmp_encoder_fail_count.pop(enc_key, None)
                self._rmp_clear_xfer_hold(runtime)
                self._note_rmp_panel_activity(board_id)
                self._note_rmp_hw_activity(board_id)
                runtime.rmp_display_burst_until = max(
                    runtime.rmp_display_burst_until,
                    enc_now + RMP_DISPLAY_BURST_SEC,
                )
                runtime.rmp_encoder_edit_until = enc_now + RMP_ENCODER_EDIT_HOLD_SEC
                self._rmp_lock_encoder_ring(board_id, runtime, hw_name, enc_now)
                self._rmp_touch_standby_hz_baseline(runtime)
                self._log_sim_ok(
                    runtime,
                    mapping.name,
                    detail="+" if delta > 0 else "-",
                )
            else:
                if self._rmp_encoder_stale_verify_recovered(
                    runtime, hw_name, delta
                ):
                    runtime.rmp_encoder_pending.pop(enc_key, None)
                    runtime.rmp_encoder_fail_count.pop(enc_key, None)
                    runtime.rmp_local_hz.pop(RMP_STDBY_DISPLAY_MODULE, None)
                    self._rmp_refresh_display_module(
                        board_id, RMP_STDBY_DISPLAY_MODULE, force=True
                    )
                    if str(hw_name).upper() in {"FREQ_XFER", "FREQ_TRANSFER", "FREQ_SWAP"}:
                        self._rmp_refresh_display_module(board_id, 0, force=True)
                    runtime.rmp_encoder_last_at[enc_key] = enc_now
                    self._note_rmp_panel_activity(board_id)
                    self._note_rmp_hw_activity(board_id)
                    continue
                fails = int(runtime.rmp_encoder_fail_count.get(enc_key, 0)) + 1
                runtime.rmp_encoder_fail_count[enc_key] = fails
                runtime.rmp_encoder_last_at[enc_key] = enc_now
                if fails < RMP_ENCODER_MAX_FAILS:
                    runtime.rmp_encoder_pending[enc_key] = (
                        runtime.rmp_encoder_pending.get(enc_key, 0) + delta
                    )
                else:
                    runtime.rmp_encoder_pending.pop(enc_key, None)
                    runtime.rmp_encoder_fail_count.pop(enc_key, None)

    def _rmp_encoder_step_in_band(
        self,
        runtime: BoardRuntime,
        *,
        hw_name: str,
        direction: int,
    ) -> bool:
        """False am Bandende (z. B. VHF STBY schon 118.xxx, Outer weiter runter)."""
        if direction == 0 or not self._lvars:
            return True
        profile = self._rmp_profile_for_runtime(runtime)
        if profile is None:
            return True
        from app.services.rmp_lvars import (
            rmp_frequency_limits,
            rmp_normalize_freq_hz,
            rmp_step_display_value,
        )

        current = runtime.rmp_local_hz.get(RMP_STDBY_DISPLAY_MODULE)
        if current is None:
            raw = self._lvars.get_fast(profile.standby_lvar, max_age=1.0)
            current = rmp_normalize_freq_hz(raw) if raw is not None else None
        if current is None:
            return True
        min_hz, max_hz = rmp_frequency_limits(self._lvars, profile)
        # Optimistic-STBY unter VHF-Floor reparieren (sonst läuft Outer bis 108).
        cur = int(current)
        if cur < int(min_hz):
            runtime.rmp_local_hz[RMP_STDBY_DISPLAY_MODULE] = int(min_hz)
            cur = int(min_hz)
        elif cur > int(max_hz):
            runtime.rmp_local_hz[RMP_STDBY_DISPLAY_MODULE] = int(max_hz)
            cur = int(max_hz)
        next_val = rmp_step_display_value(
            cur,
            inner=(hw_name == "Freq_SEL"),
            delta_steps=1 if direction > 0 else -1,
            min_hz=min_hz,
            max_hz=max_hz,
        )
        return int(next_val) != cur

    def _rmp_any_encoder_busy(self, now: float | None = None) -> bool:
        """True nur kurz nach echtem Encoder-Detent — nie Dauerblock für ACP/TCAS."""
        stamp = time.monotonic() if now is None else float(now)
        for runtime in self._runtimes.values():
            if not _is_rmp_module(runtime.module_name):
                continue
            if stamp < float(runtime.rmp_encoder_edit_until or 0.0):
                return True
            if runtime.rmp_encoder_pending:
                return True
        return False

    def _ensure_mobiflight_ohp_rmp_disabled(self) -> None:
        """Bridge = alleiniger RMP-Writer: OHP-RMP1/2 in PED-Fenix.mcc AUS."""
        if self._rmp_mobi_guard_done:
            return
        self._rmp_mobi_guard_done = True
        try:
            from app.services.mobiflight_rmp_guard import ensure_bridge_owns_rmp

            explicit = ""
            try:
                explicit = str(
                    getattr(self._settings, "mobiflight_ped_fenix_mcc", "") or ""
                ).strip()
            except Exception:
                explicit = ""
            result = ensure_bridge_owns_rmp(mcc_path=explicit or None)
            if result.ok and result.path and not explicit:
                try:
                    self._settings.set_mobiflight_ped_fenix_mcc(result.path)
                except Exception:
                    pass
            level = "ok" if result.ok else "warn"
            if result.ok and result.changed and result.connector_running:
                level = "warn"
            self.log_message.emit(
                f"RMP-Guard: {result.message}",
                level,
            )
        except Exception as exc:
            self.log_message.emit(
                f"RMP-Guard: OHP-RMP Auto-Deaktivierung fehlgeschlagen ({exc})",
                "warn",
            )

    def _rmp_wasm_connected(self) -> bool:
        from app.services.wasm_interface_service import WasmInterfaceService

        if WasmInterfaceService.instance().is_connected:
            return True
        backend = self._sim_backend
        if backend is None:
            return False
        if getattr(backend, "wasm_lvars_ready", False):
            return True
        ping = getattr(backend, "ping", None)
        if callable(ping):
            return bool(ping())
        return bool(ping)

    def _rmp_profile_for_runtime(self, runtime: BoardRuntime):
        return get_rmp_profile(_rmp_runtime_profile_key(runtime))

    def _rmp_led_bit_for_input(self, runtime: BoardRuntime, mapping: InputMapping) -> int | None:
        name = (mapping.name or "").strip()
        if not name:
            return None
        for bit, out_mapping in runtime.led_mappings:
            if (out_mapping.name or "").strip() == name:
                return bit
        return None

    def _rmp_clears_xfer_hold(self, mapping: InputMapping) -> bool:
        """Kanal/Modus — XFR-Schutz beenden, sonst blockieren Displays/Encoder."""
        name = (mapping.name or "").upper()
        if not name.startswith("PED-RMP"):
            return False
        if "XFER" in name:
            return False
        if "-ON" in name or "POWER" in name:
            return False
        if "ENC" in name:
            return False
        return True

    def _rmp_is_channel_input(self, mapping: InputMapping) -> bool:
        name = (mapping.name or "").upper()
        if not name.startswith("PED-RMP"):
            return False
        return any(
            token in name
            for token in ("VHF", "HF1", "HF2", "-AM", "NAV", "VOR", "-ADF", "-MLS")
        )

    def _rmp_is_momentary_annunciator(self, mapping: InputMapping) -> bool:
        # ADF/ILS/MLS: LED nur aus Fenix I_PED_* — kein optimistisches An-Halten.
        return False

    def _rmp_set_momentary_annunciator_led(
        self,
        board_id: str,
        runtime: BoardRuntime,
        mapping: InputMapping,
        pressed: bool,
    ) -> None:
        """ADF/ILS/MLS — LED folgt Sim (I_PED_*), kein dauerhaftes Momentary-Hold."""
        del board_id, runtime, mapping, pressed
        return

    def _rmp_annunciator_sim_state(
        self, runtime: BoardRuntime, annunciator_key: str
    ) -> bool | None:
        if not self._lvars:
            return None
        profile = self._rmp_profile_for_runtime(runtime)
        if profile is None:
            return None
        channel = next((c for c in profile.channels if c.key == annunciator_key), None)
        if channel is None:
            return None
        from app.services.rmp_lvars import (
            rmp_active_channel_kind,
            rmp_indicator_lit,
            rmp_switch_lit,
        )

        kind = rmp_active_channel_kind(self._lvars, profile, max_age=0.35)
        if kind == "vhf" and annunciator_key in ("ADF", "ILS", "MLS"):
            return False
        if annunciator_key in ("ADF", "ILS", "MLS"):
            raw = self._lvars.get_fast(channel.indicator_lvar, max_age=0.35)
            if raw is not None:
                return rmp_indicator_lit(raw)
            return False
        raw = self._lvars.get_fast(channel.indicator_lvar, max_age=0.35)
        if raw is None:
            return None
        return rmp_indicator_lit(raw)

    def _rmp_annunciator_hw_state(
        self, runtime: BoardRuntime, annunciator_key: str
    ) -> bool:
        """Fenix I_PED_* — kein stale Momentary-Fallback."""
        sim = self._rmp_annunciator_sim_state(runtime, annunciator_key)
        if sim is not None:
            return bool(sim)
        return False

    def _rmp_channel_confirmed_by_sim(self, runtime: BoardRuntime, bit: int) -> bool:
        for led_bit, mapping in runtime.led_mappings:
            if led_bit != bit:
                continue
            output_value = _resolve_output_value(
                mapping, self._lvars, self._simvars, fast=True
            )
            lit = _rmp_sr_led_value(mapping, output_value)
            return lit == 1
        return False

    def _rmp_reconcile_pending_channel_leds(
        self, board_id: str, runtime: BoardRuntime
    ) -> bool:
        """Kanal-LED halten bis Fenix I_PED den Wechsel bestätigt."""
        pending = runtime.rmp_pending_channel_bit
        if pending is None:
            return False
        now = time.monotonic()
        if now >= runtime.rmp_pending_channel_until:
            runtime.rmp_pending_channel_bit = None
            return False
        if self._rmp_channel_confirmed_by_sim(runtime, pending):
            runtime.rmp_pending_channel_bit = None
            runtime.rmp_channel_led_hold_until = 0.0
            return False
        changed = False
        for bit, mapping in runtime.led_mappings:
            if not _rmp_is_channel_led_mapping(mapping):
                continue
            want = 1 if bit == pending else 0
            if runtime.led_bit_state.get(bit) != want:
                runtime.led_bit_state[bit] = want
                changed = True
        if changed:
            self._send_rmp_sr(board_id)
        return True

    def _rmp_standby_local_active(self, runtime: BoardRuntime) -> bool:
        return (
            runtime.rmp_local_hz.get(RMP_STDBY_DISPLAY_MODULE) is not None
            and time.monotonic() < runtime.rmp_encoder_edit_until
        )

    def _rmp_expire_standby_local(self, runtime: BoardRuntime) -> None:
        """Lokale STDBY-Vorschau nach Encoder-Pause verwerfen — Sim ist maßgeblich."""
        if runtime.rmp_local_hz.get(RMP_STDBY_DISPLAY_MODULE) is None:
            return
        if time.monotonic() <= runtime.rmp_encoder_edit_until:
            return
        runtime.rmp_local_hz.pop(RMP_STDBY_DISPLAY_MODULE, None)
        runtime.rmp_encoder_edit_until = 0.0

    def _rmp_reconcile_standby_local(
        self, runtime: BoardRuntime, sim_value: float
    ) -> None:
        """Lokale Encoder-Vorschau nur während aktivem Drehen — danach Sim-Wert."""
        from app.services.rmp_lvars import rmp_normalize_freq_hz

        module = RMP_STDBY_DISPLAY_MODULE
        self._rmp_expire_standby_local(runtime)
        local = runtime.rmp_local_hz.get(module)
        if local is None:
            return
        try:
            sim_hz = rmp_normalize_freq_hz(sim_value)
            if sim_hz is None:
                sim_hz = int(round(float(sim_value)))
        except (TypeError, ValueError):
            return
        if _rmp_standby_local_matches_sim(int(local), sim_hz):
            runtime.rmp_local_hz.pop(module, None)
            runtime.rmp_encoder_edit_until = 0.0
            return
        now = time.monotonic()
        runtime.rmp_encoder_edit_until = max(
            runtime.rmp_encoder_edit_until,
            now + 1.0,
        )

    def _rmp_optimistic_channel_leds(
        self,
        board_id: str,
        runtime: BoardRuntime,
        mapping: InputMapping,
    ) -> None:
        """Kanal-LED sofort setzen — sonst bleibt Firmware im DATA-Modus (VHF3-LED)."""
        if not self._rmp_is_channel_input(mapping):
            return
        self._rmp_clear_xfer_hold(runtime)
        runtime.rmp_local_hz.clear()
        runtime.rmp_encoder_edit_until = 0.0
        selected = self._rmp_led_bit_for_input(runtime, mapping)
        if selected is None:
            return
        changed = False
        for bit, out_mapping in runtime.led_mappings:
            if bit in RMP_BLT_SR_BITS:
                continue
            src = (out_mapping.source or "").upper()
            if "I_PED_RMP" not in src:
                continue
            out_name = (out_mapping.name or "").upper()
            if not any(
                token in out_name
                for token in ("VHF", "HF1", "HF2", "-AM", "NAV", "VOR", "ADF", "ILS", "MLS")
            ):
                continue
            new_val = 1 if bit == selected else 0
            if runtime.led_bit_state.get(bit) != new_val:
                runtime.led_bit_state[bit] = new_val
                changed = True
        if changed:
            runtime.rmp_channel_led_hold_until = (
                time.monotonic() + RMP_CHANNEL_LED_HOLD_SEC
            )
            runtime.rmp_pending_channel_bit = selected
            runtime.rmp_pending_channel_until = (
                time.monotonic() + RMP_CHANNEL_CONFIRM_TIMEOUT_SEC
            )
            self._rmp_ensure_blt_for_annunciators(board_id, runtime)
            self._send_rmp_sr(board_id)
        if _rmp_panel_powered(runtime):
            self._rmp_sync_blt_sr(board_id, on=True)
        runtime.last_display_text.pop(0, None)
        runtime.last_display_text.pop(RMP_STDBY_DISPLAY_MODULE, None)
        self._rmp_refresh_display_module(board_id, 0, force=True)
        self._rmp_refresh_display_module(
            board_id, RMP_STDBY_DISPLAY_MODULE, force=True
        )

    def _rmp_optimistic_xfer_displays(
        self, board_id: str, runtime: BoardRuntime
    ) -> None:
        """XFR-Taste — ACT/STBY sofort auf Hardware tauschen (Fenix braucht ~100 ms)."""
        if board_id not in self._serial_ports:
            return
        profile = self._rmp_profile_for_runtime(runtime)
        if profile is None:
            return
        self._rmp_clear_xfer_hold(runtime)

        act_hz = self._rmp_read_freq_hz(profile.active_lvar, max_age=0.0)
        stby_hz = self._rmp_read_freq_hz(profile.standby_lvar, max_age=0.0)
        act_mapping = stby_mapping = None
        for module, disp in runtime.display_mappings:
            if module == 0:
                act_mapping = disp
            elif module == RMP_STDBY_DISPLAY_MODULE:
                stby_mapping = disp
        if act_mapping is None or stby_mapping is None:
            return

        if act_hz is None or stby_hz is None:
            act_text = runtime.last_display_text.get(0)
            stby_text = runtime.last_display_text.get(RMP_STDBY_DISPLAY_MODULE)
            if not act_text or not stby_text:
                return
            now = time.monotonic()
            runtime.rmp_xfer_pinned_act_text = _rmp_hardware_display_text(stby_text)
            runtime.rmp_xfer_pinned_stby_text = _rmp_hardware_display_text(act_text)
            runtime.rmp_xfer_display_hold_since = now
            runtime.rmp_xfer_display_hold_until = now + RMP_XFER_DISPLAY_GUARD_MAX_SEC
            runtime.rmp_xfer_resync_at = now + 0.05
            runtime.last_display_text.pop(0, None)
            runtime.last_display_text.pop(RMP_STDBY_DISPLAY_MODULE, None)
            self._send_display(
                0, stby_text, board_id, force_log=True, skip_xfer_block=True
            )
            self._send_display(
                RMP_STDBY_DISPLAY_MODULE,
                act_text,
                board_id,
                force_log=True,
                skip_xfer_block=True,
            )
            return

        act_text = _rmp_format_display_hz(
            0,
            act_mapping,
            stby_hz,
            lvars=self._lvars,
            profile=profile,
        )
        stby_text = _rmp_format_display_hz(
            RMP_STDBY_DISPLAY_MODULE,
            stby_mapping,
            act_hz,
            lvars=self._lvars,
            profile=profile,
        )
        if not act_text or not stby_text:
            return
        self._rmp_begin_xfer_hold(
            runtime, act_hz, stby_hz, act_text=act_text, stby_text=stby_text
        )

        runtime.last_display_text.pop(0, None)
        runtime.last_display_text.pop(RMP_STDBY_DISPLAY_MODULE, None)
        self._send_display(0, act_text, board_id, force_log=True, skip_xfer_block=True)
        self._send_display(
            RMP_STDBY_DISPLAY_MODULE,
            stby_text,
            board_id,
            force_log=True,
            skip_xfer_block=True,
        )

    def _rmp_begin_xfer_hold(
        self,
        runtime: BoardRuntime,
        act_hz: int,
        stby_hz: int,
        *,
        act_text: str = "",
        stby_text: str = "",
    ) -> None:
        """XFR-Anzeige halten bis Fenix N_PED_* den Tausch bestätigt (max. 2,5 s)."""
        now = time.monotonic()
        runtime.rmp_xfer_pre_active_hz = int(act_hz)
        runtime.rmp_xfer_pre_standby_hz = int(stby_hz)
        runtime.rmp_xfer_expected_active_hz = int(stby_hz)
        runtime.rmp_xfer_expected_standby_hz = int(act_hz)
        runtime.rmp_xfer_pinned_act_text = _rmp_hardware_display_text(act_text)
        runtime.rmp_xfer_pinned_stby_text = _rmp_hardware_display_text(stby_text)
        runtime.rmp_xfer_display_hold_since = now
        runtime.rmp_xfer_display_hold_until = now + RMP_XFER_DISPLAY_GUARD_MAX_SEC
        runtime.rmp_xfer_resync_at = now + 0.05

    def _rmp_clear_xfer_hold(self, runtime: BoardRuntime) -> None:
        runtime.rmp_xfer_display_hold_since = 0.0
        runtime.rmp_xfer_display_hold_until = 0.0
        runtime.rmp_xfer_pre_active_hz = None
        runtime.rmp_xfer_pre_standby_hz = None
        runtime.rmp_xfer_expected_active_hz = None
        runtime.rmp_xfer_expected_standby_hz = None
        runtime.rmp_xfer_pinned_act_text = ""
        runtime.rmp_xfer_pinned_stby_text = ""
        runtime.rmp_xfer_resync_at = 0.0

    def _rmp_xfer_pin_active(self, runtime: BoardRuntime, now: float) -> bool:
        pending = (
            runtime.rmp_xfer_expected_active_hz is not None
            or runtime.rmp_xfer_pinned_act_text
        )
        if not pending:
            return False
        return now < runtime.rmp_xfer_display_hold_until

    def _rmp_xfer_revert_display_text(
        self,
        runtime: BoardRuntime,
        profile,
        module: int,
        safe_text: str,
    ) -> bool:
        """True wenn safe_text dem Stand VOR dem Tausch entspricht (Sim-Revert)."""
        pre_hz = (
            runtime.rmp_xfer_pre_active_hz
            if module == 0
            else runtime.rmp_xfer_pre_standby_hz
        )
        if pre_hz is None:
            return False
        mapping = None
        for mod, disp in runtime.display_mappings:
            if mod == module:
                mapping = disp
                break
        if mapping is None:
            return False
        formatted = _rmp_format_display_hz(
            module,
            mapping,
            int(pre_hz),
            lvars=self._lvars,
            profile=profile,
        )
        if not formatted:
            return False
        pre_text = _rmp_hardware_display_text(formatted)
        return safe_text == pre_text

    def _rmp_reassert_xfer_displays(
        self, board_id: str, runtime: BoardRuntime
    ) -> None:
        """Hardware-Anzeige erneut tauschen falls Sim-Push sie zurückgesetzt hat."""
        if board_id not in self._serial_ports:
            return
        pinned_act = runtime.rmp_xfer_pinned_act_text
        pinned_stby = runtime.rmp_xfer_pinned_stby_text
        if not pinned_act or not pinned_stby:
            return
        if runtime.last_display_text.get(0) != pinned_act:
            runtime.last_display_text.pop(0, None)
            self._send_display(
                0, pinned_act, board_id, skip_xfer_block=True
            )
        if runtime.last_display_text.get(RMP_STDBY_DISPLAY_MODULE) != pinned_stby:
            runtime.last_display_text.pop(RMP_STDBY_DISPLAY_MODULE, None)
            self._send_display(
                RMP_STDBY_DISPLAY_MODULE,
                pinned_stby,
                board_id,
                skip_xfer_block=True,
            )

    def _rmp_read_freq_hz(self, lvar_name: str, *, max_age: float = 0.0) -> int | None:
        from app.services.rmp_lvars import rmp_normalize_freq_hz
        from app.services.sim_backend.wasm_push import lvar_cache_get

        raw = lvar_cache_get(lvar_name, max_age=max_age if max_age > 0 else 999.0)
        if raw is None and self._lvars:
            raw = self._lvars.get_fast(lvar_name, max_age=max_age)
        if raw is None:
            return None
        return rmp_normalize_freq_hz(raw)

    def _rmp_sim_confirms_xfer(self, runtime: BoardRuntime, profile) -> bool:
        expected_act = runtime.rmp_xfer_expected_active_hz
        expected_stby = runtime.rmp_xfer_expected_standby_hz
        if expected_act is None or expected_stby is None:
            return False
        act_hz = self._rmp_read_freq_hz(profile.active_lvar, max_age=0.0)
        stby_hz = self._rmp_read_freq_hz(profile.standby_lvar, max_age=0.0)
        if act_hz is None or stby_hz is None:
            return False
        return act_hz == expected_act and stby_hz == expected_stby

    def _rmp_xfer_blocks_sim_display(
        self, runtime: BoardRuntime, profile, now: float
    ) -> bool:
        """Kurz nach XFR — stale Sim-Burst blockieren, danach Kanalwechsel erlauben."""
        if not self._rmp_xfer_pin_active(runtime, now):
            return False
        if self._rmp_sim_confirms_xfer(runtime, profile):
            self._rmp_clear_xfer_hold(runtime)
            return False
        return now < runtime.rmp_xfer_display_hold_since + RMP_XFER_DISPLAY_GUARD_MIN_SEC

    def _rmp_xfer_blocks_display_write(
        self,
        runtime: BoardRuntime,
        profile,
        module: int,
        safe_text: str,
    ) -> bool:
        """Nur Revert zum Stand vor XFR blockieren — Kanalwechsel darf durch."""
        if module not in (0, RMP_STDBY_DISPLAY_MODULE):
            return False
        now = time.monotonic()
        if not self._rmp_xfer_pin_active(runtime, now):
            return False
        if self._rmp_sim_confirms_xfer(runtime, profile):
            self._rmp_clear_xfer_hold(runtime)
            return False
        return self._rmp_xfer_revert_display_text(
            runtime, profile, module, safe_text
        )

    def _poll_rmp_external_freq_sync(self, now: float) -> None:
        """FS ATC Chatter / Sim-Wechsel → N_PED_* ohne RMP-Tastendruck."""
        if not self._lvars:
            return
        for board_id in self._rmp_board_ids():
            runtime = self._runtimes.get(board_id)
            if (
                not runtime
                or not runtime.hardware_ready
                or board_id not in self._serial_ports
            ):
                continue
            if now - float(runtime.rmp_last_external_sync_at or 0.0) < 1.25:
                continue
            profile = self._rmp_profile_for_runtime(runtime)
            if profile is None:
                continue
            runtime.rmp_last_external_sync_at = now
            if self._rmp_standby_local_active(runtime):
                sim_stby = self._rmp_read_freq_hz(profile.standby_lvar, max_age=0.8)
                local = runtime.rmp_local_hz.get(RMP_STDBY_DISPLAY_MODULE)
                if (
                    sim_stby is not None
                    and local is not None
                    and abs(int(sim_stby) - int(local)) >= 100
                ):
                    runtime.rmp_local_hz.pop(RMP_STDBY_DISPLAY_MODULE, None)
                    runtime.rmp_encoder_edit_until = 0.0
            for module in (0, RMP_STDBY_DISPLAY_MODULE):
                lvar = profile.active_lvar if module == 0 else profile.standby_lvar
                sim_hz = self._rmp_read_freq_hz(lvar, max_age=0.8)
                if sim_hz is None:
                    continue
                mapping = None
                for mod, disp in runtime.display_mappings:
                    if mod == module:
                        mapping = disp
                        break
                if mapping is None:
                    continue
                text = _format_display_text(
                    mapping,
                    self._lvars,
                    max_age=0.0,
                    runtime=runtime,
                    display_module=module,
                    rmp_profile=profile,
                )
                if text is None:
                    continue
                safe = _rmp_hardware_display_text(text)
                if runtime.last_display_text.get(module) != safe:
                    runtime.rmp_local_hz.pop(module, None)
                    self._send_display(module, safe, board_id)

    def _poll_rmp_xfer_resync(self, now: float) -> None:
        """XFR: Fenix bestätigen, Revert abfangen, Timeout → Sim-Stand."""
        for board_id in self._rmp_board_ids():
            runtime = self._runtimes.get(board_id)
            if (
                not runtime
                or runtime.rmp_xfer_resync_at <= 0.0
                or now < runtime.rmp_xfer_resync_at
            ):
                continue
            profile = self._rmp_profile_for_runtime(runtime)
            if profile is None:
                runtime.rmp_xfer_resync_at = 0.0
                continue
            if not self._rmp_xfer_pin_active(runtime, now):
                runtime.rmp_xfer_resync_at = 0.0
                continue
            if self._rmp_sim_confirms_xfer(runtime, profile):
                self._rmp_clear_xfer_hold(runtime)
                if _rmp_outputs_active(runtime, now):
                    self._rmp_refresh_displays_from_sim(board_id, force=True)
                continue
            if now >= runtime.rmp_xfer_display_hold_until:
                self._rmp_clear_xfer_hold(runtime)
                if _rmp_outputs_active(runtime, now):
                    self._rmp_refresh_displays_from_sim(board_id, force=True)
                continue
            if now >= runtime.rmp_xfer_display_hold_since + RMP_XFER_DISPLAY_GUARD_MIN_SEC:
                self._rmp_reassert_xfer_displays(board_id, runtime)
            runtime.rmp_xfer_resync_at = now + 0.05

    def _rmp_refresh_displays_from_sim(
        self, board_id: str, *, force: bool = False
    ) -> None:
        """Beide RMP-Frequenzanzeigen direkt aus Fenix N_PED_* (keine lokale Schätzung)."""
        runtime = self._runtimes.get(board_id)
        if not runtime or board_id not in self._serial_ports:
            return
        profile = self._rmp_profile_for_runtime(runtime)
        if profile is not None and self._rmp_xfer_blocks_sim_display(
            runtime, profile, time.monotonic()
        ):
            return
        runtime.rmp_local_hz.clear()
        runtime.rmp_encoder_edit_until = 0.0
        for module in (0, RMP_STDBY_DISPLAY_MODULE):
            runtime.last_display_text.pop(module, None)
            self._rmp_refresh_display_module(board_id, module, force=force)

    def _rmp_on_rmp_freq_push(self, lvar_name: str) -> None:
        """Live-Push N_PED_RMP* ACTIVE/STDBY → Hardware sofort aktualisieren."""
        key = _normalize_subscribe_key(lvar_name).upper()
        if "N_PED_RMP" not in key:
            return
        if "_ACTIVE" in key:
            module = 0
        elif "_STDBY" in key:
            module = RMP_STDBY_DISPLAY_MODULE
        else:
            return
        now = time.monotonic()
        for board_id in self._rmp_board_ids():
            runtime = self._runtimes.get(board_id)
            if not runtime or not runtime.splash_cleared or runtime.disco_active:
                continue
            profile = self._rmp_profile_for_runtime(runtime)
            if profile is None:
                continue
            if self._rmp_xfer_blocks_sim_display(runtime, profile, now):
                continue
            expected = profile.active_lvar if module == 0 else profile.standby_lvar
            norm_expected = _normalize_subscribe_key(expected).replace("L:", "")
            norm_key = key.replace("L:", "")
            if norm_expected != norm_key:
                continue
            # Während Encoder-Drehen lokale STBY-Vorschau halten — sonst schreibt
            # der nächste (alte) Sim-Push die Anzeige sofort zurück → wirkt „tot“.
            if module == RMP_STDBY_DISPLAY_MODULE and self._rmp_standby_local_active(
                runtime
            ):
                raw = None
                if self._lvars is not None:
                    raw = self._lvars.get_fast(profile.standby_lvar, max_age=0.0)
                if raw is not None:
                    self._rmp_reconcile_standby_local(runtime, float(raw))
                if self._rmp_standby_local_active(runtime):
                    continue
            self._note_rmp_hw_activity(board_id, extend_sec=0.4)
            runtime.rmp_local_hz.pop(module, None)
            runtime.last_display_text.pop(module, None)
            self._rmp_refresh_display_module(board_id, module, force=True)

    def _rmp_refresh_display_module(
        self,
        board_id: str,
        module: int,
        *,
        force: bool = False,
    ) -> None:
        if not self._lvars:
            return
        runtime = self._runtimes.get(board_id)
        if not runtime or board_id not in self._serial_ports:
            return
        if not runtime.splash_cleared or runtime.disco_active:
            return
        profile = self._rmp_profile_for_runtime(runtime)
        if profile is not None and self._rmp_xfer_blocks_sim_display(
            runtime, profile, time.monotonic()
        ):
            return
        mapping = None
        for mod, disp in runtime.display_mappings:
            if mod == module:
                mapping = disp
                break
        if mapping is None:
            return
        text = _format_display_text(
            mapping,
            self._lvars,
            max_age=0.0,
            runtime=runtime,
            display_module=module,
            rmp_profile=self._rmp_profile_for_runtime(runtime),
        )
        if text is None:
            return
        safe = _rmp_hardware_display_text(text)
        if not force and runtime.last_display_text.get(module) == safe:
            return
        self._send_display(module, text, board_id, force_log=force)

    def _rmp_optimistic_encoder_display(
        self,
        board_id: str,
        runtime: BoardRuntime,
        hw_name: str,
        step: int,
    ) -> None:
        """Hardware-Anzeige sofort — ohne Fenix-Roundtrip (STBY / rechter Display)."""
        if step == 0 or board_id not in self._serial_ports:
            return
        if not runtime.splash_cleared or runtime.disco_active:
            return
        inner = hw_name == "Freq_SEL"
        profile = self._rmp_profile_for_runtime(runtime)
        module = RMP_STDBY_DISPLAY_MODULE
        mapping = None
        for mod, disp in runtime.display_mappings:
            if mod == module:
                mapping = disp
                break
        if mapping is None:
            return
        from app.services.rmp_lvars import (
            rmp_frequency_limits,
            rmp_normalize_freq_hz,
            rmp_step_display_value,
        )
        from app.services.sim_backend.wasm_push import lvar_cache_get

        from app.services.rmp_lvars import rmp_active_channel_kind, rmp_is_course_value

        current = runtime.rmp_local_hz.get(module)
        if current is None:
            raw = lvar_cache_get(profile.standby_lvar, max_age=3.0)
            if raw is None and self._lvars:
                raw = self._lvars.get_fast(profile.standby_lvar, max_age=1.0)
            if raw is None:
                return
            current = rmp_normalize_freq_hz(raw)
            if current is None:
                return
        # Course-Baseline ohne NAV → keine C-xx-Vorschau (Flackern).
        nav = rmp_active_channel_kind(self._lvars, profile, max_age=1.0) == "nav"
        if rmp_is_course_value(int(current)) and not nav:
            return
        min_hz, max_hz = rmp_frequency_limits(self._lvars, profile)
        cur = int(current)
        if cur < int(min_hz):
            cur = int(min_hz)
        elif cur > int(max_hz):
            cur = int(max_hz)
        next_val = rmp_step_display_value(
            cur,
            inner=inner,
            delta_steps=step,
            min_hz=min_hz,
            max_hz=max_hz,
        )
        if rmp_is_course_value(int(next_val)) and not nav:
            return
        # Am Bandende (VHF 118): keine Fake-Anzeige unter Fenix-Limit.
        if int(next_val) == cur:
            runtime.rmp_local_hz[module] = cur
            return
        runtime.rmp_local_hz[module] = next_val
        enc_now = time.monotonic()
        runtime.rmp_encoder_last_step_at = enc_now
        runtime.rmp_encoder_edit_until = enc_now + RMP_ENCODER_EDIT_HOLD_SEC
        runtime.rmp_display_burst_until = max(
            runtime.rmp_display_burst_until, enc_now + RMP_ENCODER_EDIT_HOLD_SEC
        )

    def _rmp_flush_optimistic_standby_display(
        self, board_id: str, runtime: BoardRuntime
    ) -> None:
        """Lokale STBY-Vorschau sofort auf MAX7219 schreiben (non-blocking)."""
        hz = runtime.rmp_local_hz.get(RMP_STDBY_DISPLAY_MODULE)
        if hz is None or board_id not in self._serial_ports:
            return
        profile = self._rmp_profile_for_runtime(runtime)
        mapping = None
        for mod, disp in runtime.display_mappings:
            if mod == RMP_STDBY_DISPLAY_MODULE:
                mapping = disp
                break
        if mapping is None:
            return
        text = _rmp_format_display_hz(
            RMP_STDBY_DISPLAY_MODULE,
            mapping,
            int(hz),
            lvars=self._lvars,
            profile=profile,
        )
        if not text or str(text).startswith("C-"):
            return
        self._send_display(
            RMP_STDBY_DISPLAY_MODULE,
            text,
            board_id,
            force_log=False,
        )
        self._rmp_ensure_max7219_brightness(board_id, force=False, visible=True)

    def _rmp_apply_encoder_steps(
        self,
        board_id: str,
        runtime: BoardRuntime,
        action: str,
        steps: int,
        *,
        direction: int,
    ) -> int:
        """RMP-Encoder: WASM-RPN ++/-- — Rückgabe = erfolgreich geschriebene Schritte.

        RMP1 (Captain) und RMP2 (FO) schreiben nur in ihr eigenes E_PED_*-Profil —
        nie kreuzweise (sonst „zicken“ beide Panels gegeneinander).
        """
        if steps <= 0 or direction == 0:
            return 0
        command = _normalized_action(action)
        if not command:
            return 0
        target = _extract_write_lvar(command)
        if not target:
            return 0
        profile = self._rmp_profile_for_runtime(runtime)
        if profile is not None and not _rmp_lvar_belongs_to_runtime(target, runtime):
            warn_key = f"{board_id}:enc:wrong-profile"
            now = time.monotonic()
            if now - self._unmapped_log_at.get(warn_key, 0.0) >= 8.0:
                self._unmapped_log_at[warn_key] = now
                self.log_message.emit(
                    f"[{runtime.module_name}] Encoder-Ziel {target} gehört nicht zu "
                    f"{profile.prefix} — Schreibversuch verworfen (RMP1/RMP2 getrennt).",
                    "warn",
                )
            return 0
        from app.services.rmp_mf_writer import fenix_rmp_encoder_tick

        port = self._serial_ports.get(board_id)
        port_name = getattr(port, "port", "") if port else ""
        short = target[2:] if target.startswith("L:") else target
        delta = steps if direction > 0 else -steps
        return int(
            fenix_rmp_encoder_tick(
                short,
                delta,
                panel=runtime.module_name,
                port=port_name,
                sim_backend=self._sim_backend,
                max_steps=steps,
            )
            or 0
        )

    def _handle_cpt_door_status_line(self, board_id: str, line: str) -> None:
        runtime = self._runtimes.get(board_id)
        if not runtime:
            return
        if not runtime.hardware_ready:
            self._on_cpt_door_board_ready(board_id, "IDENT:CPT_DOOR, v1.0 MAQ;")
        if not runtime.feltypaede_status_seen:
            runtime.feltypaede_status_seen = True
            self.log_message.emit(
                f"{runtime.module_name}: Status empfangen — Schalter/Potis aktiv.",
                "ok",
            )

        mask = parse_cpt_door_input_mask(line)
        if mask is not None:
            now = time.monotonic()
            if not runtime.feltypaede_idle_learned:
                runtime.feltypaede_idle_learned = True
                runtime.feltypaede_input_state = mask
            else:
                changed = runtime.feltypaede_input_state ^ mask
                for bit, _name in CPT_DOOR_SWITCH_BITS.items():
                    if not ((changed >> bit) & 1):
                        continue
                    if bit == CPT_DOOR_ADIRS_BIT:
                        if now < runtime.cpt_door_adirs_suppress_until:
                            continue
                    pressed = bool((mask >> bit) & 1)
                    last_at = runtime.feltypaede_bit_last_at.get(bit, 0.0)
                    debounce_sec = (
                        CPT_DOOR_ADIRS_DEBOUNCE_SEC
                        if bit == CPT_DOOR_ADIRS_BIT
                        else FELTYPAEDE_BIT_DEBOUNCE_SEC
                    )
                    if now - last_at < debounce_sec:
                        continue
                    if bit == CPT_DOOR_ADIRS_BIT:
                        runtime.cpt_door_adirs_toggle_at.append(now)
                        runtime.cpt_door_adirs_toggle_at = [
                            t
                            for t in runtime.cpt_door_adirs_toggle_at
                            if now - t <= CPT_DOOR_ADIRS_GHOST_WINDOW_SEC
                        ]
                        if (
                            len(runtime.cpt_door_adirs_toggle_at)
                            > CPT_DOOR_ADIRS_GHOST_TOGGLES
                        ):
                            runtime.cpt_door_adirs_suppress_until = (
                                now + CPT_DOOR_ADIRS_SUPPRESS_SEC
                            )
                            if not runtime.cpt_door_adirs_ghost_logged:
                                runtime.cpt_door_adirs_ghost_logged = True
                                self.log_message.emit(
                                    f"{runtime.module_name}: ADIRS-PRINT Rauschen "
                                    f"(InputShifter:{bit}) — {CPT_DOOR_ADIRS_SUPPRESS_SEC:.0f}s "
                                    "unterdrückt.",
                                    "warn",
                                )
                            continue
                    runtime.feltypaede_bit_last_at[bit] = now
                    self._emit_shifter_input(board_id, bit, pressed)
                runtime.feltypaede_input_state = mask

        analog = parse_cpt_door_analog(line)
        if analog:
            store = getattr(self, "_cpt_door_last_analog", None)
            if store is None:
                store = {}
                self._cpt_door_last_analog = store
            last_an = store.setdefault(board_id, {})
            now = time.monotonic()
            if not runtime.cpt_door_analog_logged:
                runtime.cpt_door_analog_logged = True
                a0 = analog.get("A0", "?")
                a1 = analog.get("A1", "?")
                a2 = analog.get("A2", "?")
                self.log_message.emit(
                    f"{runtime.module_name}: Flachband empfangen — "
                    f"A0(MAIN)={a0} A1(INTEG)={a1} A2(PED)={a2} "
                    f"(0=links, 1023=rechts; Mitte=Rauschen: +5V/GND/ADC-Leitung in der Kette pruefen)",
                    "ok",
                )
                a1_i = int(a1) if str(a1).isdigit() else -1
                a0_i = int(a0) if str(a0).isdigit() else -1
                a2_i = int(a2) if str(a2).isdigit() else -1
                if not runtime.cpt_door_ribbon_wiring_warned and (
                    (0 < a1_i < CPT_DOOR_ANALOG_MIN_HIGH)
                    or (CPT_DOOR_FLOAT_BAND_LO <= a0_i <= CPT_DOOR_FLOAT_BAND_HI)
                    or (CPT_DOOR_FLOAT_BAND_LO <= a2_i <= CPT_DOOR_FLOAT_BAND_HI)
                ):
                    runtime.cpt_door_ribbon_wiring_warned = True
                    self.log_message.emit(
                        f"{runtime.module_name}: Flachband ADC schwimmend "
                        f"(A0={a0} A1={a1} A2={a2}) — Wiper-Signal fehlt. "
                        "Kein externes Netzteil noetig (Pro Micro USB): "
                        "Flachband VCC/GND/ADC von CPT-DOOR bis Flood-Poti pruefen.",
                        "warn",
                    )
                if 0 < a1_i < CPT_DOOR_ANALOG_MIN_HIGH and not runtime.cpt_door_a1_wiring_warned:
                    runtime.cpt_door_a1_wiring_warned = True
                    self.log_message.emit(
                        f"{runtime.module_name}: A1(INTEG)={a1_i} — schwimmend! "
                        "Flachband VCC/GND am INTEG-Poti (vom Pro Micro, kein externes 5V).",
                        "warn",
                    )
            if board_id not in self._cpt_door_warn_after:
                self._cpt_door_warn_after[board_id] = now + CPT_DOOR_ANALOG_WARN_DELAY_SEC
            peak = self._cpt_door_analog_peak.get(board_id, 0)
            for _dev, raw in analog.items():
                peak = max(peak, int(raw))
            self._cpt_door_analog_peak[board_id] = peak
            if now >= self._cpt_door_warn_after.get(board_id, 0.0):
                if (
                    peak <= CPT_DOOR_ANALOG_FLOAT_CEILING
                    and board_id not in self._cpt_door_float_warned
                ):
                    self._cpt_door_float_warned.add(board_id)
                    self.log_message.emit(
                        f"{runtime.module_name}: Poti-Rohwerte schwimmen (max raw={peak}) — "
                        "Analog-Leitung in der Flachband-Kette pruefen (Connector, GND, +5V).",
                        "warn",
                    )
                elif (
                    peak >= CPT_DOOR_ANALOG_MIN_HIGH
                    and board_id not in self._cpt_door_unstable_warned
                ):
                    self._cpt_door_unstable_warned.add(board_id)
                    self.log_message.emit(
                        f"{runtime.module_name}: Poti erkannt (max raw={peak}), aber "
                        "Werte springen — 2 stabile Samples noetig, dann Sim-LVar setzen.",
                        "warn",
                    )
            if runtime.cpt_door_analog_first_at <= 0.0:
                runtime.cpt_door_analog_first_at = now
            for dev, raw in analog.items():
                raw_i = int(raw)
                key = f"{board_id}:{dev}"
                lo, hi = self._cpt_door_analog_range.get(key, (raw_i, raw_i))
                self._cpt_door_analog_range[key] = (min(lo, raw_i), max(hi, raw_i))
                track_lo, track_hi = self._cpt_door_analog_range[key]
                span = track_hi - track_lo
                if span >= 600 and dev not in runtime.cpt_door_analog_ok_logged:
                    runtime.cpt_door_analog_ok_logged.add(dev)
                    label = CPT_DOOR_ANALOG_CHANNEL_LABELS.get(dev, dev)
                    self.log_message.emit(
                        f"{runtime.module_name}: {dev} ({label}) OK — "
                        f"Poti span={span} (min={track_lo} max={track_hi}).",
                        "ok",
                    )
                stuck_low = span < CPT_DOOR_ANALOG_DEAD_SPAN and track_hi < 40
                if (
                    now - runtime.cpt_door_analog_first_at >= CPT_DOOR_ANALOG_DEAD_SEC
                    and stuck_low
                    and dev not in runtime.cpt_door_analog_dead_warned
                ):
                    runtime.cpt_door_analog_dead_warned.add(dev)
                    label = CPT_DOOR_ANALOG_CHANNEL_LABELS.get(dev, dev)
                    self.log_message.emit(
                        f"{runtime.module_name}: {dev} ({label}) kaum Bewegung — "
                        f"ADC span={span} (min={track_lo} max={track_hi}). "
                        "Poti voll nach links/rechts drehen; wenn max weiter <100: "
                        "Flachband +5V/GND/ADC prüfen "
                        "(python scripts/cpt_door_ribbon_probe.py COM17 12).",
                        "warn",
                    )
                elif (
                    span >= 40
                    and track_hi < CPT_DOOR_ANALOG_MIN_HIGH
                    and dev not in runtime.cpt_door_analog_ok_logged
                    and now - runtime.cpt_door_analog_first_at >= 3.0
                ):
                    # Schwaches Signal, aber Bewegung — trotzdem an Sim senden.
                    runtime.cpt_door_analog_ok_logged.add(dev)
                    label = CPT_DOOR_ANALOG_CHANNEL_LABELS.get(dev, dev)
                    self.log_message.emit(
                        f"{runtime.module_name}: {dev} ({label}) Bewegung OK "
                        f"(span={span}, max={track_hi}) — Sim-Writes aktiv "
                        "(Signal schwach, Flachband ggf. prüfen).",
                        "ok",
                    )
                if last_an.get(dev) == raw_i:
                    continue
                if not self._cpt_door_analog_accept(board_id, dev, raw_i, now):
                    continue
                last_an[dev] = raw_i
                ck = self._cpt_door_channel_key(board_id, dev)
                clo, chi = self._cpt_door_analog_confirmed_range.get(ck, (raw_i, raw_i))
                self._cpt_door_analog_confirmed_range[ck] = (
                    min(clo, raw_i),
                    max(chi, raw_i),
                )
                pct_hw = min(100.0, max(0.0, raw_i / 1023.0 * 100.0))
                logical_dev = cpt_door_logical_analog_name(dev)
                if logical_dev == "A0":
                    runtime.cpt_door_hw_flood_cpt_pct = pct_hw
                elif logical_dev == "A1":
                    runtime.cpt_door_hw_integ_pct = pct_hw
                    runtime.cpt_door_hw_integ_at = now
                    if pct_hw > TCAS_BACKLIGHT_CONFIRM_MIN_PCT:
                        runtime.cpt_door_lighting_confirmed = True
                elif logical_dev == "A2":
                    runtime.cpt_door_hw_flood_ped_pct = pct_hw
                self._emit_analog_input(board_id, logical_dev, raw_i)
                if self._pedestal_ac_powered():
                    self._cpt_door_bl_dirty = True

    def _cpt_door_analog_accept(
        self, board_id: str, dev: str, raw: int, now: float
    ) -> bool:
        key = self._cpt_door_channel_key(board_id, dev)
        track_lo, track_hi = self._cpt_door_analog_range.get(key, (raw, raw))
        track_span = track_hi - track_lo
        lo, hi = self._cpt_door_analog_confirmed_range.get(key, (1023, 0))
        if not _cpt_door_analog_usable(
            raw, lo=lo, hi=hi, track_lo=track_lo, track_hi=track_hi
        ):
            return False
        prev = self._cpt_door_analog_prev.get(key)
        prev_at = self._cpt_door_analog_prev_at.get(key, 0.0)
        if _cpt_door_analog_extreme_glitch(prev, raw, lo, hi):
            return False
        if prev is not None and _cpt_door_analog_flip_glitch(prev, raw, now - prev_at):
            return False
        # Genug Bewegung → durchreichen (auch bei schwachem Flachband-Span).
        if track_span >= 40:
            min_delta = (
                CPT_DOOR_ANALOG_MIN_DELTA
                if track_span >= 150
                else max(CPT_DOOR_ANALOG_MIN_DELTA, min(10, track_span // 10))
            )
            if prev is not None and abs(raw - prev) < min_delta:
                return False
            self._cpt_door_analog_prev[key] = raw
            self._cpt_door_analog_prev_at[key] = now
            self._cpt_door_stable_buf[key] = [(raw, now)]
            return True
        buf = self._cpt_door_stable_buf.setdefault(key, [])
        buf.append((raw, now))
        if len(buf) > CPT_DOOR_ANALOG_STABLE_COUNT + 2:
            buf.pop(0)
        if len(buf) < CPT_DOOR_ANALOG_STABLE_COUNT:
            return False
        recent = buf[-CPT_DOOR_ANALOG_STABLE_COUNT:]
        values = [v for v, _ in recent]
        if max(values) - min(values) > CPT_DOOR_ANALOG_STABLE_DELTA:
            return False
        if recent[-1][1] - recent[0][1] < CPT_DOOR_ANALOG_STABLE_MIN_SEC:
            return False
        self._cpt_door_analog_prev[key] = raw
        self._cpt_door_analog_prev_at[key] = now
        return True

    def _cpt_door_bl_led1_mask(
        self,
        runtime: BoardRuntime,
        integ_pct: float,
        *,
        ped_pct: float | None = None,
    ) -> int:
        """SR-Enable pro Panel — phys. links/rechts, SR-Bits ggf. getauscht (Flachband)."""
        effective = max(
            float(integ_pct),
            float(runtime.cpt_door_hw_integ_pct),
            float(ped_pct if ped_pct is not None else 0.0),
        )
        if effective > TCAS_BACKLIGHT_CONFIRM_MIN_PCT:
            return cpt_door_bl_all_panels_mask()
        left_pct, right_pct = cpt_door_bl_flood_side_pcts(
            runtime.cpt_door_hw_flood_cpt_pct,
            runtime.cpt_door_hw_flood_ped_pct,
        )
        mask = 0
        if left_pct > TCAS_BACKLIGHT_CONFIRM_MIN_PCT:
            mask |= CPT_DOOR_BL_BIT_DOOR | cpt_door_bl_bit_left()
        if right_pct > TCAS_BACKLIGHT_CONFIRM_MIN_PCT:
            mask |= CPT_DOOR_BL_BIT_DOOR | cpt_door_bl_bit_right()
        return mask

    def _sync_cpt_door_outputs(self, board_id: str, *, force: bool = False) -> None:
        from app.services.sim_backend.wasm_push import lvar_cache_get

        runtime = self._runtimes.get(board_id)
        port = self._serial_ports.get(board_id)
        if not runtime or not port or runtime.module_name != "CPT-DOOR":
            return
        if runtime.disco_active:
            return

        now = time.monotonic()

        # Pending INTEG-Write flushen wenn Rate-Limit (100ms) abgelaufen ist
        # und kein neuer Encoder-Event mehr kam (Encoder hat aufgehört zu drehen).
        pending = getattr(self, "_integ_write_pending", None)
        if pending is not None:
            last_write = getattr(self, "_integ_write_at", 0.0)
            if now - last_write >= 0.10:
                raw_p, scaled_p, _action_p, pct_p = pending
                self._integ_write_at = now
                self._integ_write_pending = None
                self._do_write_integ(raw_p, scaled_p, pct_p)

        if (
            not force
            and now - runtime.cpt_door_bl_last_sync_at < CPT_DOOR_BL_MIN_INTERVAL_SEC
        ):
            return
        runtime.cpt_door_bl_last_sync_at = now

        bl = 0
        led1 = 0
        pct = 0.0

        if self._lvars:
            ac_on = _tcas_ac_bus_powered(self._lvars)
            if not ac_on:
                bl = _cpt_door_hw_bl_pwm(0)
                led1 = 0
                runtime.cpt_door_lighting_confirmed = False
                runtime.cpt_door_bl_hold_started_at = 0.0
                if runtime.cpt_door_bl_pwm_sent != bl and not force:
                    self.log_message.emit(
                        "[CPT-DOOR-BL] AC-Strom aus → Backlight aus.",
                        "info",
                    )
            else:
                sim_pct = self._cpt_door_sim_integ_percent()
                ped_pct = _pedestal_int_lt_ped_percent(
                    self._lvars, self._simvars, ped_only=False
                )
                ac_on = _tcas_ac_bus_powered(self._lvars)
                hw_pct = runtime.cpt_door_hw_integ_pct
                hw_recent = (
                    runtime.cpt_door_hw_integ_at > 0.0
                    and now - runtime.cpt_door_hw_integ_at < 1.5
                )
                if sim_pct is None or (
                    sim_pct <= TCAS_BACKLIGHT_CONFIRM_MIN_PCT
                    and not runtime.cpt_door_lighting_confirmed
                ):
                    if runtime.cpt_door_bl_hold_started_at <= 0:
                        runtime.cpt_door_bl_hold_started_at = now
                    if now - runtime.cpt_door_bl_hold_started_at < TCAS_BACKLIGHT_HOLD_MAX_SEC:
                        if hw_recent and hw_pct > TCAS_BACKLIGHT_CONFIRM_MIN_PCT:
                            pct = hw_pct
                            sim_bl = _tcas_integral_percent_to_pwm(pct)
                            bl = _cpt_door_hw_bl_pwm(sim_bl)
                            led1 = self._cpt_door_bl_led1_mask(
                                runtime, pct, ped_pct=ped_pct
                            )
                        else:
                            self._cpt_door_hold_backlight_on(board_id, force=force)
                            return
                    else:
                        pct = sim_pct if sim_pct is not None else 0.0
                else:
                    pct = sim_pct if sim_pct is not None else 0.0

                a1_key = self._cpt_door_channel_key(board_id, "A1")
                a1_lo, a1_hi = self._cpt_door_analog_range.get(a1_key, (0, 0))
                a1_calibrated = (a1_hi - a1_lo) >= 150
                if hw_recent and a1_calibrated:
                    pct = max(float(pct), float(hw_pct))
                elif hw_pct > pct + CPT_DOOR_BL_HYSTERESIS_PCT:
                    pct = max(float(pct), float(hw_pct))
                if pct > TCAS_BACKLIGHT_CONFIRM_MIN_PCT:
                    runtime.cpt_door_lighting_seen = True
                    runtime.cpt_door_lighting_confirmed = True
                    runtime.cpt_door_ped_live = True

                if (
                    pct <= TCAS_BACKLIGHT_CONFIRM_MIN_PCT
                    and not runtime.cpt_door_lighting_confirmed
                ):
                    self._cpt_door_hold_backlight_on(board_id, force=force)
                    return

                sim_bl = _tcas_integral_percent_to_pwm(pct)
                bl = _cpt_door_hw_bl_pwm(sim_bl)
                # SR alle Panels wenn Backlight an — sonst rechts/FO bleibt dunkel.
                if bl > 0:
                    led1 = cpt_door_bl_all_panels_mask()
                else:
                    led1 = (
                        self._cpt_door_bl_led1_mask(runtime, pct, ped_pct=ped_pct)
                        if ac_on
                        else 0
                    )

        led2 = 0
        if self._lvars and _tcas_ac_bus_powered(self._lvars):
            fault = self._lvars.get_fast("L:I_PED_COCKPIT_DOOR_L", max_age=0.2)
            door_open = self._lvars.get_fast("L:I_PED_COCKPIT_DOOR_U", max_age=0.2)
            if fault is not None and float(fault) > 0.01:
                led2 |= 0x01
            if door_open is not None and float(door_open) > 0.01:
                led2 |= 0x02
            if _ann_lt_test_active(self._lvars):
                led2 = 0x03
                led1 = cpt_door_bl_all_panels_mask()
                bl = _cpt_door_hw_bl_pwm(TCAS_BACKLIGHT_HOLD_PWM)

        if (
            bl == runtime.cpt_door_bl_pwm_sent
            and led1 == runtime.cpt_door_last_led1_sent
            and runtime.cpt_door_last_light_pct >= 0
            and abs(pct - runtime.cpt_door_last_light_pct) < CPT_DOOR_BL_HYSTERESIS_PCT
        ):
            payload = build_cpt_door_command(led1=led1, led2=led2, bl=int(bl))
            if payload.strip() == runtime.maq_atc_last_cmd.strip():
                return

        runtime.cpt_door_bl_pwm_sent = int(bl)
        runtime.cpt_door_last_light_pct = pct
        runtime.cpt_door_last_led1_sent = led1
        runtime.last_output_values["Backlight_Brt"] = int(bl)
        payload = build_cpt_door_command(led1=led1, led2=led2, bl=int(bl))
        runtime.maq_atc_last_cmd = payload.strip()
        try:
            port.write(payload.encode("utf-8"))
        except (serial.SerialException, OSError):
            pass

        if abs(pct - getattr(self, "_cpt_door_last_log_pct", -999)) >= 8.0:
            self._cpt_door_last_log_pct = pct
            integ_raw = None
            for probe in CPT_DOOR_INTEG_PROBE_LVARS:
                integ_raw = lvar_cache_get(probe, max_age=3.0)
                if integ_raw is not None:
                    break
            integ_txt = f"{float(integ_raw):.2f}" if integ_raw is not None else "—"
            sim_bl = _tcas_integral_percent_to_pwm(pct)
            _log.debug(
                "[CPT-DOOR-BL] INTEG MAIN=%s → %.1f%% → PWM %s → LED1=0x%02X BL %s (%s)",
                integ_txt,
                pct,
                sim_bl,
                led1,
                int(bl),
                "an" if sim_bl > 0 else "aus",
            )

    def _load_acp_mapping_for_module(self, module_name: str) -> ProjectConfig | None:
        """ACP / ACP-FO Mapping aus Cache oder config/mappings laden."""
        mapping = self._mappings.get(module_name)
        if mapping is not None:
            return mapping
        from pathlib import Path

        from app.services.config_loader import _read_mapping_file

        rel = (
            "config/mappings/acp_fo.json"
            if module_name == "ACP-FO"
            else "config/mappings/acp.json"
        )
        path = Path(__file__).resolve().parents[2] / rel
        loaded = _read_mapping_file(path)
        if loaded is not None:
            self._mappings[module_name] = loaded
        return loaded

    def _apply_acp_seat_separation(self, board_id: str, line: str) -> None:
        """Links/rechts ACP strikt trennen — nie beide auf PED-ACP2 schreiben.

        Wenn beide Firmwares „ACP 2 FO“ melden (falsch geflasht), entscheidet die
        bekannte EEPROM-SN: C063046E → Captain/ACP1, 57CBBDB4 → FO/ACP2.
        """
        runtime = self._runtimes.get(board_id)
        if runtime is None or not _is_acp_module(runtime.module_name):
            return
        sn = _normalize_acp_hardware_sn(
            parse_hardware_serial_line(line)
            or getattr(runtime, "module_serial", "")
            or ""
        )
        for board in self._boards:
            if board.id == board_id and board.module_serial:
                sn = sn or _normalize_acp_hardware_sn(board.module_serial)
                break
        ident_seat = _parse_acp_ident_seat(line)
        sn_seat = _ACP_SN_FORCED_SEAT.get(sn, "")
        # SN aus pcbs.json hat Vorrang — beide Boards melden oft fälschlich „ACP 1 CPT“.
        want_seat = sn_seat or ident_seat or ""
        if not want_seat:
            want_seat = "FO" if runtime.module_name == "ACP-FO" else "CPT"
        # Zwei FO-Runtimes → dieses Board per SN auf CPT ziehen, falls bekannt.
        fo_count = sum(
            1
            for rt in self._runtimes.values()
            if _is_acp_module(rt.module_name)
            and _acp_runtime_prefix(rt.module_name) == "ACP2"
        )
        if want_seat == "FO" and fo_count >= 1 and sn_seat == "CPT":
            want_seat = "CPT"
        want_module = "ACP-FO" if want_seat == "FO" else "ACP"
        if want_module == runtime.module_name and _acp_runtime_prefix(
            runtime.module_name
        ) == ("ACP2" if want_seat == "FO" else "ACP1"):
            if want_seat == "FO" and fo_count >= 2:
                self.log_message.emit(
                    "ACP: ZWEI Boards als FO/ACP2 aktiv — Sitze kollidieren! "
                    "Eines als Captain (ACP 1 CPT) flashen.",
                    "error",
                )
            return
        mapping = self._load_acp_mapping_for_module(want_module)
        if mapping is None:
            self.log_message.emit(
                f"ACP: Mapping für {want_module} fehlt — Seat-Trennung nicht möglich.",
                "error",
            )
            return
        old_module = runtime.module_name
        runtime.module_name = want_module
        runtime.mapping = mapping
        runtime.input_index = _build_input_index(mapping.inputs)
        seat_label = (getattr(mapping, "seat_label", None) or "").strip()
        if not seat_label:
            seat_label = (
                "First Officer — Pedestal ACP2 (rechts)"
                if want_seat == "FO"
                else "Captain — Pedestal ACP1 (links)"
            )
        for board in self._boards:
            if board.id != board_id:
                continue
            board.module_name = want_module
            board.source_file = (
                "config/mappings/acp_fo.json"
                if want_module == "ACP-FO"
                else "config/mappings/acp.json"
            )
            board.pilot_seat = want_seat
            board.seat_label = seat_label
            if sn:
                board.module_serial = sn
            break
        if sn:
            self._publish_hardware_identity(board_id, line, want_module)
        self.board_seat_changed.emit(board_id, want_seat, seat_label)
        prefix = _acp_runtime_prefix(want_module)
        self.log_message.emit(
            f"ACP Seat-Trennung: {old_module} → {want_module}/{prefix} "
            f"({seat_label}"
            + (f", SN {sn}" if sn else "")
            + "). Links und rechts schreiben getrennte LVars.",
            "ok",
        )
        if ident_seat == "FO" and want_seat == "CPT":
            self.log_message.emit(
                "ACP: Firmware meldet noch „ACP 2 FO“, Seat ist per SN Captain. "
                "Bitte links als ACP 1 CPT flashen (Tab Firmware).",
                "warn",
            )

    def _on_feltypaede_board_ready(self, board_id: str, line: str) -> None:
        runtime = self._runtimes.get(board_id)
        if not runtime or board_id not in self._serial_ports:
            return
        if runtime.module_name == "ATC-TCAS":
            self._on_maq_atc_board_ready(board_id, line)
            return
        if runtime.hardware_ready and runtime.ecam_feltypaede_mode:
            # ACP: Seat trotzdem korrigieren (zweiter IDENT / Dual-FO).
            if _is_acp_module(runtime.module_name):
                self._apply_acp_seat_separation(board_id, line)
            return

        panel_name = parse_ident_panel(line) or "PED-ECAM-SW"
        if not panel_matches_board_module(panel_name, runtime.module_name):
            self.log_message.emit(
                f"Falscher COM-Port: erwartet „{runtime.module_name}“, "
                f"Firmware meldet „{panel_name}“. Bitte COM-Port neu zuweisen.",
                "error",
            )
            self._disconnect_serial(board_id, "Falsches Panel auf COM-Port")
            return

        fw_label = parse_feltypaede_firmware_label(line)
        runtime.ecam_feltypaede_mode = True
        runtime.ecam_push_mode = "push" in line.lower() or str(fw_label).startswith("3")
        runtime.ecam_firmware_version = (
            f"Feltypaede {fw_label or '3.0'} push"
            if runtime.ecam_push_mode
            else (f"Feltypaede {fw_label}" if fw_label else "Feltypaede")
        )
        runtime.hardware_ready = True
        if _is_acp_module(runtime.module_name):
            self._apply_acp_seat_separation(board_id, line)
            runtime = self._runtimes.get(board_id) or runtime
        #region debug-point acp-ready
        if _is_acp_module(runtime.module_name):
            debug_event(
                "acp.ready",
                board_id=str(board_id),
                line=str(line[:200]),
                push_mode=bool(runtime.ecam_push_mode),
                firmware=str(runtime.ecam_firmware_version),
                module=str(runtime.module_name),
                prefix=str(_acp_runtime_prefix(runtime.module_name)),
            )
        #endregion
        now = time.monotonic()
        if runtime.module_name == "PED-ECAM-SW":
            if ECAM_STARTUP_DURATION_SEC > 0 and runtime.ecam_hw_test_until <= now:
                runtime.ecam_hw_test_until = now + ECAM_STARTUP_DURATION_SEC
                runtime.ecam_startup_started_at = 0.0
                runtime.led_bit_state.clear()
                runtime.sr_mask = 0
        else:
            runtime.led_bit_state.clear()
            runtime.sr_mask = 0
        mode_txt = "Push-Protokoll (<5 ms)" if runtime.ecam_push_mode else "Text-Protokoll"
        seat_bit = ""
        if _is_acp_module(runtime.module_name):
            seat_bit = f" [{_acp_runtime_prefix(runtime.module_name)}]"
        self.log_message.emit(
            f"{runtime.module_name}: Feltypaede-Firmware bereit "
            f"(v{fw_label or '1.0'}){seat_bit} — {mode_txt}.",
            "ok",
        )
        if _is_acp_module(runtime.module_name) and fw_label:
            self._warn_unexpected_panel_firmware(board_id, "ACP", fw_label)
        if runtime.module_name == "PED-ECAM-SW":
            self._warn_ecam_wasm_missing()
            if ECAM_STARTUP_DURATION_SEC > 0:
                self.log_message.emit(
                    "PED-ECAM-SW: Starttest — alle Korry-LEDs + Backlight durchblinken.",
                    "info",
                )
            else:
                self._force_ecam_pwm_on(board_id)
        else:
            if _is_acp_module(runtime.module_name):
                runtime.acp_connect_at = time.monotonic()
                runtime.acp_backlight_init_done = False
                runtime.acp_led_sync_due_at = time.monotonic() + 0.35
                runtime.acp_ped_low_logged = False
                runtime.acp_connect_hold_logged = False
                self._acp_hold_backlight_on(board_id)
                self._setup_acp_annu_output_push()
                self._setup_output_lvar_push()
                self._after_panels_attached(single_board_id=board_id)
            else:
                self._send_ecam_pwm(board_id, ECAM_DEFAULT_BL_PWM, ECAM_DEFAULT_AN_PWM)

    def _ensure_feltypaede_board_ready(self, board_id: str, line: str = "") -> None:
        runtime = self._runtimes.get(board_id)
        if not runtime or runtime.hardware_ready:
            return
        runtime.ecam_feltypaede_mode = True
        push_line = is_feltypaede_push_line(line) or line.upper().startswith("PUSH;")
        runtime.ecam_push_mode = push_line
        runtime.ecam_firmware_version = (
            "Feltypaede 3.0 push" if push_line else "Feltypaede"
        )
        runtime.hardware_ready = True
        now = time.monotonic()
        if runtime.module_name == "PED-ECAM-SW":
            if ECAM_STARTUP_DURATION_SEC > 0 and runtime.ecam_hw_test_until <= now:
                runtime.ecam_hw_test_until = now + ECAM_STARTUP_DURATION_SEC
                runtime.ecam_startup_started_at = 0.0
                runtime.led_bit_state.clear()
                runtime.sr_mask = 0
        else:
            runtime.led_bit_state.clear()
            runtime.sr_mask = 0
        mode_txt = "Push-Protokoll (<5 ms)" if push_line else "Text-Protokoll"
        if runtime.module_name == "Chrono":
            self.log_message.emit(
                f"Chrono: Firmware bereit ({mode_txt}) — Display aktiv "
                "(nicht ECAM; IDENT ggf. nachgereicht).",
                "ok",
            )
            port = self._serial_ports.get(board_id)
            if port is not None:
                try:
                    guarded_write_nowait(port, b"VER;\nREQ;\n")
                except Exception:
                    pass
        else:
            self.log_message.emit(
                f"{runtime.module_name}: Feltypaede-Firmware erkannt "
                f"(Status ohne IDENT) — {mode_txt}.",
                "ok",
            )
        if runtime.module_name == "PED-ECAM-SW":
            self._warn_ecam_wasm_missing()
            if ECAM_STARTUP_DURATION_SEC > 0:
                self.log_message.emit(
                    "PED-ECAM-SW: Starttest — alle Korry-LEDs + Backlight durchblinken.",
                    "info",
                )
            else:
                self._force_ecam_pwm_on(board_id)
        elif _is_acp_module(runtime.module_name):
            runtime.acp_connect_at = time.monotonic()
            runtime.acp_backlight_init_done = False
            runtime.acp_led_sync_due_at = time.monotonic() + 0.35
            runtime.acp_ped_low_logged = False
            runtime.acp_connect_hold_logged = False
            self._acp_hold_backlight_on(board_id)
            self._setup_acp_annu_output_push()
            self._setup_output_lvar_push()
            self._after_panels_attached(single_board_id=board_id)
        elif runtime.module_name == "Chrono":
            runtime.splash_cleared = True
            runtime.splash_clear_at = 0.0
            setattr(runtime, "chrono_isr_broken", False)
            self._chrono_sync_backlight(board_id, force=True)
            self._chrono_ensure_clock_lvars()
            self._ensure_board_output_lvars_subscribed(board_id)
            self._setup_output_lvar_push()
            self.log_message.emit(
                "Chrono: Sim-Sync aktiv (N_/S_MIP_CLOCK_* live).",
                "ok",
            )
            if self._lvars:
                self._refresh_chrono_displays(board_id, force=True)
            self.pcb_active_changed.emit(board_id, True)
        elif runtime.module_name == "Autobrake":
            runtime.splash_cleared = True
            self._autobrake_sync_backlight(board_id, force=True)
            self.pcb_active_changed.emit(board_id, True)
        else:
            self._send_ecam_pwm(board_id, ECAM_DEFAULT_BL_PWM, ECAM_DEFAULT_AN_PWM)

    def _ecam_chain_ghost_blocks_bit(
        self,
        runtime: BoardRuntime,
        bit: int,
        pressed: bool,
        now: float,
    ) -> bool:
        """True = Eingang ignorieren (Rauschen auf unbelegtem ISR-Bit 24)."""
        if bit not in ECAM_CHAIN_GHOST_BITS:
            return False
        if now < runtime.feltypaede_ghost_suppress_until:
            return True
        if not pressed:
            runtime.feltypaede_bit_saw_low[bit] = True
            return True
        if (runtime.feltypaede_idle_mask >> bit) & 1:
            return True
        if not runtime.feltypaede_bit_saw_low.get(bit, False):
            return True
        self_at = runtime.feltypaede_ghost_edge_at.get(bit, 0.0)
        runtime.feltypaede_ghost_edge_at[bit] = now
        if self_at and (now - self_at) < ECAM_CHAIN_GHOST_DEBOUNCE_SEC:
            return True
        runtime.feltypaede_ghost_suppress_until = now + ECAM_CHAIN_GHOST_SUPPRESS_SEC
        if not runtime.feltypaede_ghost_warned:
            runtime.feltypaede_ghost_warned = True
            self.log_message.emit(
                "PED-ECAM-SW: Rauschen auf ISR-Kette (Bit 24) — "
                "Geistereingang blockiert. Chain-Kabel prüfen.",
                "warn",
            )
        return True

    def _ecam_chain_crosstalk_blocks_bit(
        self,
        runtime: BoardRuntime,
        bit: int,
        pressed: bool,
        now: float,
    ) -> bool:
        """Nach einem Tastendruck kurz andere Bits ignorieren (Ketten-Übersprechen)."""
        if not pressed:
            return False
        last_at = runtime.ecam_chain_press_at
        if last_at <= 0:
            return False
        if bit == runtime.ecam_chain_press_bit:
            return False
        return (now - last_at) < ECAM_CHAIN_CROSSTALK_SEC

    def _handle_feltypaede_status_line(self, board_id: str, line: str) -> None:
        runtime = self._runtimes.get(board_id)
        if not runtime:
            return
        if _is_acp_module(runtime.module_name):
            self._acp_note_hw_revision(runtime, line)
        if runtime.module_name not in _FELTYPAEDE_PANELS and runtime.module_name != "Hyd Fuel" and runtime.module_name != "ATC-TCAS":
            return
        if not runtime.hardware_ready:
            if runtime.module_name == "ATC-TCAS":
                self._on_maq_atc_board_ready(
                    board_id,
                    line if "IDENT:" in line.upper() else "IDENT:ATC, v1.1 MAQ;",
                )
            else:
                # Ghost-/Cross-Talk-Schutz: SPEED-BRAKE ohne IDENT nicht freischalten.
                # Sonst kann ein fremder COM-Stream den Hebel dauerhaft bewegen.
                if (
                    runtime.module_name == "SPEED-BRAKE"
                    and not is_feltypaede_ident_line(line)
                ):
                    return
                self._ensure_feltypaede_board_ready(board_id, line)
        if not runtime.ecam_feltypaede_mode:
            runtime.ecam_feltypaede_mode = True
            runtime.ecam_firmware_version = "Feltypaede"
        if is_feltypaede_push_line(line) and not runtime.ecam_push_mode:
            runtime.ecam_push_mode = True
            runtime.ecam_firmware_version = "Feltypaede 3.0 push"

        if not runtime.feltypaede_status_seen:
            runtime.feltypaede_status_seen = True
            self.log_message.emit(
                f"{runtime.module_name}: Status empfangen — Tasten/Pots werden ausgewertet.",
                "ok",
            )
            # Einige Feltypaede-Firmwarestände senden früh Status ohne sauberes IDENT.
            # UI trotzdem sofort als aktiv markieren.
            self.pcb_active_changed.emit(board_id, True)
            if _is_acp_module(runtime.module_name):
                runtime.acp_backlight_init_done = False

        mask = parse_input_mask(line)
        if mask is not None:
            now = time.monotonic()
            if runtime.ecam_hw_test_until > now:
                runtime.feltypaede_input_state = mask
                return
            if not runtime.feltypaede_idle_learned:
                runtime.feltypaede_idle_mask = mask
                runtime.feltypaede_idle_learned = True
                runtime.feltypaede_input_state = mask
                runtime.feltypaede_inputs_initialized = True
                for bit in range(32):
                    if not ((mask >> bit) & 1):
                        runtime.feltypaede_bit_saw_low[bit] = True
                active = [bit for bit in range(32) if (mask >> bit) & 1]
                if runtime.module_name == "Chrono":
                    # Chrono.mfmc GPIO: Bit=1 = Taste/Schalter gedrückt (Pullup).
                    self.log_message.emit(
                        f"Chrono: Tasten/Schalter 0x{mask:08X} "
                        f"(aktiv: {active or 'keine'}) — GPIO 0–7.",
                        "info",
                    )
                    # ET-Drehschalter-Iststand einmal syncen (kein Tasten-Spam).
                    self._chrono_sync_et_from_mask(board_id, mask, force_sim=True)
                    self._refresh_chrono_displays(board_id, force=True)
                else:
                    self.log_message.emit(
                        f"{runtime.module_name}: ISR-Kette 0x{mask:08X} "
                        f"(aktive Bits: {active or 'keine'}) — Kett kabel prüfen wenn "
                        f"Tasten/LEDs tot, Potis OK.",
                        "info",
                    )
                if runtime.module_name == "PED-ECAM-SW":
                    stuck = {
                        bit
                        for bit in ECAM_BUTTON_ISR_BITS
                        if (mask >> bit) & 1
                    }
                    runtime.ecam_idle_stuck_button_bits = frozenset(stuck)
                    if stuck:
                        self.log_message.emit(
                            f"PED-ECAM-SW: ISR-Bits dauerhaft HIGH ignoriert "
                            f"(Kett-Rauschen): {sorted(stuck)}",
                            "warn",
                        )
                    applied = self._init_ecam_switch_positions(board_id, mask)
                    runtime.ecam_switches_initialized = applied
                elif _is_acp_module(runtime.module_name):
                    # z.B. 0x00000404 → Bits 2+10 (VHF3/INTSW) schwimmen HIGH
                    stuck = {bit for bit in range(32) if (mask >> bit) & 1}
                    runtime.acp_idle_stuck_button_bits = frozenset(stuck)
                    if stuck:
                        self.log_message.emit(
                            f"{runtime.module_name}: ISR-Bits dauerhaft HIGH ignoriert "
                            f"(Kett-Rauschen): {sorted(stuck)} — Kabel prüfen.",
                            "warn",
                        )
                # Kein sofortiges Schreiben der Rotary-LVars — erst nach ECAM_ROTARY_STABLE_SEC,
                # sonst flackern EIS-DMC/ND im Sim bei instabilem erstem ISR-Read.
            previous = runtime.feltypaede_input_state
            changed = previous ^ mask
            bits_high = bin(mask & 0xFFFFFFFF).count("1")
            bits_changed = bin(changed & 0xFFFFFFFF).count("1")
            # Chrono: kein Flachband. Idle oft 0xFFFFFFFF (offene SR) — normal,
            # Tasten aktiv-low. Niemals als „defekt“ latchen / Tasten stoppen.
            if runtime.module_name == "Chrono":
                setattr(runtime, "chrono_isr_broken", False)
            elif (
                (
                    mask == 0xFFFFFFFF
                    or bits_high >= 20
                    or (bits_changed >= 4 and bits_high >= 8)
                )
                and changed != 0
            ):
                runtime.feltypaede_input_state = mask
                flood_key = f"isr-flood:{board_id}"
                if now - self._unmapped_log_at.get(flood_key, 0.0) >= 30.0:
                    self._unmapped_log_at[flood_key] = now
                    self.log_message.emit(
                        f"{runtime.module_name}: ISR-Rauschen "
                        f"(high={bits_high}, Δ={bits_changed}) — Kettkabel/"
                        "Flachband prüfen (Tasten-Spam unterdrückt).",
                        "warn",
                    )
                return
            is_ecam = runtime.module_name == "PED-ECAM-SW"
            ecam_primary_press: int | None = None
            if is_ecam:
                press_candidates = [
                    bit
                    for bit in range(32)
                    if (changed >> bit) & 1
                    and bit in ECAM_BUTTON_ISR_BITS
                    and bit not in ECAM_SWITCH_ISR_BITS
                    and bool((mask >> bit) & 1)
                ]
                if press_candidates:
                    ecam_primary_press = min(press_candidates)
                    runtime.ecam_chain_press_bit = ecam_primary_press
                    runtime.ecam_chain_press_at = now
            is_maq_atc = runtime.module_name == "ATC-TCAS" and runtime.tcas_maq_mode
            if is_maq_atc and self._tcas_suppress_due_to_pedestal_crosstalk():
                runtime.feltypaede_input_state = mask
                return
            if (
                runtime.module_name in PEDESTAL_CROSSTALK_PANELS
                and self._suppress_panel_inputs_due_to_crosstalk(board_id)
            ):
                runtime.feltypaede_input_state = mask
                return
            # Chrono: eigene GPIO-Logik (Bounce-Schutz, ET Level-Sync).
            if runtime.module_name == "Chrono":
                self._chrono_process_gpio_mask(
                    board_id, mask, previous, changed, now
                )
                runtime.feltypaede_input_state = mask
                return
            for bit in range(32):
                if not ((changed >> bit) & 1):
                    continue
                pressed = bool((mask >> bit) & 1)
                if is_ecam and bit in ECAM_SWITCH_ISR_BITS:
                    # Drehschalter: nur _sync_ecam_rotary_groups (kein Einzel-Bit
                    # action_on — sonst falsche Werte bei Übergang/Mehrfach-Bit).
                    continue
                if is_ecam and bit in ECAM_BUTTON_ISR_BITS and not pressed:
                    continue
                if is_ecam and bit in runtime.ecam_idle_stuck_button_bits:
                    continue
                if (
                    _is_acp_module(runtime.module_name)
                    and bit in runtime.acp_idle_stuck_button_bits
                ):
                    # Erst nach sauberem LOW wieder freigeben (sonst Geister-Spam).
                    if not pressed:
                        runtime.acp_idle_stuck_button_bits = frozenset(
                            b for b in runtime.acp_idle_stuck_button_bits if b != bit
                        )
                        runtime.feltypaede_bit_saw_low[bit] = True
                    continue
                if is_ecam and bit not in ECAM_BUTTON_ISR_BITS:
                    continue
                if is_maq_atc:
                    if bit in MAQ_ATC_SHIFTER_BITS:
                        pressed = bool((mask >> bit) & 1)
                        last_at = runtime.feltypaede_bit_last_at.get(bit, 0.0)
                        if now - last_at < FELTYPAEDE_BIT_DEBOUNCE_SEC:
                            continue
                        runtime.feltypaede_bit_last_at[bit] = now
                        self._emit_shifter_input(board_id, bit, pressed)
                        continue
                    direct = MAQ_ATC_DIRECT_BITS.get(bit)
                    if direct:
                        pressed = bool((mask >> bit) & 1)
                        last_at = runtime.feltypaede_bit_last_at.get(bit, 0.0)
                        if now - last_at < FELTYPAEDE_BIT_DEBOUNCE_SEC:
                            continue
                        runtime.feltypaede_bit_last_at[bit] = now
                        self._emit_direct_button(board_id, direct, pressed)
                    continue
                if not is_ecam:
                    shifter_name = f"InputShifter:{bit}"
                    resolved_shifter = _resolve_hardware_name(shifter_name)
                    if runtime.module_name == "Hyd Fuel":
                        resolved_shifter = HYD_FUEL_SHIFTER_ALIASES.get(
                            shifter_name, resolved_shifter
                        )
                    acp_shifter_name = ""
                    if _is_acp_module(runtime.module_name):
                        # ACP mappings are stored as ACP1-IN:x / ACP2-IN:x, not InputShifter:x.
                        acp_shifter_name = (
                            f"{_acp_runtime_prefix(runtime.module_name)}-IN:{bit}"
                        )
                    if (
                        shifter_name not in runtime.input_index
                        and resolved_shifter not in runtime.input_index
                        and (not acp_shifter_name or acp_shifter_name not in runtime.input_index)
                    ):
                        continue
                if (
                    is_ecam
                    and pressed
                    and ecam_primary_press is not None
                    and bit != ecam_primary_press
                ):
                    continue
                if is_ecam and self._ecam_chain_ghost_blocks_bit(runtime, bit, pressed, now):
                    continue
                if is_ecam and self._ecam_chain_crosstalk_blocks_bit(runtime, bit, pressed, now):
                    continue
                last_at = runtime.feltypaede_bit_last_at.get(bit, 0.0)
                bit_debounce = (
                    ACP_BUTTON_DEBOUNCE_SEC
                    if _is_acp_module(runtime.module_name)
                    else FELTYPAEDE_BIT_DEBOUNCE_SEC
                )
                if now - last_at < bit_debounce:
                    continue
                runtime.feltypaede_bit_last_at[bit] = now
                if is_ecam and pressed and bit == ecam_primary_press:
                    self._ecam_local_led_feedback(
                        board_id, f"InputShifter:{bit}", True
                    )
                self._emit_shifter_input(board_id, bit, pressed)
            if runtime.module_name == "PED-ECAM-SW":
                self._sync_ecam_rotary_groups(board_id, mask, previous, changed, now)
            runtime.feltypaede_input_state = mask

        if _is_acp_module(runtime.module_name):
            now = time.monotonic()
            # Soft-Recovery mit Backlight/LED-Burst entfernt: blockierte den COM-
            # Port (Write-Timeout) und stoppte MUX-Forwarding nachdem RMP-Encoder
            # den Bridge-Thread kurz belastet hatte. Stall → nur leichtes REQ.
            mux_values: dict[int, int] = {}
            for match in re.finditer(r"MUX(\d+):(\d+)", line, re.IGNORECASE):
                try:
                    ch = int(match.group(1))
                    raw = int(match.group(2))
                except ValueError:
                    continue
                if 1 <= ch <= 15:
                    mux_values[ch] = raw
            # Manche ACP-Frames starten abgeschnitten mit "11:0000;MUX12:..."
            # -> den ersten nackten Kanal ebenfalls akzeptieren.
            lead = re.match(r"^\s*(\d+):(\d+)", line)
            if lead:
                try:
                    ch = int(lead.group(1))
                    raw = int(lead.group(2))
                except ValueError:
                    ch = 0
                    raw = 0
                if 1 <= ch <= 15:
                    mux_values[ch] = raw
            if mux_values:
                self._acp_seed_mux_baselines(board_id, runtime, mux_values)
            touch_set = self._acp_mux_channels_with_real_delta(
                board_id, mux_values, runtime
            )
            if not touch_set:
                self._acp_track_mux_idle_baseline(board_id, runtime, mux_values)
                self._acp_log_mux_probe(board_id, runtime, mux_values, touch_set=touch_set)
            for ch, raw in sorted(mux_values.items()):
                if ch not in touch_set:
                    continue
                self._emit_analog_input(
                    board_id,
                    f"{_acp_runtime_prefix(runtime.module_name)}-MUX:{ch}",
                    raw,
                )
            if touch_set:
                self._flush_acp_wasm_writes(min_flushes=min(6, max(2, len(touch_set))))
            if mux_values and touch_set:
                signature = ";".join(f"{k}:{mux_values[k]}" for k in sorted(mux_values)[:8])
                self._acp_last_signature[runtime.module_name] = (board_id, signature, now)
                # MUX-Aktivität = Panel lebt — kein Soft-Stall / kein REQ-Flood nötig.
                self._acp_last_valid_event_at[runtime.module_name] = now
                other_source = "ACP-FO" if runtime.module_name == "ACP" else "ACP"
                other = self._acp_last_signature.get(other_source)
                if other:
                    other_board, other_sig, other_at = other
                    if other_board != board_id and other_sig == signature and (now - other_at) < 0.05:
                        self.log_message.emit(
                            f"{runtime.module_name}: Input Source Guard — möglicher ACP-Crosstalk erkannt.",
                            "warn",
                        )
                # STATUS nur selten nachfordern — nicht alle 1.5s, sonst Write-Timeouts.
                last_button_at = max(runtime.button_last_at.values(), default=0.0)
                rearm_gap = now - self._acp_input_rearm_at.get(runtime.module_name, 0.0)
                if (last_button_at <= 0.0 or (now - last_button_at) > 8.0) and rearm_gap > 5.0:
                    self._acp_input_rearm_at[runtime.module_name] = now
                    self._send_command_to_serial(board_id, "REQ;\nSTATE:01;\n")
            for enc_match in re.finditer(r"ENC(\d+):([^;]+)", line, re.IGNORECASE):
                try:
                    enc_idx = int(enc_match.group(1))
                    token = str(enc_match.group(2) or "").strip().upper()
                except ValueError:
                    continue
                if enc_idx <= 0:
                    continue
                if token in {"CW", "+", "+1", "RIGHT", "R"}:
                    enc_dir = 1
                elif token in {"CCW", "-", "-1", "LEFT", "L"}:
                    enc_dir = -1
                else:
                    try:
                        enc_dir = int(float(token))
                    except ValueError:
                        continue
                if enc_dir == 0:
                    continue
                payload = json.dumps(
                    {"device": f"ENC{enc_idx}", "dir": enc_dir},
                    separators=(",", ":"),
                )
                self._handle_input_line(payload, board_id)

        if runtime.module_name == "PED-ECAM-SW":
            pot_values = parse_pot_values(line)
            if "POT1" in pot_values:
                self._emit_analog_input(board_id, "Upper", pot_values["POT1"])
            if "POT2" in pot_values:
                self._emit_analog_input(board_id, "Lower", pot_values["POT2"])

    def _apply_ecam_switch_lvar(
        self,
        runtime: BoardRuntime,
        lvar: str,
        value: float,
        cache_attr: str,
        label: str,
    ) -> bool:
        int_val = int(value)
        if getattr(runtime, cache_attr) == int_val:
            return False
        key = lvar if str(lvar).startswith("L:") else f"L:{lvar}"
        if not self._set_fenix_lvar(key, value):
            self.log_message.emit(
                f"PED-ECAM-SW: Switch {label}={int_val} — "
                f"WASM/LVar {key} schreiben fehlgeschlagen",
                "warn",
            )
            return False
        setattr(runtime, cache_attr, int_val)
        self.log_message.emit(f"Sim >>> PED-ECAM-SW/{label}={int_val}", "ok")
        return True

    @staticmethod
    def _resolve_ecam_rotary_value(
        group: dict[str, object],
        mask: int,
        changed: int = 0,
        ghost_mask: int = 0,
    ) -> float | None:
        bits: tuple[int, ...] = group["bits"]  # type: ignore[assignment]
        values: dict[int, float] = group["values"]  # type: ignore[assignment]
        middle_value = group.get("middle_value")
        group_mask = sum(1 << bit for bit in bits)

        if changed:
            changed_in_group = changed & group_mask
            rising = [
                bit
                for bit in bits
                if (changed_in_group >> bit) & 1 and (mask >> bit) & 1
            ]
            if len(rising) == 1:
                return float(values[rising[0]])

        active = [
            bit
            for bit in bits
            if (mask >> bit) & 1 and not ((ghost_mask >> bit) & 1)
        ]
        if len(active) == 1:
            return float(values[active[0]])
        if len(active) > 1:
            if changed:
                changed_active = [
                    bit for bit in active if (changed >> bit) & 1
                ]
                if len(changed_active) == 1:
                    return float(values[changed_active[0]])
            return None
        if middle_value is not None:
            return float(middle_value)
        return None

    def _sync_ecam_rotary_groups(
        self,
        board_id: str,
        mask: int,
        previous: int,
        changed: int,
        now: float,
    ) -> None:
        runtime = self._runtimes.get(board_id)
        if not runtime:
            return
        switch_changed = changed & ECAM_SWITCH_MASK
        if not switch_changed:
            return
        log_key = f"ecam:switch:{board_id}"
        if now - self._unmapped_log_at.get(log_key, 0.0) >= 0.35:
            self._unmapped_log_at[log_key] = now
            bits = [bit for bit in range(32) if (switch_changed >> bit) & 1]
            self.log_message.emit(
                f"PED-ECAM-SW: Switch-ISR geändert Bits {bits} "
                f"(Maske 0x{mask:08X})",
                "info",
            )
        for group in ECAM_ROTARY_GROUPS:
            name = str(group["name"])
            group_mask = ECAM_ROTARY_MASKS[name]
            if not (switch_changed & group_mask):
                continue

            packed = mask & group_mask
            if runtime.ecam_rotary_stable_mask.get(name) != packed:
                runtime.ecam_rotary_stable_mask[name] = packed
                runtime.ecam_rotary_stable_since[name] = now

            since = runtime.ecam_rotary_stable_since.get(name, now)
            rising_in_group = [
                bit
                for bit in group["bits"]  # type: ignore[misc]
                if (switch_changed >> int(bit)) & 1 and (mask >> int(bit)) & 1
            ]
            falling_in_group = [
                bit
                for bit in group["bits"]  # type: ignore[misc]
                if (switch_changed >> int(bit)) & 1 and not ((mask >> int(bit)) & 1)
            ]
            # Drehschalter: genau ein Bit steigt an (Position gewechselt).
            instant = len(rising_in_group) == 1 and len(falling_in_group) >= 1
            if not instant and len(rising_in_group) == 1 and not falling_in_group:
                instant = True
            if not instant and (now - since) < ECAM_ROTARY_STABLE_SEC:
                continue

            value = self._resolve_ecam_rotary_value(
                group, mask, switch_changed, runtime.ecam_switch_ghost_mask
            )
            if value is None:
                none_key = f"ecam:sw-none:{board_id}:{name}"
                if now - self._unmapped_log_at.get(none_key, 0.0) >= 1.5:
                    self._unmapped_log_at[none_key] = now
                    active = [
                        bit
                        for bit in group["bits"]  # type: ignore[misc]
                        if (mask >> int(bit)) & 1
                    ]
                    self.log_message.emit(
                        f"PED-ECAM-SW: Switch {name} — kein eindeutiger "
                        f"Stand (aktive Bits {active or 'keine'})",
                        "warn",
                    )
                continue

            cache_attr = str(group["cache"])
            int_val = int(value)
            if getattr(runtime, cache_attr) == int_val:
                continue
            last_apply = runtime.ecam_rotary_last_apply_at.get(name, 0.0)
            if now - last_apply < ECAM_ROTARY_REAPPLY_SEC:
                continue

            if self._apply_ecam_switch_lvar(
                runtime,
                str(group["lvar"]),
                value,
                cache_attr,
                name,
            ):
                runtime.ecam_rotary_last_apply_at[name] = now
                for bit in rising_in_group:
                    runtime.ecam_switch_ghost_mask &= ~(1 << int(bit))
                self.log_message.emit(
                    f"HW <<< PED-ECAM-SW/{name} → {int_val}",
                    "info",
                )

    def _init_ecam_switch_positions(self, board_id: str, mask: int) -> bool:
        """Idle-Maske lernen — Geister-Bits markieren, Sim NICHT beschreiben."""
        runtime = self._runtimes.get(board_id)
        if not runtime:
            return False
        ghost_mask = 0
        for group in ECAM_ROTARY_GROUPS:
            bits: tuple[int, ...] = group["bits"]  # type: ignore[assignment]
            values: dict[int, float] = group["values"]  # type: ignore[assignment]
            active = [bit for bit in bits if (mask >> bit) & 1]
            if len(active) > 1:
                resolved = self._resolve_ecam_rotary_value(group, mask)
                if resolved is not None:
                    good = {
                        bit
                        for bit in active
                        if float(values[bit]) == float(resolved)
                    }
                    for bit in active:
                        if bit not in good:
                            ghost_mask |= 1 << bit
                else:
                    for bit in active[1:]:
                        ghost_mask |= 1 << bit
            elif len(active) == 0 and group.get("middle_value") is not None:
                pass
        runtime.ecam_switch_ghost_mask = ghost_mask
        if ghost_mask:
            bits = [bit for bit in range(32) if (ghost_mask >> bit) & 1]
            self.log_message.emit(
                f"PED-ECAM-SW: Drehschalter-Geisterbits ignoriert: {bits}",
                "info",
            )
        runtime.ecam_switches_initialized = True
        return bool(ghost_mask)

    def _emit_shifter_input(self, board_id: str, bit: int, pressed: bool) -> None:
        runtime = self._runtimes.get(board_id)
        if runtime and runtime.module_name in PEDESTAL_CROSSTALK_PANELS:
            self._note_pedestal_crosstalk_activity(board_id)
        import json

        payload = json.dumps(
            {"device": f"InputShifter:{bit}", "state": 1 if pressed else 0},
            separators=(",", ":"),
        )
        self._handle_input_line(payload, board_id)

    def _emit_analog_input(self, board_id: str, device_name: str, raw_value: int) -> None:
        runtime = self._runtimes.get(board_id)
        if runtime and runtime.module_name in PEDESTAL_CROSSTALK_PANELS:
            self._note_pedestal_crosstalk_activity(board_id)
        import json

        payload = json.dumps(
            {"device": device_name, "value": int(raw_value)},
            separators=(",", ":"),
        )
        self._handle_input_line(payload, board_id)

    def _on_board_ready(self, board_id: str, line: str) -> None:
        runtime = self._runtimes.get(board_id)
        if not runtime or board_id not in self._serial_ports:
            return

        if runtime.hardware_ready:
            return

        panel_name = normalize_panel_name(_parse_ready_panel(line))
        if panel_name and not panel_matches_board_module(
            panel_name, runtime.module_name
        ):
            self.log_message.emit(
                f"Falscher COM-Port: erwartet „{runtime.module_name}“, "
                f"Firmware meldet „{panel_name}“. Bitte COM-Port neu zuweisen.",
                "error",
            )
            self._disconnect_serial(board_id, "Falsches Panel auf COM-Port")
            return

        fw_version = _parse_ready_fw_version(line)
        if runtime.module_name == "ATC-TCAS":
            runtime.tcas_maq_mode = False
        if runtime.module_name == "PED-ECAM-SW":
            runtime.ecam_firmware_version = fw_version
            if fw_version and fw_version < "2.4" and not runtime.ecam_feltypaede_mode:
                self.log_message.emit(
                    f"PED-ECAM-SW: Firmware {fw_version} — bitte v2.4 flashen "
                    "(JSON-Protokoll) oder Feltypaede ECAM.ino nutzen.",
                    "warn",
                )
        runtime.hardware_ready = True
        runtime.disco_active = False
        if panel_name:
            self._publish_hardware_identity(board_id, line, runtime.module_name)
        self._wake_panel(board_id)
        if runtime.module_name == "ATC-TCAS":
            if not runtime.splash_cleared:
                self._send_splash_clear(board_id)
                runtime.splash_cleared = True
            self._subscribe_tcas_sim_lvars()
            runtime.tcas_msfs_flag_sent = -1
            self._sync_tcas_msfs_flags(force=True)
            self._poll_tcas_power()
            # WICHTIG: Das Zuruecksetzen des Boot-Anzeigemusters (haengendes
            # "8.8.8.8") ist ein reiner Hardware-/Display-Reset des Panels
            # selbst und hat NICHTS mit dem simulierten AC-Bus der Fenix-
            # Avionik zu tun. Bisher lief die komplette Recovery- und Resync-
            # Planung NUR, wenn _tcas_ac_powered() in genau diesem Moment True
            # zurueckgab -- und die liefert False, solange self._lvars noch
            # nicht gesetzt ist (z. B. wenn WASM/Bridge im selben Sekundenbruch-
            # teil verbinden wie das TCAS-Panel, siehe Startup-Logs). War das
            # einmal verpasst, blieb "8.8.8.8" fuer die ganze Sitzung stehen,
            # weil _tcas_startup_resync_due_at nie gesetzt wurde und damit auch
            # der periodische Retry in _poll_tcas_displays() nie anlief.
            # Fix: Recovery/Resync-Planung IMMER ausfuehren; nur die
            # Rotary-LED-Sync (die echte Avionik-Zustaende spiegelt) bleibt an
            # den Avionik-Power-Status gekoppelt.
            ac_powered = self._tcas_ac_powered(board_id)
            runtime.tcas_lighting_confirmed = False
            runtime.tcas_bl_hold_logged = False
            # Kein Power-Cycle beim Connect — stört RMP/ACP-USB. Erst Squawk sync.
            self._prime_tcas_hardware(board_id)
            runtime.last_display_text.clear()
            runtime.tcas_disp_pending_text = ""
            runtime.tcas_hw_ack_text = ""
            self._send_splash_clear(board_id)
            self._force_tcas_squawk_sync(board_id)
            self._schedule_tcas_display_burst(board_id, seconds=2.0)
            if ac_powered:
                self._sync_tcas_rotary_leds(board_id, force=True)
            now_tcas = time.monotonic()
            runtime.tcas_display_stuck_boot = True
            runtime.tcas_display_stuck_since = now_tcas
            self._tcas_startup_resync_due_at[board_id] = now_tcas + 2.5
            self._tcas_startup_resync_attempts[board_id] = 0
            self.log_message.emit(
                f"{runtime.module_name}: MSFS-Synchronisation aktiv.",
                "ok",
            )
        if _is_acp_module(runtime.module_name):
            # Fresh connect/start: erst nach erstem echten Event Stall-Recovery erlauben.
            self._acp_last_valid_event_at[runtime.module_name] = 0.0
            self._acp_stall_recovered_at[runtime.module_name] = 0.0
            runtime.acp_mux_baselines_seeded = False
            runtime.acp_connect_at = time.monotonic()
        extra = f" (FW {fw_version})" if fw_version else ""
        fw_seat_label = _parse_ready_seat_label(line)
        fw_pilot_seat = _parse_ready_pilot_seat(line)
        pilot_seat, seat_label = _resolve_board_seat(
            runtime, fw_pilot_seat, fw_seat_label
        )
        seat_extra = ""
        if seat_label:
            seat_extra = f" — {seat_label}"
        elif pilot_seat:
            seat_extra = f" — {pilot_seat}"
        self.log_message.emit(
            f"{runtime.module_name}: Hardware bereit{extra}{seat_extra} — "
            "MSFS-Daten werden synchronisiert.",
            "ok",
        )
        if fw_version:
            self._warn_unexpected_panel_firmware(
                board_id, runtime.module_name, fw_version
            )
        if pilot_seat or seat_label:
            self.board_seat_changed.emit(board_id, pilot_seat, seat_label)
        if runtime.module_name == "PED-ECAM-SW":
            runtime.ecam_hw_test_until = 0.0
            runtime.ecam_startup_started_at = 0.0
            self._warn_ecam_wasm_missing()
            isr = _parse_ready_isr(line)
            if isr is not None:
                active_bits = bin(isr & 0xFFFFFFFF).count("1")
                runtime.ecam_isr_suspect = active_bits > 6
                if active_bits > 6:
                    self.log_message.emit(
                        f"PED-ECAM-SW: Input-Shift-Register verdächtig "
                        f"(isr=0x{isr & 0xFFFFFFFF:08X}, {active_bits} Bits HIGH) — "
                        "Firmware v2.3 flashen (active-low Fix) oder Verkabelung 74HC165 prüfen.",
                        "error",
                    )
                elif active_bits > 4:
                    self.log_message.emit(
                        f"PED-ECAM-SW: ISR Hinweis (isr=0x{isr & 0xFFFFFFFF:08X}) — "
                        "einzelne Leitungen prüfen.",
                        "warn",
                    )
            self.log_message.emit(
                "PED-ECAM-SW: Kurztest — HYD/FUEL/COND/DOOR-LEDs + Backlight blinken 2 s.",
                "info",
            )
        if runtime.module_name == "PED-WXR":
            self._apply_wxr_selectors(board_id)
            self._suppress_rmp_after_pedestal_panel_attach()
            if self._pedestal_ac_powered():
                if not runtime.wxr_backlight_init_done:
                    self._wxr_init_backlight(board_id)
                else:
                    self._wxr_sync_backlight(board_id, force=True)
            self.pcb_active_changed.emit(board_id, True)
        if _is_acp_module(runtime.module_name):
            now_acp = time.monotonic()
            runtime.input_suppress_until = now_acp + ACP_INPUT_GRACE_SEC
            runtime.button_edge_state.clear()
            runtime.button_last_at.clear()
            runtime.button_burst_at.clear()
            runtime.button_burst_suppress_until.clear()
            if not runtime.acp_backlight_init_done:
                self._acp_init_backlight(board_id)
            else:
                self._acp_sync_backlight(board_id, force=True)
            self.pcb_active_changed.emit(board_id, True)
        if runtime.module_name == "Hyd Fuel":
            self._hyd_fuel_sync_backlight(board_id, force=True)
            self._refresh_all_leds(board_id, force=True)
            self._flush_pwm_outputs(board_id)
            self.pcb_active_changed.emit(board_id, True)
        if runtime.module_name == "Chrono":
            runtime.splash_cleared = True
            runtime.splash_clear_at = 0.0
            self._chrono_sync_backlight(board_id, force=True)
            self._refresh_all_displays(board_id, force=True)
            self._refresh_all_leds(board_id, force=True)
            self._flush_pwm_outputs(board_id)
            self.pcb_active_changed.emit(board_id, True)
        if runtime.module_name == "Autobrake":
            self._autobrake_sync_backlight(board_id, force=True)
            self._refresh_all_leds(board_id, force=True)
            self._flush_pwm_outputs(board_id)
            self.pcb_active_changed.emit(board_id, True)
        if runtime.module_name == "SPEED-BRAKE":
            self.pcb_active_changed.emit(board_id, True)
        if _is_rmp_module(runtime.module_name) and board_id in self._serial_ports:
            # MAQ-RMP: nur über IDENT (v1.7) — JSON-ready ist Legacy/MobiFlight.
            if not runtime.rmp_maq_mode:
                self._rmp_request_ident(board_id, force=True)
                return
            runtime.rmp_power_on = True
            runtime.rmp_goodbye_until = 0.0
            now_rmp = time.monotonic()
            runtime.input_suppress_until = now_rmp + RMP_INPUT_GRACE_SEC
            runtime.rmp_mode_button_suppress_until = now_rmp + 1.2
            if not runtime.rmp_inputs_initialized:
                runtime.rmp_input_state = 0
                for bit, _ in runtime.led_mappings:
                    runtime.led_bit_state[bit] = 0
                self._rmp_force_outputs_off(board_id)
            runtime.rmp_backlight_init_done = False
            self._rmp_send_host_online(board_id, online=True)
            self._rmp_init_backlight(board_id)
            runtime.rmp_leds_synced = True
            if self._lvars:
                self._refresh_all_displays(board_id)
                self._refresh_all_leds(board_id, force=True)
                self._flush_pwm_outputs(board_id)
                self._rmp_poll_indicator_outputs(board_id)
        if runtime.module_name == "ATC-TCAS":
            try:
                major, *rest = fw_version.split(".")
                minor = int(rest[0]) if rest else 0
                is_bridge_fw = int(major) >= 2 and minor >= 1
            except (ValueError, IndexError):
                is_bridge_fw = False
            if not is_bridge_fw and not runtime.tcas_maq_mode:
                self.log_message.emit(
                    "ATC-TCAS: Alte/MAQ-Firmware erkannt — für Fenix Control Panel "
                    "bitte Bridge-FW 2.4 flashen (Tab „Firmware Flashen“ → Pro Micro → Build). "
                    "1.0.hex ist nur für MobiFlight.",
                    "warn",
                )
        if runtime.module_name == "ATC-TCAS":
            self._suppress_rmp_after_pedestal_panel_attach()

    def _flush_board_outputs(self, board_id: str) -> None:
        runtime = self._runtimes.get(board_id)
        if not runtime or board_id not in self._serial_ports:
            return
        if runtime.module_name == "ATC-TCAS" and runtime.tcas_fw_settings_active:
            return
        if runtime.module_name == "ATC-TCAS" and not self._pedestal_ac_powered():
            self._apply_tcas_backlight(board_id, force=True)
        if runtime.module_name == "ATC-TCAS" and runtime.tcas_maq_mode:
            self._sync_maq_atc_outputs(board_id, force=True)
            return
        if not self._lvars:
            return

        if runtime.module_name == "ATC-TCAS":
            self._apply_tcas_backlight(board_id, force=True)
            return

        if not self._lvars:
            return

        if _is_rmp_module(runtime.module_name):
            if not runtime.rmp_leds_synced:
                return
            for bit, mapping in runtime.led_mappings:
                new_val = self._rmp_resolve_led_bit(runtime, bit, mapping)
                if new_val is None:
                    continue
                runtime.led_bit_state[bit] = new_val
            self._send_rmp_sr(board_id)
            self._rmp_poll_indicator_outputs(board_id)
            self._flush_pwm_outputs(board_id)
            return

        for bit, mapping in runtime.led_mappings:
            output_value = _resolve_output_value(
                mapping, self._lvars, None, fast=False
            )
            runtime.led_bit_state[bit] = 1 if output_value else 0
        self._send_sr_mask(self._build_sr_mask(runtime), board_id)
        self._flush_pwm_outputs(board_id)

    def _flush_pwm_outputs(self, board_id: str) -> None:
        runtime = self._runtimes.get(board_id)
        if not runtime or board_id not in self._serial_ports:
            return
        if runtime.module_name == "Hyd Fuel":
            self._hyd_fuel_sync_backlight(board_id, force=True)
            return
        if runtime.module_name == "PED-ECAM-SW":
            self._ecam_sync_backlight(board_id, force=True)
            return
        if runtime.module_name == "PED-WXR":
            self._wxr_sync_backlight(board_id, force=True)
            return
        if runtime.module_name == "ATC-TCAS" and runtime.tcas_maq_mode:
            if self._lvars:
                for mapping in runtime.pwm_outputs:
                    output_value = _resolve_output_value(
                        mapping, self._lvars, self._simvars, fast=False
                    )
                    target = _normalize_output_pin(
                        mapping.pin or mapping.device or mapping.name
                    )
                    value = 0 if output_value is None else output_value
                    runtime.last_output_values[target] = value
            self._sync_maq_atc_outputs(
                board_id,
                online=self._lvars is not None,
            )
            return
        if runtime.module_name == "ATC-TCAS":
            self._apply_tcas_backlight(board_id, force=True)
            return
        if not self._lvars:
            return

        if _is_rmp_module(runtime.module_name) and not runtime.rmp_leds_synced:
            return

        for mapping in runtime.pwm_outputs:
            target = _normalize_output_pin(mapping.pin or mapping.device or mapping.name)
            if _is_rmp_module(runtime.module_name) and target in ("Backlight_BRT", "Backlight_Brt"):
                continue
            output_value = _resolve_output_value(
                mapping, self._lvars, self._simvars, fast=False
            )
            if runtime.module_name == "PED-ECAM-SW":
                value = _ecam_clamp_pwm(target, output_value)
            else:
                value = 0 if output_value is None else output_value
            runtime.last_output_values[target] = value
            self._send_pwm(target, value, board_id)

    def _refresh_all_leds(self, board_id: str, *, force: bool = False) -> None:
        runtime = self._runtimes.get(board_id)
        if not runtime:
            return
        if board_id not in self._serial_ports:
            if not (
                _is_acp_module(runtime.module_name)
                and self._acp_sidecar_reachable(board_id, runtime)
            ):
                return

        if runtime.module_name == "ATC-TCAS":
            if runtime.tcas_maq_mode:
                self._sync_maq_atc_outputs(board_id, force=force)
                return
            if not self._lvars:
                return
            self._apply_tcas_backlight(board_id, force=force)
            return

        if runtime.module_name == "PED-ECAM-SW" and not self._lvars:
            if force:
                self._force_ecam_pwm_on(board_id)
                self._sync_ecam_pedestal_lighting(board_id)
            return

        if runtime.module_name == "PED-ECAM-SW" and not self._ecam_wasm_leds_ready():
            if force:
                self._force_ecam_pwm_on(board_id)
                self._sync_ecam_pedestal_lighting(board_id)
            return

        if not self._lvars:
            return

        if runtime.module_name == "PED-WXR":
            return

        if _is_rmp_module(runtime.module_name) and not runtime.rmp_leds_synced and not force:
            if _rmp_panel_powered(runtime):
                runtime.rmp_leds_synced = True

        if _is_acp_module(runtime.module_name):
            if (
                self._acp_sidecar_owns_serial(board_id, runtime)
                and runtime.module_name in self._local_skip_modules
            ):
                return
            annu_active = self._acp_annu_active(runtime)
            ped_pct = _pedestal_int_lt_ped_percent(
                self._lvars, self._simvars, ped_only=True
            )
            self._acp_set_backlight_enable_bits(
                runtime,
                enabled=_tcas_ac_bus_powered(self._lvars)
                and (
                    ped_pct > TCAS_BACKLIGHT_CONFIRM_MIN_PCT or annu_active
                ),
            )
            self._acp_sync_annu_leds(board_id, runtime, force=force)
            return

        changed = False
        for bit, mapping in runtime.led_mappings:
            if _is_rmp_module(runtime.module_name):
                if not _rmp_panel_powered(runtime):
                    continue
                if not runtime.rmp_leds_synced:
                    runtime.rmp_leds_synced = True
                if bit in RMP_BLT_SR_BITS:
                    continue
                new_val = self._rmp_resolve_led_bit(runtime, bit, mapping)
                if new_val is None:
                    continue
            else:
                output_value = _resolve_output_value(
                    mapping,
                    self._lvars,
                    self._simvars if _is_acp_module(runtime.module_name) else None,
                    fast=False,
                )
                new_val = 1 if output_value else 0
            if runtime.led_bit_state.get(bit) != new_val:
                runtime.led_bit_state[bit] = new_val
                changed = True

        if changed or force:
            if _is_rmp_module(runtime.module_name):
                if not _rmp_panel_powered(runtime):
                    return
                self._rmp_ensure_blt_for_annunciators(board_id, runtime)
                self._send_rmp_sr(board_id)
                self._rmp_poll_indicator_outputs(board_id)
            elif _is_acp_module(runtime.module_name):
                bl = max(0, min(255, runtime.feltypaede_bl_pwm))
                an = max(0, min(255, runtime.feltypaede_an_pwm))
                mask = self._acp_build_sr_mask(runtime)
                #region debug-point D:acp-led-refresh-payload
                debug_event(
                    "acp.led_refresh.payload",
                    board_id=str(board_id),
                    force=bool(force),
                    mask=int(mask),
                    led1=int(mask & 0xFF),
                    led2=int((mask >> 8) & 0xFF),
                    led3=int((mask >> 16) & 0xFF),
                    led4=int((mask >> 24) & 0xFF),
                    bl=int(bl),
                    an=int(an),
                )
                #endregion
                payload = self._acp_format_sr_payload(runtime, bl=bl, an=an)
                self._send_command_to_serial(board_id, payload)
            elif runtime.module_name == "PED-ECAM-SW":
                self._ecam_sync_backlight(board_id, force=force or changed)
            else:
                self._send_sr_mask(self._build_sr_mask(runtime), board_id)

    def _build_sr_mask(self, runtime: BoardRuntime) -> int:
        # WXR: SR nur über _wxr_send_panel_backlight (kein _poll_leds-Crosstalk)
        if runtime.module_name == "PED-WXR":
            pwm = max(0, int(runtime.wxr_light_last_pwm))
            sr = 255 if runtime.wxr_blt_sr_enabled and pwm > 0 else 0
            runtime.sr_mask = sr
            return sr

        if _is_rmp_module(runtime.module_name):
            mask = 0
            for bit, value in runtime.led_bit_state.items():
                if value:
                    mask |= 1 << bit
            runtime.sr_mask = mask
            return mask

        if _is_acp_module(runtime.module_name):
            return self._acp_build_sr_mask(runtime)

        if runtime.module_name == "Hyd Fuel":
            # Hyd Fuel nutzt ein eigenständiges 32-bit SR-Layout.
            # Keine ECAM-Backlight-Bit-Overlays und kein High-Bit-Clearing anwenden.
            mask = 0
            for bit, value in runtime.led_bit_state.items():
                if bit < 0 or bit >= 32:
                    continue
                if value:
                    mask |= 1 << bit
            runtime.sr_mask = mask & 0xFFFFFFFF
            return runtime.sr_mask

        mask = 0
        for bit, value in runtime.led_bit_state.items():
            if bit >= ECAM_SR_BIT_COUNT:
                continue
            if value:
                mask |= 1 << bit
        if int(runtime.feltypaede_bl_pwm) >= ECAM_MIN_BL_PWM:
            mask |= ECAM_BACKLIGHT_MASK
        elif runtime.module_name == "PED-ECAM-SW":
            # Switching-Panel (Flachband): Backlight auch ohne PED-LT sichtbar halten
            mask |= ECAM_SWITCHING_BACKLIGHT_MASK
        else:
            for bit in range(16, ECAM_SR_BIT_COUNT):
                mask &= ~(1 << bit)
        mask &= (1 << ECAM_SR_BIT_COUNT) - 1
        runtime.sr_mask = mask
        return mask

    def _hyd_fuel_backlight_percent(self) -> float:
        if not self._lvars:
            return 0.0
        if not _tcas_ac_bus_powered(self._lvars):
            return 0.0
        # Hyd Fuel folgt OHD INTEG LT (Overhead Integral Lighting).
        ohd = _tcas_lvar_percent(self._lvars, "L:A_OH_LIGHTING_OVD")
        if ohd is not None:
            return max(0.0, min(100.0, float(ohd)))
        # Fallback nur falls OHD kurz nicht verfügbar ist.
        return _pedestal_int_lt_ped_percent(self._lvars, self._simvars, ped_only=True)

    def _hyd_fuel_sync_backlight(self, board_id: str, *, force: bool = False) -> None:
        runtime = self._runtimes.get(board_id)
        if not runtime or runtime.module_name not in OHP_BRIDGE_MODULES:
            return
        if board_id not in self._serial_ports:
            return
        # OHP-LIGHT: physisches Backlight = OVHD-Integ-Poti (nicht Sim-OVD überschreiben).
        pot_pwm = getattr(runtime, "ohp_integ_bl_pwm", None)
        if runtime.module_name == "OHP-LIGHT" and pot_pwm is not None:
            bl_pwm = max(0, min(255, int(pot_pwm)))
        else:
            percent = self._hyd_fuel_backlight_percent()
            bl_pwm = max(0, min(255, int(round(percent * 2.55))))
        # Wunsch: Annunciators NICHT mit OHP INTEG dimmen.
        # Daher festen Annunciator-PWM unabhängig vom Backlight verwenden.
        ann_pwm = HYD_FUEL_ANNUNCIATOR_FIXED_PWM
        payload = (
            (HYD_FUEL_BACKLIGHT_DEVICE, bl_pwm),
            (HYD_FUEL_ANNUNCIATOR_DEVICE, ann_pwm),
        )
        for device_name, pwm in payload:
            if not force and runtime.last_output_values.get(device_name) == pwm:
                continue
            runtime.last_output_values[device_name] = pwm
            self._send_device_pwm(device_name, pwm, board_id)

    def _ohp_light_apply_integ_backlight(
        self, board_id: str, raw_adc: int
    ) -> int:
        """OVHD Integ ADC → Backlight Brt PWM (Pico-Pot ~0..210, nicht 0..1023)."""
        runtime = self._runtimes.get(board_id)
        if not runtime or runtime.module_name != "OHP-LIGHT":
            return 0
        # Gleicher Maßstab wie Mapping /200 → volle Helligkeit im realen Hub
        pwm = max(0, min(255, int(round(int(raw_adc) * 255.0 / 200.0))))
        runtime.ohp_integ_bl_pwm = pwm
        if runtime.last_output_values.get(HYD_FUEL_BACKLIGHT_DEVICE) != pwm:
            runtime.last_output_values[HYD_FUEL_BACKLIGHT_DEVICE] = pwm
            self._send_device_pwm(HYD_FUEL_BACKLIGHT_DEVICE, pwm, board_id)
        return pwm

    def _chrono_backlight_pwm(self) -> int:
        if not self._lvars:
            return 0
        ac_power = _tcas_ac_bus_powered(self._lvars)
        pct = _pedestal_int_lt_ped_percent(self._lvars, self._simvars, ped_only=True)
        pct = max(0.0, min(100.0, float(pct)))
        # Active-high: INT LT hoch = hell (altes Mobi if(100-$) drehte die Seite um).
        if not ac_power:
            return 0
        if pct <= TCAS_BACKLIGHT_CONFIRM_MIN_PCT:
            return 0
        return max(1, min(255, int(round(pct * 2.55))))

    def _chrono_send_bl_only(self, board_id: str, bl_pwm: int) -> None:
        """Chrono Backlight: nur BL: (Pin10 + FW-SR). Kein LED1/AN."""
        runtime = self._runtimes.get(board_id)
        port = self._serial_ports.get(board_id)
        if not runtime or runtime.module_name != "Chrono" or not port:
            return
        bl = max(0, min(255, int(bl_pwm)))
        runtime.feltypaede_bl_pwm = bl
        try:
            port.write(f"BL:{bl};\n".encode("utf-8"))
        except (serial.SerialException, OSError):
            pass

    def _chrono_sync_backlight(self, board_id: str, *, force: bool = False) -> None:
        runtime = self._runtimes.get(board_id)
        if not runtime or runtime.module_name != "Chrono":
            return
        if board_id not in self._serial_ports:
            return
        pwm = self._chrono_backlight_pwm()
        if not force and runtime.last_output_values.get(CHRONO_BACKLIGHT_DEVICE) == pwm:
            return
        runtime.last_output_values[CHRONO_BACKLIGHT_DEVICE] = pwm
        self._chrono_send_bl_only(board_id, pwm)

    def _chrono_ensure_clock_lvars(self) -> None:
        """N_/S_MIP_CLOCK_* live abonnieren (Sim→Panel + VC-Tasten)."""
        names = list(CHRONO_LIVE_LVARS)
        try:
            from app.services.wasm_interface_service import WasmInterfaceService

            iface = WasmInterfaceService.instance()
            if iface.is_connected:
                iface.subscribe_lvars(names, live_names=set(names))
        except Exception:
            pass
        if self._sim_backend is not None:
            subscribe = getattr(self._sim_backend, "subscribe_lvars", None)
            if callable(subscribe):
                try:
                    subscribe(names, live_names=set(names))
                except TypeError:
                    try:
                        subscribe(names)
                    except Exception:
                        pass
                except Exception:
                    pass

    @staticmethod
    def _chrono_et_mode_of(runtime: BoardRuntime) -> int:
        """ET-Mode lesen — 0=RUN muss erhalten bleiben (nie `or 1`)."""
        try:
            return int(getattr(runtime, "chrono_et_mode", 1))
        except (TypeError, ValueError):
            return 1

    def _chrono_sync_et_from_mask(
        self, board_id: str, mask: int, *, force_sim: bool = False
    ) -> None:
        """ET-Drehschalter: exklusiv RUN/STP/RST aus Maske (Level, kein Toggle)."""
        runtime = self._runtimes.get(board_id)
        if not runtime or runtime.module_name != "Chrono":
            return
        run = bool(mask & (1 << 5))
        stp = bool(mask & (1 << 6))
        rst = bool(mask & (1 << 1))
        # Priorität wie Schalter: RST > STP > RUN > (unverändert).
        if rst and not run and not stp:
            target = "ET_RST"
            bit = 1
        elif stp and not run:
            target = "ET_STP"
            bit = 6
        elif run and not stp:
            target = "ET_RUN"
            bit = 5
        else:
            return
        prev_mode = self._chrono_et_mode_of(runtime)
        mode_map = {"ET_RUN": 0, "ET_STP": 1, "ET_RST": 2}
        new_mode = mode_map[target]
        if new_mode == prev_mode and not force_sim:
            return
        # Mode lokal setzen; Sim nur einmal pro Wechsel (kein Spam).
        self._chrono_note_hw_or_sim_action(board_id, target, pressed=True)
        if new_mode != prev_mode or force_sim:
            self._emit_shifter_input(board_id, bit, True)
            label = {0: "RUN", 1: "STP", 2: "RST"}.get(new_mode, str(new_mode))
            self.log_message.emit(f"Chrono: ET → {label}", "ok")

    def _chrono_process_gpio_mask(
        self,
        board_id: str,
        mask: int,
        previous: int,
        changed: int,
        now: float,
    ) -> None:
        """Chrono GPIO 0–7: Momentary rising-edge + Debounce; ET Level-Sync."""
        runtime = self._runtimes.get(board_id)
        if not runtime or runtime.module_name != "Chrono":
            return
        if not changed:
            return

        # ET-Drehschalter: bei jeder Änderung der ET-Bits neu syncen.
        if changed & sum(1 << b for b in CHRONO_ET_BITS):
            self._chrono_sync_et_from_mask(board_id, mask)

        armed = getattr(runtime, "chrono_btn_armed", None)
        if not isinstance(armed, dict):
            armed = {b: True for b in CHRONO_MOMENTARY_BITS}
            runtime.chrono_btn_armed = armed

        for bit in CHRONO_MOMENTARY_BITS:
            if not (changed & (1 << bit)):
                continue
            pressed = bool(mask & (1 << bit))
            last_at = float(runtime.feltypaede_bit_last_at.get(bit, 0.0) or 0.0)
            if pressed:
                # Rising-Edge + Debounce + erst nach Release wieder scharf.
                if not armed.get(bit, True):
                    continue
                if now - last_at < CHRONO_BTN_DEBOUNCE_SEC:
                    continue
                runtime.feltypaede_bit_last_at[bit] = now
                armed[bit] = False
                resolved = HARDWARE_NAME_ALIASES.get(
                    f"InputShifter:{bit}", f"InputShifter:{bit}"
                )
                self._chrono_note_hw_or_sim_action(
                    board_id, resolved, pressed=True
                )
                self._emit_shifter_input(board_id, bit, True)
                if resolved == "CHR_CHR":
                    running = bool(getattr(runtime, "chrono_chr_running", False))
                    self.log_message.emit(
                        f"Chrono: CHR {'START' if running else 'STOP'}",
                        "ok",
                    )
                elif resolved == "CHR_RST":
                    self.log_message.emit("Chrono: CHR RESET", "ok")
                elif resolved == "DATE":
                    date_on = bool(getattr(runtime, "chrono_date_mode_local", False))
                    self.log_message.emit(
                        f"Chrono: DATE {'AN' if date_on else 'AUS'}",
                        "ok",
                    )
            else:
                # Release → scharf + Sim action_off (kein lokaler Toggle).
                armed[bit] = True
                if now - last_at < 0.02:
                    continue
                self._emit_shifter_input(board_id, bit, False)

        self._refresh_chrono_displays(board_id, force=True)

    def _chrono_local_chr_sec(self, runtime: BoardRuntime) -> float:
        if getattr(runtime, "chrono_chr_running", False):
            anchor = float(getattr(runtime, "chrono_chr_anchor_sec", 0.0) or 0.0)
            t0 = float(getattr(runtime, "chrono_chr_anchor_mono", 0.0) or 0.0)
            if t0 <= 0:
                return max(0.0, anchor)
            return max(0.0, anchor + (time.monotonic() - t0))
        return max(0.0, float(getattr(runtime, "chrono_chr_frozen_sec", 0.0) or 0.0))

    def _chrono_local_et_sec(self, runtime: BoardRuntime) -> float:
        mode = self._chrono_et_mode_of(runtime)
        frozen = max(0.0, float(getattr(runtime, "chrono_et_frozen_sec", 0.0) or 0.0))
        if mode == 2:  # RST
            return 0.0
        if mode == 0:  # RUN
            anchor = float(getattr(runtime, "chrono_et_anchor_sec", 0.0) or 0.0)
            t0 = float(getattr(runtime, "chrono_et_anchor_mono", 0.0) or 0.0)
            if t0 <= 0:
                return max(0.0, anchor)
            return max(0.0, anchor + (time.monotonic() - t0))
        return frozen  # STP

    def _chrono_note_hw_or_sim_action(
        self, board_id: str, device: str, *, pressed: bool
    ) -> None:
        """CHR/ET/DATE lokal mitziehen — auch wenn N_* LVars nicht pushen."""
        runtime = self._runtimes.get(board_id)
        if not runtime or runtime.module_name != "Chrono" or not pressed:
            return
        now = time.monotonic()
        dev = (device or "").strip().upper()
        # Extra-Schutz: CHR/DATE nicht mehrfach (HW-Bounce + Sim-Echo).
        if dev in ("CHR_CHR", "S_MIP_CLOCK_CHR"):
            guard_key = "CHR"
        elif dev in ("CHR_RST", "S_MIP_CLOCK_RST"):
            guard_key = "RST"
        elif dev in ("DATE", "S_MIP_CLOCK_DATE"):
            guard_key = "DATE"
        else:
            guard_key = ""
        if guard_key:
            guards = getattr(runtime, "_chrono_act_guard", None)
            if not isinstance(guards, dict):
                guards = {}
                runtime._chrono_act_guard = guards
            last_act = float(guards.get(guard_key, 0.0) or 0.0)
            if now - last_act < CHRONO_BTN_DEBOUNCE_SEC:
                return
            guards[guard_key] = now
        if dev in ("CHR_CHR", "S_MIP_CLOCK_CHR"):
            runtime.chrono_hw_chr_at = now
            if getattr(runtime, "chrono_chr_running", False):
                runtime.chrono_chr_frozen_sec = self._chrono_local_chr_sec(runtime)
                runtime.chrono_chr_running = False
            else:
                base = float(getattr(runtime, "chrono_chr_frozen_sec", 0.0) or 0.0)
                runtime.chrono_chr_anchor_sec = base
                runtime.chrono_chr_anchor_mono = now
                runtime.chrono_chr_running = True
        elif dev in ("CHR_RST", "S_MIP_CLOCK_RST"):
            runtime.chrono_hw_chr_at = now
            runtime.chrono_chr_running = False
            runtime.chrono_chr_frozen_sec = 0.0
            runtime.chrono_chr_anchor_sec = 0.0
            runtime.chrono_chr_anchor_mono = 0.0
        elif dev in ("ET_RUN",):
            runtime.chrono_hw_et_at = now
            cur = self._chrono_local_et_sec(runtime)
            runtime.chrono_et_mode = 0
            runtime.chrono_et_anchor_sec = cur
            runtime.chrono_et_anchor_mono = now
        elif dev in ("ET_STP",):
            runtime.chrono_hw_et_at = now
            runtime.chrono_et_frozen_sec = self._chrono_local_et_sec(runtime)
            runtime.chrono_et_mode = 1
            runtime.chrono_et_anchor_mono = 0.0
        elif dev in ("ET_RST",):
            runtime.chrono_hw_et_at = now
            runtime.chrono_et_mode = 2
            runtime.chrono_et_frozen_sec = 0.0
            runtime.chrono_et_anchor_sec = 0.0
            runtime.chrono_et_anchor_mono = 0.0
        elif dev in ("DATE",):
            runtime.chrono_hw_date_at = now
            runtime.chrono_date_mode_local = not bool(
                getattr(runtime, "chrono_date_mode_local", False)
            )
        elif dev in ("S_MIP_CLOCK_DATE",):
            # Absolut vom Sim — kein Toggle
            runtime.chrono_date_mode_local = True

    def _chrono_on_sim_lvar(self, board_id: str, key: str, value: float) -> bool:
        """VC/Sim → lokal. True = Display neu zeichnen. N_/S_*-Spam wird verworfen."""
        runtime = self._runtimes.get(board_id)
        if not runtime or runtime.module_name != "Chrono":
            return False
        upper = key.upper()
        try:
            level = float(value)
        except (TypeError, ValueError):
            return False
        now = time.monotonic()

        def _rising(attr: str, thr: float = 0.5) -> bool:
            prev = float(getattr(runtime, attr, 0.0) or 0.0)
            setattr(runtime, attr, level)
            return prev < thr <= level

        # S_*: nur echte 0→1 Flanke (Fenix/WASM spammt sonst und toggelt CHR/ET).
        if "S_MIP_CLOCK_CHR" in upper:
            if now - float(getattr(runtime, "chrono_hw_chr_at", 0.0) or 0.0) < 1.2:
                setattr(runtime, "chrono_sim_s_chr", level)
                return False
            if not _rising("chrono_sim_s_chr"):
                return False
            self._chrono_note_hw_or_sim_action(
                board_id, "S_MIP_CLOCK_CHR", pressed=True
            )
            return True
        if "S_MIP_CLOCK_RST" in upper:
            if now - float(getattr(runtime, "chrono_hw_chr_at", 0.0) or 0.0) < 1.2:
                setattr(runtime, "chrono_sim_s_rst", level)
                return False
            if not _rising("chrono_sim_s_rst"):
                return False
            self._chrono_note_hw_or_sim_action(
                board_id, "S_MIP_CLOCK_RST", pressed=True
            )
            return True
        if "S_MIP_CLOCK_DATE" in upper:
            if now - float(getattr(runtime, "chrono_hw_date_at", 0.0) or 0.0) < 1.2:
                setattr(runtime, "chrono_sim_s_date", level)
                return False
            prev = float(getattr(runtime, "chrono_sim_s_date", -1.0))
            runtime.chrono_sim_s_date = level
            if abs(prev - level) < 0.25:
                return False
            runtime.chrono_date_mode_local = level >= 0.5
            return True
        if "S_MIP_CLOCK_ET" in upper:
            # ET-Mode kommt vom physischen Drehschalter — Sim-Echo nicht übernehmen.
            return False

        # N_*: nur echte Anzeigewerte >0 (Fenix liefert oft dauernd 0 → Flackern).
        if "N_MIP_CLOCK_CHR" in upper:
            if level <= 0.05:
                return False
            if getattr(runtime, "chrono_chr_running", False):
                runtime.chrono_chr_anchor_sec = float(level)
                runtime.chrono_chr_anchor_mono = now
            else:
                runtime.chrono_chr_frozen_sec = float(level)
            return True
        if "N_MIP_CLOCK_ET" in upper:
            if level <= 0.05:
                return False
            mode = self._chrono_et_mode_of(runtime)
            if mode == 0:
                runtime.chrono_et_anchor_sec = float(level)
                runtime.chrono_et_anchor_mono = now
            else:
                runtime.chrono_et_frozen_sec = float(level)
            return True
        if "N_MIP_CLOCK_DATE" in upper:
            want = level >= 0.5
            if bool(getattr(runtime, "chrono_date_mode_local", False)) == want:
                return False
            runtime.chrono_date_mode_local = want
            return True
        return False

    @staticmethod
    def _chrono_mmss_text(seconds: float | None) -> str | None:
        """CHR kurz: MM.SS (4 Ziffern + Punkt)."""
        if seconds is None:
            return None
        try:
            total = float(seconds)
        except (TypeError, ValueError):
            return None
        if total < 0:
            return "    "
        sec = max(0, int(total))
        mm = (sec // 60) % 100
        ss = sec % 60
        return f"{mm:02d}.{ss:02d}"

    @staticmethod
    def _chrono_hhmm_text(seconds: float | None) -> str | None:
        """ET: HH.MM"""
        if seconds is None:
            return None
        try:
            total = float(seconds)
        except (TypeError, ValueError):
            return None
        if total < 0:
            return "    "
        sec = max(0, int(total))
        hh = (sec // 3600) % 100
        mm = (sec % 3600) // 60
        return f"{hh:02d}.{mm:02d}"

    @staticmethod
    def _chrono_hhmmss_text(seconds: float | None) -> str | None:
        """CHR mit Stunden: HH.MM.SS (wenn CHR läuft / >0)."""
        if seconds is None:
            return None
        try:
            total = float(seconds)
        except (TypeError, ValueError):
            return None
        if total < 0:
            return "      "
        sec = max(0, int(total))
        hh = (sec // 3600) % 100
        mm = (sec % 3600) // 60
        ss = sec % 60
        return f"{hh:02d}.{mm:02d}.{ss:02d}"

    def _chrono_date_mode(self, runtime: BoardRuntime | None = None) -> bool:
        """DATE-Taste / Sim: UTC-Anzeige zeigt Datum statt Uhrzeit."""
        if runtime is not None and getattr(runtime, "chrono_date_mode_local", None) is not None:
            return bool(runtime.chrono_date_mode_local)
        from app.services.sim_backend.wasm_push import lvar_cache_get

        for key in ("L:N_MIP_CLOCK_DATE", "L:S_MIP_CLOCK_DATE"):
            raw = lvar_cache_get(key, max_age=1.5)
            if raw is None and self._lvars is not None:
                try:
                    raw = self._lvars.get_fast(key, max_age=1.5)
                except Exception:
                    raw = None
            if raw is None:
                continue
            try:
                return float(raw) >= 0.5
            except (TypeError, ValueError):
                continue
        return False

    def _chrono_date_text(self) -> str:
        """MM.DD.YY wie MobiFlight Chrono DATE-Display."""
        import datetime as _dt

        from app.services.sim_backend.wasm_push import lvar_cache_get

        month = day = year = None
        for mkey, dkey, ykey in (
            (
                "(E:ZULU MONTH OF YEAR, number)",
                "(E:ZULU DAY OF MONTH, number)",
                "(E:ZULU YEAR, number)",
            ),
        ):
            month = lvar_cache_get(mkey, max_age=5.0)
            day = lvar_cache_get(dkey, max_age=5.0)
            year = lvar_cache_get(ykey, max_age=5.0)
            if month is not None and day is not None and year is not None:
                break
        try:
            if month is not None and day is not None and year is not None:
                mm = int(float(month))
                dd = int(float(day))
                yy = int(float(year)) % 100
                return f"{mm:02d}.{dd:02d}.{yy:02d}"
        except (TypeError, ValueError):
            pass
        now = _dt.datetime.utcnow()
        return f"{now.month:02d}.{now.day:02d}.{now.year % 100:02d}"

    def _chrono_utc_text(self, runtime: BoardRuntime | None = None) -> str:
        """UTC HH.MM.SS — oder Datum wenn DATE aktiv."""
        if self._chrono_date_mode(runtime):
            return self._chrono_date_text()
        from app.services.sim_backend.wasm_push import lvar_cache_get

        for key in (
            "(E:ZULU TIME, second)",
            "(E:ZULU TIME,second)",
            "E:ZULU TIME",
        ):
            raw = lvar_cache_get(key, max_age=2.0)
            if raw is None and self._simvars is not None:
                try:
                    raw = self._simvars.get(key)
                except Exception:
                    raw = None
            if raw is None:
                continue
            try:
                sec = int(float(raw)) % 86400
            except (TypeError, ValueError):
                continue
            hh = sec // 3600
            mm = (sec % 3600) // 60
            ss = sec % 60
            return f"{hh:02d}.{mm:02d}.{ss:02d}"
        import datetime as _dt

        now = _dt.datetime.utcnow()
        return f"{now.hour:02d}.{now.minute:02d}.{now.second:02d}"

    def _refresh_chrono_displays(self, board_id: str, *, force: bool = False) -> None:
        """Chrono MAX7219: nicht über RMP-Frequenz-Formatter (der erzeugte Müll/8888)."""
        runtime = self._runtimes.get(board_id)
        if not runtime or runtime.module_name != "Chrono":
            return
        if board_id not in self._serial_ports:
            return
        # Poll-Drossel — USB/Flackern vermeiden.
        now = time.monotonic()
        last_poll = float(getattr(runtime, "chrono_disp_last_poll_at", 0.0) or 0.0)
        et_mode = self._chrono_et_mode_of(runtime)
        min_poll = (
            0.35
            if getattr(runtime, "chrono_chr_running", False) or et_mode == 0
            else 0.75
        )
        if not force and now - last_poll < min_poll:
            return
        runtime.chrono_disp_last_poll_at = now

        # ET-Mode aus GPIO nur bei Mode-Wechsel (kein Poll-Spam).
        mask_now = int(getattr(runtime, "feltypaede_input_state", 0) or 0)
        if mask_now & ((1 << 1) | (1 << 5) | (1 << 6)):
            self._chrono_sync_et_from_mask(board_id, mask_now, force_sim=False)
        et_mode = self._chrono_et_mode_of(runtime)

        # Anzeige lokal — Fenix N_*=0 nicht lesen (Spam/Flackern).
        chr_sec = self._chrono_local_chr_sec(runtime)
        et_sec = self._chrono_local_et_sec(runtime)
        chr_running = bool(getattr(runtime, "chrono_chr_running", False))
        chr_lvar = None
        et_lvar = None

        # ET/CHR: 4 Ziffern MM.SS unter 1h (rechtsbündig im Fenster).
        if et_sec < 3600:
            et_text = self._chrono_mmss_text(et_sec) or "00.00"
        else:
            et_text = self._chrono_hhmm_text(et_sec) or "00.00"
        if chr_sec >= 3600:
            chr_text = self._chrono_hhmmss_text(chr_sec)
        else:
            chr_text = self._chrono_mmss_text(chr_sec)
        if chr_text is None or not str(chr_text).strip():
            chr_text = "00.00"

        sync_key = f"{board_id}:chrono_sync"
        if now - float(self._unmapped_log_at.get(sync_key, 0.0) or 0.0) >= 8.0:
            self._unmapped_log_at[sync_key] = now
            src = "LOKAL" if (et_mode == 0 or chr_running) else "SIM"
            self.log_message.emit(
                f"Chrono sync ({src}): CHR={chr_sec:.0f}s ET={et_sec:.0f}s "
                f"N_CHR={chr_lvar if chr_lvar is not None else '—'} "
                f"N_ET={et_lvar if et_lvar is not None else '—'} "
                f"ET_mode={et_mode}",
                "info",
            )

        # Nur bei Textänderung schreiben — Force jede Sekunde = Flackern.
        updates = (
            (0, self._chrono_utc_text(runtime)),
            (1, et_text),
            (2, chr_text),
        )
        for module, text in updates:
            if text is None:
                continue
            safe = str(text).replace("\\", "").replace('"', "").strip()[:8]
            if not safe:
                continue
            prev = str(runtime.last_display_text.get(module) or "").strip()
            if not force and prev == safe:
                continue
            self._send_display(module, safe, board_id, force_log=False)
            runtime.last_display_text[module] = safe
            log_key = f"{board_id}:chrono:{module}"
            last_at = float(self._last_tcas_disp_log_at.get(log_key, 0.0) or 0.0)
            last_txt = self._last_tcas_disp_log.get(log_key)
            # UTC max. 30s; ET/CHR bei Änderung (gedrosselt).
            min_log = 30.0 if module == 0 else 2.0
            if last_txt != safe and (force or now - last_at >= min_log):
                self._last_tcas_disp_log[log_key] = safe
                self._last_tcas_disp_log_at[log_key] = now
                label = {0: "UTC", 1: "ET", 2: "CHR"}.get(module, str(module))
                self.log_message.emit(
                    f"DISP >>> Chrono/{label}: «{safe}»",
                    "info",
                )

    def _autobrake_ann_mode(self) -> int:
        if not self._lvars:
            return 0
        from app.services.sim_backend.wasm_push import lvar_cache_get

        raw = lvar_cache_get("L:A32NX_OVHD_INTLT_ANN", max_age=5.0)
        if raw is None:
            raw = self._lvars.get_fast("L:A32NX_OVHD_INTLT_ANN", max_age=5.0)
        try:
            return int(round(float(raw))) if raw is not None else 0
        except (TypeError, ValueError):
            return 0

    def _autobrake_sync_backlight(self, board_id: str, *, force: bool = False) -> None:
        runtime = self._runtimes.get(board_id)
        if not runtime or runtime.module_name != "Autobrake":
            return
        if board_id not in self._serial_ports:
            return
        # Integral-Lighting folgt MobiFlight-Logik: active-low PWM über Backlight Brt.
        bl_pwm = self._chrono_backlight_pwm()
        ann_pwm = 150 if self._autobrake_ann_mode() == 2 else 0
        if not force:
            if (
                runtime.last_output_values.get(AUTOBRAKE_BACKLIGHT_DEVICE) == bl_pwm
                and runtime.last_output_values.get(AUTOBRAKE_ANNUNCIATOR_DEVICE) == ann_pwm
            ):
                return
        runtime.last_output_values[AUTOBRAKE_BACKLIGHT_DEVICE] = bl_pwm
        runtime.last_output_values[AUTOBRAKE_ANNUNCIATOR_DEVICE] = ann_pwm
        self._send_device_pwm(AUTOBRAKE_BACKLIGHT_DEVICE, bl_pwm, board_id)
        self._send_device_pwm(AUTOBRAKE_ANNUNCIATOR_DEVICE, ann_pwm, board_id)

    def _accu_press_read_psi(self, *lvar_names: str) -> float | None:
        """PSI aus Cache/LVars — erster gueltiger Wert gewinnt."""
        from app.services.sim_backend.wasm_push import lvar_cache_get

        for name in lvar_names:
            key = name if name.startswith("L:") else f"L:{name}"
            raw = lvar_cache_get(key, max_age=2.0)
            if raw is None and self._lvars is not None:
                try:
                    raw = self._lvars.get_fast(key, max_age=2.0)
                except Exception:
                    raw = None
            if raw is None:
                continue
            try:
                return max(0.0, float(raw))
            except (TypeError, ValueError):
                continue
        return None

    @staticmethod
    def _accu_press_psi_to_stage(psi: float | None, *, max_stage: int, psi_per_stage: float) -> int:
        if psi is None:
            return 0
        if psi_per_stage <= 0:
            return 0
        stage = int(round(float(psi) / float(psi_per_stage)))
        return max(0, min(int(max_stage), stage))

    def _accu_press_write_cmd(self, port, cmd: str) -> None:
        try:
            port.write(f"{cmd}\n".encode("utf-8"))
        except (serial.SerialException, OSError):
            pass

    def _accu_press_sync_gauges(self, board_id: str, *, force: bool = False) -> None:
        """MIP ACCU PRESS: ACCU/BRKL/BRKR Stages aus Hydraulik-PSI."""
        runtime = self._runtimes.get(board_id)
        port = self._serial_ports.get(board_id)
        if not runtime or runtime.module_name != "MIP-HYD-PRS" or not port:
            return
        if runtime.disco_active:
            return
        acc_psi = self._accu_press_read_psi(
            "L:A32NX_HYD_BRAKE_ALTN_ACC_PRESS",
            "L:N_MIP_BRAKES_ACCU_PRESS",
            "L:N_MIP_BRAKE_ACCU_PRESS",
        )
        left_psi = self._accu_press_read_psi(
            "L:A32NX_HYD_BRAKE_ALTN_LEFT_PRESS",
            "L:N_MIP_BRAKES_LEFT_PRESS",
            "L:N_MIP_BRAKE_LEFT_PRESS",
        )
        right_psi = self._accu_press_read_psi(
            "L:A32NX_HYD_BRAKE_ALTN_RIGHT_PRESS",
            "L:N_MIP_BRAKES_RIGHT_PRESS",
            "L:N_MIP_BRAKE_RIGHT_PRESS",
        )
        acc_stage = self._accu_press_psi_to_stage(acc_psi, max_stage=4, psi_per_stage=1000.0)
        left_stage = self._accu_press_psi_to_stage(left_psi, max_stage=3, psi_per_stage=1000.0)
        right_stage = self._accu_press_psi_to_stage(right_psi, max_stage=3, psi_per_stage=1000.0)
        prev_a = int(runtime.last_output_values.get("ACCU_PRESS_STAGE_ACCU", -1))
        prev_l = int(runtime.last_output_values.get("ACCU_PRESS_STAGE_BRKL", -1))
        prev_r = int(runtime.last_output_values.get("ACCU_PRESS_STAGE_BRKR", -1))
        if force or prev_a != acc_stage:
            runtime.last_output_values["ACCU_PRESS_STAGE_ACCU"] = acc_stage
            self._accu_press_write_cmd(port, f"ACCU {acc_stage}")
        if force or prev_l != left_stage:
            runtime.last_output_values["ACCU_PRESS_STAGE_BRKL"] = left_stage
            self._accu_press_write_cmd(port, f"BRKL {left_stage}")
        if force or prev_r != right_stage:
            runtime.last_output_values["ACCU_PRESS_STAGE_BRKR"] = right_stage
            self._accu_press_write_cmd(port, f"BRKR {right_stage}")

    def _accu_press_sync_backlight(self, board_id: str, *, force: bool = False) -> None:
        """MIP ACCU PRESS: Integral-Lighting (MIP) auf BR-Command."""
        runtime = self._runtimes.get(board_id)
        port = self._serial_ports.get(board_id)
        if not runtime or runtime.module_name != "MIP-HYD-PRS" or not port:
            return
        if runtime.disco_active:
            return
        pct = 0.0
        if self._lvars:
            # MIP-Panel: Integral MAIN; Fallback INT LT PED wenn MIP-LVar tot.
            integ = _tcas_lvar_percent(self._lvars, CPT_DOOR_BACKLIGHT_LVAR)
            if integ is not None:
                pct = float(integ)
            else:
                pct = _pedestal_int_lt_ped_percent(
                    self._lvars, self._simvars, ped_only=True
                )
            if not _tcas_ac_bus_powered(self._lvars):
                pct = 0.0
        pwm = max(0, min(255, int(round(float(pct) * 2.55))))
        prev = int(runtime.last_output_values.get("ACCU_PRESS_BRIGHTNESS", -1))
        if not force and prev == pwm:
            return
        runtime.last_output_values["ACCU_PRESS_BRIGHTNESS"] = pwm
        self._accu_press_write_cmd(port, f"BR {pwm}")

    def _accu_press_sync_all(self, board_id: str, *, force: bool = False) -> None:
        self._accu_press_sync_backlight(board_id, force=force)
        self._accu_press_sync_gauges(board_id, force=force)

    def _poll_pwm(self) -> None:
        now = time.monotonic()
        for board_id, runtime in self._runtimes.items():
            if runtime.module_name == "PED-ECAM-SW" and board_id in self._serial_ports:
                if self._ecam_startup_active(runtime, now):
                    self._send_ecam_pwm(board_id, 255, 255)
                elif not runtime.disco_active:
                    if now - runtime.ecam_last_pwm_sent_at >= 0.12:
                        runtime.ecam_last_pwm_sent_at = now
                        self._ecam_sync_backlight(board_id)
                    else:
                        self._sync_ecam_switching_backlight(board_id)
            elif runtime.module_name == "PED-ENG-START" and board_id in self._serial_ports:
                if not runtime.disco_active and self._lvars:
                    pct = _pedestal_int_lt_ped_percent(
                        self._lvars, self._simvars, ped_only=True
                    )
                    bl = max(0, min(255, int(round(pct * 2.55))))
                    an = bl
                    if (
                        bl != runtime.feltypaede_bl_pwm
                        or an != runtime.feltypaede_an_pwm
                        or now - runtime.ecam_last_pwm_sent_at >= 0.35
                    ):
                        runtime.feltypaede_bl_pwm = bl
                        runtime.feltypaede_an_pwm = an
                        runtime.ecam_last_pwm_sent_at = now
                        self._send_ecam_pwm(board_id, bl, an)
            elif runtime.module_name == "SPEED-BRAKE" and board_id in self._serial_ports:
                if not runtime.disco_active and self._lvars:
                    pct = _pedestal_int_lt_ped_percent(
                        self._lvars, self._simvars, ped_only=True
                    )
                    bl = max(0, min(255, int(round(pct * 2.55))))
                    an = bl
                    if (
                        bl != runtime.feltypaede_bl_pwm
                        or an != runtime.feltypaede_an_pwm
                        or now - runtime.ecam_last_pwm_sent_at >= 0.35
                    ):
                        runtime.feltypaede_bl_pwm = bl
                        runtime.feltypaede_an_pwm = an
                        runtime.ecam_last_pwm_sent_at = now
                        self._send_ecam_pwm(board_id, bl, an)
            elif runtime.module_name in OHP_BRIDGE_MODULES and board_id in self._serial_ports:
                if not runtime.disco_active:
                    self._hyd_fuel_sync_backlight(board_id)
            elif runtime.module_name == "Chrono" and board_id in self._serial_ports:
                if not runtime.disco_active:
                    self._chrono_sync_backlight(board_id)
            elif runtime.module_name == "Autobrake" and board_id in self._serial_ports:
                if not runtime.disco_active:
                    self._autobrake_sync_backlight(board_id)
            elif runtime.module_name == "MIP-HYD-PRS" and board_id in self._serial_ports:
                if not runtime.disco_active:
                    self._accu_press_sync_all(board_id)

        if not self._lvars:
            return

        for board_id, runtime in self._runtimes.items():
            if board_id not in self._serial_ports:
                continue
            if runtime.disco_active:
                continue
            if runtime.module_name == "ATC-TCAS" and not self._tcas_ac_powered(board_id):
                continue
            if runtime.module_name == "PED-ECAM-SW":
                continue
            if runtime.module_name == "CPT-DOOR":
                continue
            if runtime.module_name in OHP_BRIDGE_MODULES:
                self._hyd_fuel_sync_backlight(board_id)
                continue
            if runtime.module_name == "Chrono":
                self._chrono_sync_backlight(board_id)
                if runtime.splash_cleared:
                    self._refresh_chrono_displays(board_id)
                continue
            if runtime.module_name == "Autobrake":
                self._autobrake_sync_backlight(board_id)
                continue
            if runtime.module_name == "MIP-HYD-PRS":
                self._accu_press_sync_all(board_id)
                continue
            if _is_acp_module(runtime.module_name):
                if not runtime.acp_backlight_init_done:
                    self._acp_init_backlight(board_id)
                else:
                    self._acp_sync_backlight(board_id)
                continue
            if runtime.module_name == "PED-WXR" and not runtime.wxr_backlight_init_done:
                self._wxr_init_backlight(board_id)
            elif runtime.module_name == "PED-WXR":
                continue
            if _is_rmp_module(runtime.module_name) and not runtime.rmp_backlight_init_done:
                continue
            if not _rmp_outputs_active(runtime, now):
                continue
            if runtime.module_name == "PED-WXR":
                continue
            if _is_rmp_module(runtime.module_name):
                if not self._rmp_board_needs_live_sync(board_id, runtime, now):
                    continue
                self._rmp_sync_backlight(board_id)
                self._rmp_poll_indicator_outputs(board_id)
                if (
                    runtime.rmp_power_on is not False
                    and runtime.hardware_ready
                    and now - runtime.rmp_online_keepalive_at >= RMP_ONLINE_KEEPALIVE_SEC
                ):
                    runtime.rmp_online_keepalive_at = now
                    self._rmp_send_host_online(board_id, online=True)
                continue
            if runtime.module_name == "ATC-TCAS":
                self._apply_tcas_backlight(board_id)
                continue
            if runtime.module_name == "FLOOD-LT":
                # Backlight folgt INTEG LT (Mapping-Source), aber nur bei AC-Strom.
                ac_on = _tcas_ac_bus_powered(self._lvars)
                for mapping in runtime.pwm_outputs:
                    target = _normalize_output_pin(
                        mapping.pin or mapping.device or mapping.name
                    )
                    if ac_on:
                        output_value = _resolve_output_value(
                            mapping, self._lvars, self._simvars, fast=True
                        )
                        value = 0 if output_value is None else output_value
                    else:
                        value = 0
                    if runtime.last_output_values.get(target) == value:
                        continue
                    runtime.last_output_values[target] = value
                    self._send_pwm(target, value, board_id)
                continue
            for mapping in runtime.pwm_outputs:
                output_value = _resolve_output_value(
                    mapping, self._lvars, self._simvars, fast=True
                )
                target = _normalize_output_pin(mapping.pin or mapping.device or mapping.name)
                value = 0 if output_value is None else output_value
                previous = runtime.last_output_values.get(target)
                if previous == value:
                    continue

                runtime.last_output_values[target] = value
                self._send_pwm(target, value, board_id)

    def _send_sr_mask(self, mask: int, board_id: str) -> None:
        runtime = self._runtimes.get(board_id)
        port = self._serial_ports.get(board_id)
        if not port:
            return
        # Chrono.mfmc: GPIO 0–7 = Tasten; LED1-SR auf Pin 2/3/4 würde Tasten töten.
        if runtime and runtime.module_name == "Chrono":
            return
        if runtime and _is_rmp_module(runtime.module_name):
            if mask == 0:
                for bit in list(runtime.led_bit_state):
                    runtime.led_bit_state[bit] = 0
            self._send_rmp_sr(board_id)
            return
        if runtime and runtime.module_name in _FELTYPAEDE_PANELS:
            if runtime.module_name == "PED-ENG-START":
                # ENG-START: LVar-getriebene Helligkeit darf 0 sein (Backlight aus)
                bl = max(0, runtime.feltypaede_bl_pwm)
                an = max(0, runtime.feltypaede_an_pwm)
            elif runtime.module_name == "SPEED-BRAKE":
                bl = max(0, min(255, int(runtime.feltypaede_bl_pwm)))
                an = max(0, min(255, int(runtime.feltypaede_an_pwm)))
            elif _is_acp_module(runtime.module_name):
                if (
                    runtime.acp_bl_pwm_sent <= 0
                    and self._lvars
                    and _tcas_ac_bus_powered(self._lvars)
                ):
                    pct = _pedestal_int_lt_ped_percent(
                        self._lvars, self._simvars, ped_only=True
                    )
                    if pct > TCAS_BACKLIGHT_CONFIRM_MIN_PCT:
                        self._acp_sync_backlight(board_id, force=True)
                bl = max(0, min(255, runtime.feltypaede_bl_pwm))
                an = max(0, min(255, runtime.feltypaede_an_pwm))
            elif runtime.module_name == "PED-ECAM-SW":
                bl = max(0, min(255, int(runtime.feltypaede_bl_pwm)))
                an = max(0, min(255, int(runtime.feltypaede_an_pwm)))
            else:
                bl = max(
                    ECAM_MIN_BL_PWM,
                    runtime.feltypaede_bl_pwm or ECAM_DEFAULT_BL_PWM,
                )
                an = max(
                    ECAM_MIN_AN_PWM,
                    runtime.feltypaede_an_pwm or ECAM_DEFAULT_AN_PWM,
                )
                runtime.feltypaede_bl_pwm = bl
                runtime.feltypaede_an_pwm = an
                
            if _is_acp_module(runtime.module_name):
                mask = self._acp_build_sr_mask(runtime)
                #region debug-point D:acp-send-sr-mask-payload
                debug_event(
                    "acp.send_sr_mask.payload",
                    board_id=str(board_id),
                    mask=int(mask),
                    led1=int(mask & 0xFF),
                    led2=int((mask >> 8) & 0xFF),
                    led3=int((mask >> 16) & 0xFF),
                    led4=int((mask >> 24) & 0xFF),
                    bl=int(bl),
                    an=int(an),
                )
                #endregion
                payload = self._acp_format_sr_payload(runtime, bl=bl, an=an)
                self._send_command_to_serial(board_id, payload)
                return
            else:
                payload = mask_to_led_command(mask, bl=bl, an=an) + "\n"
        else:
            payload = f'{{"sr":{mask}}}\n'
        if runtime and runtime.module_name == "CPT-DOOR":
            return
        if runtime and runtime.module_name == "PED-WXR":
            return
        if runtime and runtime.module_name == "ATC-TCAS":
            self._tcas_serial_write_immediate(board_id, payload)
            return
        try:
            port.write(payload.encode("utf-8"))
        except serial.SerialException:
            pass

    def _send_pwm(self, device_name: str, value: int, board_id: str) -> None:
        self._send_device_pwm(device_name, value, board_id)

    def _send_device_pwm(self, device_name: str, value: int, board_id: str) -> None:
        runtime = self._runtimes.get(board_id)
        if runtime and runtime.module_name in _FELTYPAEDE_PANELS:
            pwm_value = _ecam_clamp_pwm(device_name, value)
            if _is_acp_module(runtime.module_name):
                pwm_value = max(0, min(255, int(value)))
        elif (
            runtime
            and runtime.module_name == "PED-WXR"
            and device_name in ("Backlight_BRT", "Backlight_Brt")
        ):
            self._wxr_sync_backlight(board_id, force=True)
            return
        else:
            raw = max(0, min(255, int(value)))
            if raw == 255 and "backlight" in device_name.lower():
                raw = 254
            if runtime and runtime.module_name == "ATC-TCAS" and device_name == "LED_ATC_FAIL":
                raw = 1 if raw >= 1 else 0
            pwm_value = raw
        port = self._serial_ports.get(board_id)
        if not port:
            return
        if runtime and runtime.module_name == "ATC-TCAS" and runtime.tcas_maq_mode:
            runtime.last_output_values[device_name] = max(0, min(255, int(value)))
            self._sync_maq_atc_outputs(board_id)
            return
        if runtime and runtime.module_name in _FELTYPAEDE_PANELS:
            led_key = pwm_device_to_led_key(device_name)
            if led_key == "BL":
                runtime.feltypaede_bl_pwm = pwm_value
                if _is_acp_module(runtime.module_name):
                    debug_event(
                        "acp.device_pwm.bl",
                        board_id=str(board_id),
                        device_name=str(device_name),
                        pwm_value=int(pwm_value),
                    )
                    self._acp_send_bl_an(board_id, pwm_value)
                    return
                if runtime.module_name == "PED-ECAM-SW":
                    self._ecam_send_bl_an(board_id, pwm_value)
                    return
                if runtime.module_name == "Chrono":
                    # Nur BL: — nie LED1/AN (_ecam_send_bl_an zerstört GPIO 2–5).
                    self._chrono_send_bl_only(board_id, pwm_value)
                    return
                if runtime.module_name == "SPEED-BRAKE":
                    self._send_ecam_pwm(
                        board_id, pwm_value, runtime.feltypaede_an_pwm
                    )
                    return
                mask = self._build_sr_mask(runtime)
                runtime.ecam_last_sent_sr_mask = mask
                self._send_sr_mask(mask, board_id)
                self._send_ecam_pwm(
                    board_id, pwm_value, runtime.feltypaede_an_pwm
                )
            elif led_key == "AN":
                runtime.feltypaede_an_pwm = pwm_value
                if _is_acp_module(runtime.module_name):
                    debug_event(
                        "acp.device_pwm.an",
                        board_id=str(board_id),
                        device_name=str(device_name),
                        pwm_value=int(pwm_value),
                    )
                    self._acp_send_bl_an(
                        board_id, runtime.feltypaede_bl_pwm or ACP_BL_HOLD_PWM, pwm_value
                    )
                    return
                if runtime.module_name == "PED-ECAM-SW":
                    bl = max(
                        0,
                        min(255, int(runtime.feltypaede_bl_pwm)),
                    )
                    self._ecam_send_bl_an(board_id, bl, pwm_value)
                    return
                if runtime.module_name == "SPEED-BRAKE":
                    self._send_ecam_pwm(
                        board_id, runtime.feltypaede_bl_pwm, pwm_value
                    )
                    return
            else:
                return
            self._sync_ecam_switching_backlight(board_id)
            return
        if (
            runtime
            and _is_rmp_module(runtime.module_name)
            and device_name in ("Backlight_BRT", "Backlight_Brt")
        ):
            self._rmp_sync_backlight(board_id, force=True)
            return
        if (
            runtime
            and _is_rmp_module(runtime.module_name)
            and device_name in ("ILS_SEL", "MLS_SEL")
        ):
            self._send_rmp_ils_mls(
                board_id,
                self._rmp_annunciator_hw_state(runtime, "ILS"),
                self._rmp_annunciator_hw_state(runtime, "MLS"),
            )
            return
        else:
            payload = f'{{"device":"{device_name}","state":{pwm_value}}}\n'
        if runtime and runtime.module_name == "ATC-TCAS":
            self._tcas_serial_write_immediate(board_id, payload)
            return
        try:
            port.write(payload.encode("utf-8"))
        except (serial.SerialException, OSError, PermissionError):
            pass

    def _poll_splash_clear(self, now: float) -> None:
        for board_id, runtime in self._runtimes.items():
            if board_id not in self._serial_ports or not runtime.display_mappings:
                continue
            if runtime.splash_cleared or runtime.splash_clear_at <= 0:
                continue
            if now < runtime.splash_clear_at:
                continue
            self._send_splash_clear(board_id)
            runtime.splash_cleared = True
            runtime.last_display_text.clear()
            runtime.last_output_values.clear()
            if _rmp_outputs_active(runtime, now):
                self._refresh_all_displays(board_id)
                self._refresh_all_leds(board_id)
                self._flush_pwm_outputs(board_id)
            self.log_message.emit(
                f"{runtime.module_name}: Splash beendet — Frequenzen aktiv.",
                "info",
            )

    def _send_splash_clear(self, board_id: str) -> None:
        runtime = self._runtimes.get(board_id)
        if runtime and _is_rmp_module(runtime.module_name) and runtime.rmp_maq_mode:
            return
        payload = '{"splash":0}\n'
        port = self._serial_ports.get(board_id)
        if not port:
            return
        try:
            port.write(payload.encode("utf-8"))
        except serial.SerialException:
            pass

    def _tcas_ac_powered(self, board_id: str) -> bool:
        runtime = self._runtimes.get(board_id)
        if runtime is None or runtime.module_name != "ATC-TCAS":
            return True
        if not self._lvars:
            return False
        powered = _tcas_ac_bus_powered(self._lvars)
        runtime.tcas_ac_powered = powered
        return powered

    def _msfs_online(self) -> bool:
        return self._lvars is not None and self._fenix_wasm_live()

    def _send_tcas_msfs_flag(
        self, board_id: str, connected: bool, *, heartbeat: bool = False
    ) -> None:
        port = self._serial_ports.get(board_id)
        runtime = self._runtimes.get(board_id)
        if not port or not runtime or runtime.module_name != "ATC-TCAS":
            return
        if runtime.tcas_maq_mode:
            return
        flag = 1 if connected else 0
        if not heartbeat and runtime.tcas_msfs_flag_sent == flag:
            return
        runtime.tcas_msfs_flag_sent = flag
        self._tcas_serial_write_immediate(board_id, f'{{"msfs":{flag}}}\n')

    def _sync_tcas_msfs_flags(self, *, force: bool = False) -> None:
        online = self._msfs_online()
        for board_id, runtime in self._runtimes.items():
            if runtime.module_name != "ATC-TCAS":
                continue
            if board_id not in self._serial_ports:
                continue
            if force:
                runtime.tcas_msfs_flag_sent = -1
            # Heartbeat: FW setzt host_msfs nach 4s Stille zurück → Setup/8888.
            self._send_tcas_msfs_flag(board_id, online, heartbeat=online)
            if online and board_id in self._serial_ports:
                hb = int(getattr(runtime, "tcas_msfs_hb", 0) or 0) + 1
                runtime.tcas_msfs_hb = hb
                if hb % 2 == 0 and not self._tcas_user_editing(runtime):
                    self._tcas_serial_write_immediate(board_id, b'{"exit_setup":1}\n')
                    self._tcas_disp_hw_refresh(board_id)
                    shown = (runtime.last_display_text.get(0) or "").strip()
                    compact = shown.replace(" ", "")
                    if shown and not self._is_tcas_boot_garbage_display(compact):
                        self._send_display(0, shown, board_id)
                # Physisches 8888 trotz korrektem Ack — periodisch MAX7219 neu anstoßen.
                nudge_at = float(getattr(runtime, "tcas_phys_nudge_at", 0.0) or 0.0)
                opened = float(getattr(runtime, "tcas_serial_opened_at", 0.0) or 0.0)
                if opened and (time.monotonic() - opened) < 180.0:
                    if time.monotonic() - nudge_at >= 3.0:
                        runtime.tcas_phys_nudge_at = time.monotonic()
                        runtime.last_display_text.pop(0, None)
                        self._force_tcas_squawk_sync(board_id)

    def _poll_tcas_power(self) -> None:
        self._poll_pedestal_ac_power()

    def _tcas_power_off_hardware(self, board_id: str) -> None:
        runtime = self._runtimes.get(board_id)
        if not runtime or board_id not in self._serial_ports:
            return
        runtime.disco_active = False
        runtime.tcas_display_burst_until = 0.0
        runtime.tcas_fw_settings_active = False
        runtime.last_display_text.clear()
        runtime.last_output_values.clear()
        runtime.tcas_bl_pwm_sent = 0
        runtime.tcas_sr_mask_sent = 0
        runtime.tcas_lighting_confirmed = False
        runtime.tcas_bl_hold_logged = False
        runtime.tcas_last_light_pct = -1.0
        self._tcas_light_samples.clear()
        for bit in list(runtime.led_bit_state):
            runtime.led_bit_state[bit] = 0
        port = self._serial_ports.get(board_id)
        if port:
            self._tcas_serial_write_immediate(board_id, b'{"panel_power":0}\n')
            runtime.tcas_panel_power_on = False
        self._send_display(0, "    ", board_id, force_log=False)
        self._send_device_pwm("Backlight_Brt", 0, board_id)
        self._send_device_pwm("LED_ATC_FAIL", 0, board_id)
        self._send_sr_mask(0, board_id)

    def _tcas_display_burst_active(self) -> bool:
        now = time.monotonic()
        return any(
            rt.module_name == "ATC-TCAS" and rt.tcas_display_burst_until > now
            for rt in self._runtimes.values()
        )

    def _schedule_tcas_display_burst(
        self, board_id: str, *, seconds: float = 0.85
    ) -> None:
        runtime = self._runtimes.get(board_id)
        if not runtime or board_id not in self._serial_ports:
            return
        runtime.tcas_display_burst_until = time.monotonic() + seconds

    @staticmethod
    def _is_tcas_boot_garbage_display(text: str) -> bool:
        compact = (text or "").strip().replace(" ", "")
        if not compact:
            return True
        if compact == "8888":
            return True
        return bool(all(ch in {"8", "."} for ch in compact) and "8" in compact)

    def _run_tcas_sim_async(
        self,
        board_id: str,
        action,
        *,
        ok_label: str,
        fail_label: str,
        replace_clr: bool = False,
    ) -> None:
        self._enqueue_tcas_sim(
            board_id,
            action,
            ok_label=ok_label,
            fail_label=fail_label,
            replace_clr=replace_clr,
        )

    def _resolve_tcas_display_text(
        self, runtime: BoardRuntime, *, max_age: float = 0.15
    ) -> str:
        now = time.monotonic()
        if (
            runtime.tcas_disp_override
            and now < runtime.tcas_disp_override_until
        ):
            return runtime.tcas_disp_override
        if runtime.tcas_commit_hold_until > now and runtime.tcas_disp_override:
            override = runtime.tcas_disp_override.strip().replace(" ", "")
            if len(override) == 4 and override.isdigit():
                return runtime.tcas_disp_override
            return runtime.tcas_disp_override
        from app.services.tcas_lvars import is_valid_xpdr_code

        cached = runtime.tcas_squawk_cache
        if is_valid_xpdr_code(cached) and now < runtime.tcas_commit_hold_until:
            expected = f"{int(cached):04d}"
            if runtime.tcas_disp_override:
                return runtime.tcas_disp_override
            return expected
        if runtime.tcas_user_cleared:
            if self._lvars:
                from app.services.tcas_commands import fenix_xpdr_is_blank

                if fenix_xpdr_is_blank(self._tcas_lvar_client()):
                    runtime.tcas_user_cleared = False
                else:
                    return runtime.tcas_disp_override or "    "
            return runtime.tcas_disp_override or "    "
        if not self._lvars:
            return "    "
        editing = self._tcas_user_editing(runtime)
        allow_partial = editing or (
            runtime.tcas_edit_char_count > 0
            and runtime.tcas_edit_char_count < 4
        )
        text = (
            _format_tcas_display(
                self._lvars,
                max_age=max_age,
                simvars=self._simvars,
                squawk_cache=runtime,
                allow_partial=allow_partial,
            )
            or "    "
        )
        compact = text.strip().replace(" ", "")
        looks_boot_garbage = self._is_tcas_boot_garbage_display(compact)
        if looks_boot_garbage:
            if runtime.tcas_disp_override and now < runtime.tcas_disp_override_until:
                return runtime.tcas_disp_override
            fallback = self._tcas_squawk_from_runtime(runtime)
            if fallback is not None:
                return f"{fallback:04d}"[-4:]
            previous = runtime.last_display_text.get(0)
            if previous and previous.strip().replace(" ", "") not in {"8888", compact}:
                return previous
            return "    "
        if runtime.tcas_disp_override and text.strip() == runtime.tcas_disp_override.strip():
            runtime.tcas_disp_override = None
            runtime.tcas_edit_char_count = -1
        if (
            is_valid_xpdr_code(cached)
            and not editing
            and not allow_partial
            and now >= runtime.tcas_commit_hold_until
        ):
            expected = f"{int(cached):04d}"
            got = text.replace(" ", "")
            if got.isdigit() and got != expected and int(got) != int(cached):
                return expected
        ack_fallback = self._tcas_hw_ack_display(runtime)
        compact = text.strip().replace(" ", "")
        if (
            ack_fallback
            and (not compact or self._is_tcas_boot_garbage_display(compact))
            and not editing
            and not runtime.tcas_user_cleared
        ):
            return ack_fallback
        return text

    def _refresh_tcas_display_now(self, board_id: str, *, repeat: int = 1) -> None:
        if not self._lvars:
            return
        runtime = self._runtimes.get(board_id)
        if not runtime or runtime.module_name != "ATC-TCAS":
            return
        if board_id not in self._serial_ports:
            return
        if self._tcas_user_editing(runtime):
            return
        if runtime.tcas_maq_mode:
            self._sync_maq_atc_outputs(board_id, force=repeat > 1)
            return
        text = self._resolve_tcas_display_text(runtime, max_age=0.0)
        if not repeat and runtime.last_display_text.get(0) == text:
            return
        self._send_display(0, text, board_id)

    def _push_tcas_display_heartbeat(self) -> None:
        if not self._lvars:
            return
        for board_id, runtime in self._runtimes.items():
            if runtime.module_name != "ATC-TCAS":
                continue
            if board_id not in self._serial_ports:
                continue
            self._refresh_tcas_display_now(board_id)

    def _refresh_all_displays(self, board_id: str, *, force: bool = False) -> None:
        if not self._lvars:
            return

        runtime = self._runtimes.get(board_id)
        if not runtime or board_id not in self._serial_ports:
            return

        if runtime.module_name == "ATC-TCAS":
            self._refresh_tcas_display_now(board_id, repeat=1)
            return
        if runtime.module_name == "Chrono":
            self._refresh_chrono_displays(board_id, force=force)
            return

        read_age = 0.0
        if _is_rmp_module(runtime.module_name):
            profile = self._rmp_profile_for_runtime(runtime)
            if profile is not None and self._rmp_xfer_blocks_sim_display(
                runtime, profile, time.monotonic()
            ):
                return
            if not getattr(runtime, "rmp_display_resync_done", False):
                return
            total = len(runtime.display_mappings)
            if total <= 0:
                return
            idx = int(runtime.display_cursor) % total
            module, mapping = runtime.display_mappings[idx]
            runtime.display_cursor = (idx + 1) % total
            if (
                module == RMP_STDBY_DISPLAY_MODULE
                and self._rmp_standby_local_active(runtime)
            ):
                return
            text = _format_display_text(
                mapping,
                self._lvars,
                max_age=read_age,
                runtime=runtime,
                display_module=module,
                rmp_profile=profile,
            )
            if text is None:
                return
            safe = _rmp_hardware_display_text(text)
            if not force and runtime.last_display_text.get(module) == safe:
                return
            self._send_display(module, text, board_id, force_log=force)
            return

        for module, mapping in runtime.display_mappings:
            text = _format_display_text(
                mapping,
                self._lvars,
                max_age=read_age,
                runtime=runtime,
                display_module=module,
                rmp_profile=self._rmp_profile_for_runtime(runtime)
                if _is_rmp_module(runtime.module_name)
                else None,
            )
            if text is None:
                continue
            safe = (
                _rmp_hardware_display_text(text)
                if _is_rmp_module(runtime.module_name)
                else text.replace("\\", "").replace('"', "")[:7].ljust(7)
            )
            if not force and runtime.last_display_text.get(module) == safe:
                continue
            self._send_display(module, text, board_id, force_log=force)

    def _process_tcas_display_lvar(self, name: str, value: float) -> None:
        key = _normalize_subscribe_key(name)
        if "S_PED_ATC" in key:
            from app.services.tcas_mf_writer import note_ped_atc_push

            short = key[2:] if key.startswith("L:") else key
            note_ped_atc_push(short, value)
        if key in TCAS_LIGHT_PUSH_KEYS:
            self._tcas_note_light_sample(name, value)
            self._tcas_bl_dirty = True
            is_ped = "A_PED_LIGHTING_PEDESTAL" in key
            for _bid, rt in self._runtimes.items():
                if rt.module_name != "ATC-TCAS":
                    continue
                if is_ped:
                    rt.tcas_lighting_seen = True
                    rt.tcas_lighting_confirmed = True
                break
            return
        if key not in TCAS_DISPLAY_LIVE_LVARS:
            return
        now = time.monotonic()
        for board_id, runtime in self._runtimes.items():
            if runtime.module_name != "ATC-TCAS":
                continue
            if board_id not in self._serial_ports:
                continue
            if runtime.disco_active or not runtime.splash_cleared:
                continue
            if self._tcas_user_editing(runtime) or runtime.tcas_user_cleared:
                continue
            runtime.tcas_display_burst_until = max(
                runtime.tcas_display_burst_until,
                now + 0.45,
            )
            runtime.tcas_display_dirty = True

    def _setup_tcas_display_listener(self) -> None:
        from app.services.sim_backend.wasm_push import add_lvar_listener, remove_lvar_listener

        if self._tcas_display_listener is not None:
            remove_lvar_listener(self._tcas_display_listener)

        if not hasattr(self, "_tcas_lvar_queue"):
            self._tcas_lvar_queue = queue.Queue()

        def _on_tcas_display_lvar(name: str, value: float) -> None:
            if not self._running:
                return
            self._tcas_lvar_queue.put((name, value))

        self._tcas_display_listener = _on_tcas_display_lvar
        add_lvar_listener(_on_tcas_display_lvar)

    def _subscribe_tcas_sim_lvars(self) -> None:
        if not self._sim_backend:
            return
        if self._tcas_lvars_subscribed:
            return
        names = list(TCAS_SUBSCRIBE_LVARS)
        for probe in TCAS_LIGHTING_SUBSCRIBE:
            if probe not in names:
                names.append(probe)
        live_names = {
            name
            for name in names
            if _normalize_subscribe_key(name) in TCAS_DISPLAY_LIVE_LVARS
        }
        for probe in (
            *TCAS_INTEGRAL_LIGHT_LVARS,
            *TCAS_LIGHTING_LIVE,
            *TCAS_LIGHTING_SUBSCRIBE,
        ):
            live_names.add(probe)
        # S_PED_ATC_* sind +2-Zähler — live halten, damit das RMW (+2) immer
        # den aktuellen Fenix-Zählerstand liest.
        for name in names:
            if "S_PED_ATC" in _normalize_subscribe_key(name):
                live_names.add(name)
        from wasm_interface import WasmClientInterface

        for live in list(live_names):
            live_names.add(WasmClientInterface._normalize_lvar_name(live))
        subscribed = False
        from app.services.wasm_interface_service import WasmInterfaceService

        iface = WasmInterfaceService.instance()
        if iface.is_connected:
            subscribed = iface.subscribe_lvars(names, live_names=live_names) or subscribed
        if hasattr(self._sim_backend, "subscribe_lvars"):
            try:
                subscribed = (
                    self._sim_backend.subscribe_lvars(names, live_names=live_names)
                    or subscribed
                )
            except TypeError:
                try:
                    subscribed = self._sim_backend.subscribe_lvars(names) or subscribed
                except Exception:
                    pass
            except Exception:
                pass
        if subscribed:
            self._tcas_lvars_subscribed = True
            self._setup_tcas_display_listener()
            self.log_message.emit(
                f"ATC-TCAS: LVars abonniert — Display live ({len(live_names)}), "
                "Backlight poll.",
                "info",
            )
        elif not self._fenix_wasm_live():
            self.log_message.emit(
                "ATC-TCAS: wasm_interface.py wartet auf MSFS — "
                "mobiflight-event-module im Community-Ordner prüfen.",
                "warn",
            )

    @staticmethod
    def _tcas_hardware_stuck_boot(runtime: BoardRuntime) -> bool:
        ack_text = (getattr(runtime, "tcas_hw_ack_text", "") or "").strip().replace(
            " ", ""
        )
        ack_at = float(getattr(runtime, "tcas_hw_ack_at", 0.0) or 0.0)
        if (
            ack_text
            and ack_at
            and time.monotonic() - ack_at < 120.0
            and not FenixBridgeWorker._is_tcas_boot_garbage_display(ack_text)
        ):
            pending = (
                getattr(runtime, "tcas_disp_pending_text", "") or ""
            ).strip().replace(" ", "")
            if pending and pending != ack_text:
                runtime.tcas_display_stuck_boot = True
                return True
            runtime.tcas_display_stuck_boot = False
            return False
        if getattr(runtime, "tcas_display_stuck_boot", False):
            since = float(getattr(runtime, "tcas_display_stuck_since", 0.0) or 0.0)
            if since and time.monotonic() - since > 45.0:
                runtime.tcas_display_stuck_boot = False
                return False
            return True
        text = (runtime.last_display_text.get(0) or "").strip().replace(" ", "")
        return FenixBridgeWorker._is_tcas_boot_garbage_display(text)

    def _poll_tcas_displays(self, *, fast: bool = False) -> None:
        if not self._lvars:
            return

        for board_id, runtime in self._runtimes.items():
            if runtime.module_name != "ATC-TCAS":
                continue
            if board_id not in self._serial_ports:
                continue
            if runtime.disco_active:
                continue
            if runtime.tcas_fw_settings_active:
                continue
            if not runtime.splash_cleared:
                continue
            if self._tcas_user_editing(runtime):
                continue
            now = time.monotonic()
            pending = (getattr(runtime, "tcas_disp_pending_text", "") or "").strip().replace(
                " ", ""
            )
            pending_at = float(getattr(runtime, "tcas_disp_pending_at", 0.0) or 0.0)
            if pending and pending_at > 0.0 and (now - pending_at) >= 0.9:
                ack_compact = (
                    (getattr(runtime, "tcas_hw_ack_text", "") or "")
                    .strip()
                    .replace(" ", "")
                )
                # Panel zeigt den Wert bereits — pending freigeben, kein Resend-Loop
                if ack_compact and ack_compact == pending:
                    runtime.tcas_disp_pending_text = ""
                    runtime.last_display_text[0] = (
                        getattr(runtime, "tcas_hw_ack_text", "") or pending
                    )
                    continue
                repush_key = f"tcas:pending:{board_id}"
                if now - self._unmapped_log_at.get(repush_key, 0.0) >= 2.5:
                    self._unmapped_log_at[repush_key] = now
                    runtime.last_display_text.pop(0, None)
                    runtime.tcas_force_disp_resend = True
                    self._tcas_disp_hw_reset(board_id)
                    self._send_display(0, pending, board_id, force_log=False)
                    self._tcas_disp_hw_refresh(board_id)
                    continue
            if getattr(runtime, "tcas_display_stuck_boot", False):
                stuck_key = f"tcas:stuck:{board_id}"
                stuck_since = float(
                    getattr(runtime, "tcas_display_stuck_since", 0.0) or 0.0
                )
                if stuck_since and (now - stuck_since) >= 3.0:
                    if now - self._unmapped_log_at.get(stuck_key, 0.0) >= 3.0:
                        self._unmapped_log_at[stuck_key] = now
                        runtime.last_display_text.pop(0, None)
                        self._force_tcas_squawk_sync(board_id)
                        continue
            hw_stuck_boot = self._tcas_hardware_stuck_boot(runtime)
            due_at = self._tcas_startup_resync_due_at.get(board_id, 0.0)
            if due_at > 0.0 and now >= due_at:
                attempts = int(self._tcas_startup_resync_attempts.get(board_id, 0))
                probe_text = self._resolve_tcas_display_text(runtime, max_age=0.0)
                should_recover = self._is_tcas_boot_garbage_display(probe_text) or hw_stuck_boot
                startup_window = (
                    now - float(runtime.tcas_serial_opened_at or 0.0) < 90.0
                )
                if (
                    self._tcas_has_valid_hw_ack(runtime)
                    and not should_recover
                    and not startup_window
                ):
                    should_recover = False
                    self._tcas_startup_resync_due_at.pop(board_id, None)
                    self._tcas_startup_resync_attempts.pop(board_id, None)
                    runtime.tcas_display_stuck_boot = False
                elif attempts == 0 and not should_recover:
                    self._force_tcas_squawk_sync(board_id)
                    self._tcas_startup_resync_attempts[board_id] = 1
                    self._tcas_startup_resync_due_at[board_id] = now + 1.5
                    continue
                if should_recover and attempts < 4:
                    self._recover_tcas_startup(board_id, power_cycle=False)
                    self._tcas_startup_resync_attempts[board_id] = attempts + 1
                    self._tcas_startup_resync_due_at[board_id] = now + 0.85
                    if attempts == 0 and (
                        self._is_tcas_boot_garbage_display(probe_text) or hw_stuck_boot
                    ):
                        self.log_message.emit(
                            "ATC-TCAS: Startup-Resync aktiv (Display-Bootmuster erkannt).",
                            "warn",
                        )
                else:
                    self._tcas_startup_resync_due_at.pop(board_id, None)
                    self._tcas_startup_resync_attempts.pop(board_id, None)
                    runtime.tcas_display_stuck_boot = False
            elif hw_stuck_boot:
                if self._tcas_has_valid_hw_ack(runtime):
                    runtime.tcas_display_stuck_boot = False
                elif now - float(runtime.tcas_serial_opened_at or 0.0) < 6.0:
                    pass
                else:
                    repush_key = f"tcas:hw-boot:{board_id}"
                    if now - self._unmapped_log_at.get(repush_key, 0.0) >= 20.0:
                        self._unmapped_log_at[repush_key] = now
                        runtime.last_display_text.pop(0, None)
                        runtime.tcas_display_dirty = True
                        self._force_tcas_squawk_sync(board_id)
                        self.log_message.emit(
                            "ATC-TCAS: Display-Resync (Squawk erneut gesendet).",
                            "info",
                        )
            else:
                probe_text = self._resolve_tcas_display_text(runtime, max_age=0.0)
                expected = self._resolve_tcas_boot_display(runtime)
                probe_compact = probe_text.strip().replace(" ", "")
                expected_compact = expected.strip().replace(" ", "")
                needs_repush = self._is_tcas_boot_garbage_display(probe_compact) or (
                    expected_compact
                    and probe_compact != expected_compact
                )
                repush_key = f"tcas:repush:{board_id}"
                if (
                    needs_repush
                    and now - self._unmapped_log_at.get(repush_key, 0.0) >= 8.0
                ):
                    self._unmapped_log_at[repush_key] = now
                    runtime.last_display_text.pop(0, None)
                    runtime.tcas_display_dirty = True
                    self._force_tcas_squawk_sync(board_id)
            if (
                runtime.tcas_disp_override
                and (
                    now < runtime.tcas_disp_override_until
                    or runtime.tcas_commit_hold_until > now
                )
            ):
                continue
            if runtime.tcas_user_cleared:
                continue
            dirty = runtime.tcas_display_dirty
            if dirty:
                runtime.tcas_display_dirty = False
                runtime.last_display_text.pop(0, None)
            max_age = 0.0 if (fast or dirty) else 0.05
            if runtime.tcas_maq_mode:
                dsp1, dsp2, dsp3 = self._resolve_maq_atc_display(runtime, max_age=max_age)
                key = f"{dsp1}|{dsp2}|{dsp3}"
                previous = runtime.last_display_text.get(0)
                if previous != key:
                    runtime.last_display_text[0] = key
                    self._sync_maq_atc_outputs(board_id)
                continue
            text = self._resolve_tcas_display_text(runtime, max_age=max_age)
            previous = runtime.last_display_text.get(0)
            if previous != text:
                self._send_display(0, text, board_id)

    def _poll_displays(self) -> None:
        if not self._lvars:
            return

        now = time.monotonic()
        for board_id, runtime in self._runtimes.items():
            if board_id not in self._serial_ports:
                continue
            if runtime.disco_active:
                continue
            if runtime.module_name == "ATC-TCAS":
                continue
            if not runtime.display_mappings:
                continue
            if not runtime.splash_cleared:
                continue
            if _is_rmp_module(runtime.module_name):
                continue
            if not _rmp_outputs_active(runtime, now):
                continue
            rmp_xfer_locked = False
            if _is_rmp_module(runtime.module_name):
                profile = self._rmp_profile_for_runtime(runtime)
                if profile is not None and self._rmp_xfer_blocks_sim_display(
                    runtime, profile, now
                ):
                    rmp_xfer_locked = True

            total = len(runtime.display_mappings)
            batch = total if _is_rmp_module(runtime.module_name) else min(2, total)
            for offset in range(batch):
                module, mapping = runtime.display_mappings[
                    (runtime.display_cursor + offset) % total
                ]
                if rmp_xfer_locked and module in (0, RMP_STDBY_DISPLAY_MODULE):
                    continue
                if (
                    _is_rmp_module(runtime.module_name)
                    and module == RMP_STDBY_DISPLAY_MODULE
                    and self._rmp_standby_local_active(runtime)
                ):
                    continue
                text = _format_display_text(
                    mapping,
                    self._lvars,
                    max_age=0.0,
                    runtime=runtime,
                    display_module=module,
                    rmp_profile=self._rmp_profile_for_runtime(runtime)
                    if _is_rmp_module(runtime.module_name)
                    else None,
                )
                if text is None:
                    continue
                safe = _rmp_hardware_display_text(text)
                previous = runtime.last_display_text.get(module)
                if previous == safe:
                    continue
                self._send_display(module, text, board_id)

            runtime.display_cursor = (runtime.display_cursor + batch) % max(1, total)

    def _send_display(
        self,
        module: int,
        text: str,
        board_id: str,
        *,
        force_log: bool = False,
        skip_xfer_block: bool = False,
    ) -> None:
        runtime = self._runtimes.get(board_id)
        if runtime and runtime.module_name == "ATC-TCAS":
            width = 4
        elif runtime and runtime.module_name == "Chrono":
            width = 8  # HH.MM.SS inkl. Punkte
        else:
            width = 7
        if runtime and _is_rmp_module(runtime.module_name):
            if text is None:
                return
            safe = _rmp_hardware_display_text(str(text))
            profile = self._rmp_profile_for_runtime(runtime)
            # Nie C-/C-00 ohne exklusiven NAV — Display flackert/geht „aus“.
            if safe.startswith("C-") and not _rmp_nav_course_display_allowed(
                self._lvars, profile
            ):
                return
            if (
                not skip_xfer_block
                and profile is not None
                and self._rmp_xfer_blocks_display_write(
                    runtime, profile, module, safe
                )
            ):
                return
            if runtime.last_display_text.get(module) == safe and not force_log:
                return
        else:
            safe = text.replace("\\", "").replace('"', "")[:width].ljust(width)
        if runtime and runtime.module_name == "ATC-TCAS":
            compact = safe.strip().replace(" ", "")
            if (
                (not compact or self._is_tcas_boot_garbage_display(compact))
                and not runtime.tcas_user_cleared
                and not self._tcas_user_editing(runtime)
            ):
                ack_text = self._tcas_hw_ack_display(runtime)
                if ack_text:
                    safe = ack_text.replace("\\", "").replace('"', "")[:width].ljust(width)
                    compact = safe.strip().replace(" ", "")
            # Panel zeigt den Wert schon (ACK) — kein USB/Log-Flood
            ack_now = (
                (getattr(runtime, "tcas_hw_ack_text", "") or "")
                .strip()
                .replace(" ", "")
            )
            if (
                compact
                and ack_now == compact
                and self._tcas_has_valid_hw_ack(runtime, max_age=120.0)
            ):
                runtime.last_display_text[0] = safe
                runtime.tcas_disp_pending_text = ""
                return
            if runtime.last_display_text.get(0) == safe and not force_log:
                return
        port = self._serial_ports.get(board_id)
        if not port:
            return
        if runtime and _is_rmp_module(runtime.module_name):
            if self._shutting_down or self._serial_writes_paused(board_id):
                return
            if not getattr(runtime, "rmp_display_resync_done", False):
                return
            last_at = float(getattr(self, "_rmp_last_display_write_at", {}).get(board_id, 0.0))
            now_disp = time.monotonic()
            if now_disp - last_at < 0.12:
                return
            # 2026-07-12: guarded_write_nowait() statt blockierendem
            # port.write() -- diese Anzeige wird bei JEDEM einzelnen
            # Encoder-Tick neu geschrieben (siehe
            # _rmp_optimistic_encoder_display()). Der bisherige blockierende
            # Write wartet ueber den Hardguard bis zu 0.5s auf das Ergebnis
            # UND haelt dabei den gesamten Bridge-Haupt-Thread an -- inkl.
            # dem Lesen neuer Encoder-Impulse/Tasten fuer ALLE Boards, nicht
            # nur RMP. Bei einem etwas langsameren USB-Link (wie er bei
            # diesem Rig fuer mehrere Boards bereits beobachtet wurde,
            # siehe "Serial-Write kurz fehlgeschlagen"-Meldungen) summiert
            # sich das beim schnellen Drehen zu genau dem beobachteten
            # "Encoder blockiert teilweise extrem lahm"-Symptom. Da der
            # Anzeigetext ohnehin vom naechsten Tick sofort ueberschrieben
            # wird, ist ein Fire-and-Forget-Write hier unkritisch -- die
            # Schreibreihenfolge bleibt durch den Worker-Thread FIFO
            # erhalten, nur der Aufrufer blockiert nicht mehr.
            try:
                self._pedestal_serial_pace()
                guarded_write_nowait(
                    port, build_rmp_dsp_command(module=module, text=safe).encode("utf-8")
                )
                self._rmp_last_display_write_at[board_id] = time.monotonic()
            except Exception as exc:
                if not self._serial_in_write_grace(board_id, runtime):
                    # USB-Hub überlastet — Warnung stark drosseln (sonst Log-Flut).
                    wkey = f"disp-write-fail:{board_id}"
                    now_w = time.monotonic()
                    if now_w - self._unmapped_log_at.get(wkey, 0.0) >= 20.0:
                        self._unmapped_log_at[wkey] = now_w
                        self.log_message.emit(
                            f"[{runtime.module_name}] Display-Write Timeout "
                            f"(USB ausgelastet) — Display holt nach.",
                            "warn",
                        )
                    self._note_serial_write_failure(board_id, runtime, exc)
            runtime.last_display_text[module] = safe
        elif runtime and runtime.module_name == "ATC-TCAS":
            if not getattr(runtime, "tcas_panel_power_on", True):
                self._tcas_serial_write_immediate(board_id, b'{"panel_power":1}\n')
                runtime.tcas_panel_power_on = True
            self._tcas_ensure_max7219_brightness(board_id)
            compact = safe.strip().replace(" ", "")
            runtime.tcas_disp_pending_text = compact
            runtime.tcas_disp_pending_at = time.monotonic()
            payload = f'{{"disp":{module},"text":"{safe}"}}\n'
            self._tcas_serial_write_immediate(board_id, payload)
            try:
                guarded_flush(port)
            except (serial.SerialException, OSError, PermissionError):
                pass
            self._tcas_disp_hw_refresh(board_id)
            try:
                self._tcas_hold_backlight_on(board_id)
            except Exception:
                pass
        else:
            # Chrono Feltypaede 1.6+: JSON + DISP0:… (Tokenizer ohne JSON-Lib)
            if runtime and runtime.module_name == "Chrono":
                # Nur DISP — DISP_BL nicht bei jedem Tick (sonst Flackern).
                chrono_txt = safe.strip() or "0"
                payload = f"DISP{int(module)}:{chrono_txt};\n"
                safe = chrono_txt.ljust(width)
                # DISP_BL einmalig / bei Änderung.
                want_bl = max(
                    0,
                    min(
                        15,
                        int(runtime.last_output_values.get("DISP_BL", 12) or 12),
                    ),
                )
                sent_bl = int(getattr(runtime, "chrono_disp_bl_sent", -1))
                if sent_bl != want_bl:
                    payload += f"DISP_BL:{want_bl};\n"
                    runtime.chrono_disp_bl_sent = want_bl
            else:
                payload = f'{{"disp":{module},"text":"{safe}"}}\n'
            try:
                port.write(payload.encode("utf-8"))
            except serial.SerialException:
                pass
            if runtime is not None:
                runtime.last_display_text[module] = safe
        if runtime and _is_rmp_module(runtime.module_name):
            log_key = f"{board_id}:disp:{module}"
            now = time.monotonic()
            if force_log or (
                self._last_tcas_disp_log.get(log_key) != safe
                and now - self._last_tcas_disp_log_at.get(log_key, 0.0) >= 0.25
            ):
                self._last_tcas_disp_log[log_key] = safe
                self._last_tcas_disp_log_at[log_key] = now
                side = "ACT" if module == 0 else "STBY"
                self.log_message.emit(
                    f"DISP >>> {runtime.module_name}/{side}: «{safe}»",
                    "info",
                )
            return
        if runtime and runtime.module_name == "ATC-TCAS":
            log_key = f"{board_id}:disp_out"
            same = self._last_tcas_disp_log.get(log_key) == safe
            if not same:
                self._last_tcas_disp_log[log_key] = safe
                self._last_tcas_disp_log_at[log_key] = time.monotonic()
                self.log_message.emit(
                    f"DISP >>> {runtime.module_name}: «{safe}»",
                    "info",
                )
            return

    def _drain_lvar_queues(self, *, max_items: int = 48) -> None:
        if hasattr(self, "_lvar_queue"):
            processed = 0
            try:
                while processed < max_items:
                    name, value = self._lvar_queue.get_nowait()
                    try:
                        self._on_output_lvar_push(name, value)
                    except Exception as exc:
                        self.log_message.emit(f"Fehler in _on_output_lvar_push: {exc}", "error")
                    processed += 1
            except queue.Empty:
                pass
        if hasattr(self, "_tcas_lvar_queue"):
            processed = 0
            try:
                while processed < max_items:
                    name, value = self._tcas_lvar_queue.get_nowait()
                    try:
                        self._process_tcas_display_lvar(name, value)
                    except Exception as exc:
                        self.log_message.emit(f"Fehler in _process_tcas_display_lvar: {exc}", "error")
                    processed += 1
            except queue.Empty:
                pass
        if self._tcas_bl_dirty or self._cpt_door_bl_dirty or self._wxr_bl_dirty:
            self._apply_deferred_backlight_syncs()

    def _cleanup(self) -> None:
        if self._wasm_push_listener is not None:
            from app.services.sim_backend.wasm_push import remove_listener

            remove_listener(self._wasm_push_listener)
            self._wasm_push_listener = None
        if self._lvar_output_listener is not None:
            from app.services.sim_backend.wasm_push import remove_lvar_listener

            remove_lvar_listener(self._lvar_output_listener)
            self._lvar_output_listener = None
        if self._tcas_display_listener is not None:
            from app.services.sim_backend.wasm_push import remove_lvar_listener

            remove_lvar_listener(self._tcas_display_listener)
            self._tcas_display_listener = None
        self._tcas_lvars_subscribed = False
        self._tcas_serial_coalesce.clear()
        self._wasm_output_push_active = False
        self._lvar_output_bindings.clear()
        self._sim_write_queue.clear()
        self._sim_write_pending.clear()
        self._sim_write_pending_keys.clear()
        if self._serial_ports:
            try:
                self._shutdown_all_panels()
            except Exception as exc:
                self.log_message.emit(
                    f"Panel-Shutdown abgesichert (Fehler unterdrückt): {exc}",
                    "warn",
                )
        for board_id in list(self._runtimes.keys()):
            self.pcb_active_changed.emit(board_id, False)
        for port in self._serial_ports.values():
            try:
                clear_live_port_module(getattr(port, "port", "") or "")
            except Exception:
                pass
            safe_close_serial(port)
        self._serial_ports.clear()
        if self._sim_backend is not None:
            try:
                release_shared_sim_backend()
            except Exception:
                pass
            self._sim_backend = None
        self._tcas_lvars_ready = False
        self._lvars = None
        self._hevents = None
        self._simvars = None

    def _wasm_output_path_ready(self) -> bool:
        if self._lvars is not None:
            return True
        from app.services.wasm_interface_service import WasmInterfaceService

        if WasmInterfaceService.instance().is_connected:
            return True
        backend = self._sim_backend
        return backend is not None and bool(getattr(backend, "wasm_lvars_ready", False))

    def _pedestal_serial_pace(self) -> None:
        """Mindestabstand zwischen USB-Writes am Pedestal-Hub (getrennte COM-Ports)."""
        now = time.monotonic()
        gap = 0.005
        wait = self._last_pedestal_usb_write_at + gap - now
        if wait > 0:
            time.sleep(wait)
        self._last_pedestal_usb_write_at = time.monotonic()

    def _pedestal_rmp_stable_for_acp(self) -> bool:
        now = time.monotonic()
        if now < float(self._usb_bus_calm_until or 0.0):
            return False
        if now < float(self._serial_hub_freeze_until or 0.0):
            return False
        for board_id in self._rmp_board_ids():
            if board_id not in self._serial_ports:
                continue
            runtime = self._runtimes.get(board_id)
            if runtime is None or runtime.disco_active:
                continue
            if board_id in self._serial_bus_dead:
                return False
            if not runtime.hardware_ready:
                return False
        return True

    def _seed_acp_annu_subscribe_names(self, subscribe_names: list[str]) -> None:
        seen = set(subscribe_names)
        for ann_lvar in (
            *ACP_GSX_LED_LVARS.values(),
            *ACP_ANNU_SUBSCRIBE_LVARS,
        ):
            if ann_lvar not in seen:
                subscribe_names.append(ann_lvar)
                seen.add(ann_lvar)

    def _setup_acp_annu_output_push(self) -> bool:
        """I_ASP_* abonnieren — auch wenn ACP nur über Panel-Hub-Sidecar läuft."""
        has_serial_acp = any(
            _is_acp_module(rt.module_name) and bid in self._serial_ports
            for bid, rt in self._runtimes.items()
        )
        skip_sidecar = bool(
            self._local_skip_modules.intersection({"ACP", "ACP-FO"})
        )
        if not has_serial_acp and not skip_sidecar:
            return False
        if not self._wasm_output_path_ready():
            return False
        names: list[str] = []
        self._seed_acp_annu_subscribe_names(names)
        if not names:
            return False
        from app.services.wasm_interface_service import WasmInterfaceService

        live = {
            _normalize_subscribe_key(name)
            for name in names
            if "I_ASP" in name.upper() or "A_PED_LIGHTING" in name.upper()
        }
        iface = WasmInterfaceService.instance()
        subscribed = False
        if iface.is_connected:
            subscribed = bool(iface.subscribe_lvars(names, live_names=live))
        backend = self._sim_backend
        if backend is not None and hasattr(backend, "subscribe_lvars"):
            try:
                subscribed = bool(
                    backend.subscribe_lvars(names, live_names=live)
                ) or subscribed
            except TypeError:
                try:
                    subscribed = bool(backend.subscribe_lvars(names)) or subscribed
                except Exception:
                    pass
            except Exception:
                pass
        if subscribed or self._wasm_output_path_ready():
            self._wasm_output_push_active = True
            now = time.monotonic()
            if now - self._acp_output_push_ui_at >= 12.0:
                self._acp_output_push_ui_at = now
                self.log_message.emit(
                    f"ACP Output-Push: {len(names)} I_ASP_* LVars "
                    f"({'Live' if subscribed else 'Poll'})",
                    "ok",
                )
            return True
        return False

    def _try_wasm_upgrade(self):
        from app.services.sim_backend.shared import try_upgrade_shared_backend_to_wasm

        upgraded = try_upgrade_shared_backend_to_wasm(self._settings)
        if upgraded is not None and getattr(upgraded, "wasm_lvars_ready", False):
            return upgraded
        return None

    def _setup_output_lvar_push(self) -> None:
        from app.services.sim_backend.wasm_push import add_lvar_listener, remove_lvar_listener
        from app.services.wasm_interface_service import WasmInterfaceService

        hyd_online = any(
            rt.module_name == "Hyd Fuel" and bid in self._serial_ports
            for bid, rt in self._runtimes.items()
        )
        chrono_online = any(
            rt.module_name == "Chrono" and bid in self._serial_ports
            for bid, rt in self._runtimes.items()
        )
        if (
            not self._settings.output_push_enabled
            and not hyd_online
            and not chrono_online
        ):
            self._setup_acp_annu_output_push()
            return
        if not self._wasm_output_path_ready():
            return

        self._lvar_output_bindings.clear()
        subscribe_names: list[str] = []
        for board_id, runtime in self._runtimes.items():
            if runtime.module_name == "ATC-TCAS":
                continue
            if board_id not in self._serial_ports:
                if not self._acp_sidecar_reachable(board_id, runtime):
                    continue
            for bit, mapping in runtime.led_mappings:
                target = _extract_subscribe_target(mapping.source or "")
                if not target:
                    continue
                key = _normalize_subscribe_key(target)
                self._lvar_output_bindings.setdefault(key, []).append(
                    LvarOutputBinding(board_id, "led", mapping, bit=bit)
                )
                if target not in subscribe_names:
                    subscribe_names.append(target)
            for mapping in runtime.pwm_outputs:
                target = _extract_subscribe_target(mapping.source or "")
                if not target:
                    continue
                key = _normalize_subscribe_key(target)
                self._lvar_output_bindings.setdefault(key, []).append(
                    LvarOutputBinding(board_id, "pwm", mapping)
                )
                if target not in subscribe_names:
                    subscribe_names.append(target)
            for module, mapping in runtime.display_mappings:
                target = _extract_subscribe_target(mapping.source or "")
                if not target:
                    continue
                key = _normalize_subscribe_key(target)
                self._lvar_output_bindings.setdefault(key, []).append(
                    LvarOutputBinding(
                        board_id,
                        "display",
                        mapping,
                        display_module=module,
                    )
                )
                if target not in subscribe_names:
                    subscribe_names.append(target)

        if any(
            _is_acp_module(rt.module_name)
            and (
                bid in self._serial_ports
                or self._acp_sidecar_reachable(bid, rt)
            )
            for bid, rt in self._runtimes.items()
        ):
            self._seed_acp_annu_subscribe_names(subscribe_names)

        if not subscribe_names:
            has_acp = any(
                _is_acp_module(rt.module_name)
                and (
                    bid in self._serial_ports
                    or self._acp_sidecar_reachable(bid, rt)
                )
                for bid, rt in self._runtimes.items()
            )
            if has_acp:
                _log.warning(
                    "Output Live-Push: keine LVar-Ziele (ACP verbunden, LED-Mappings prüfen)"
                )
            return

        if any(
            _is_rmp_module(rt.module_name) and bid in self._serial_ports
            for bid, rt in self._runtimes.items()
        ):
            for name in RMP_LIVE_LVARS:
                if name not in subscribe_names:
                    subscribe_names.append(name)
            for probe in TCAS_LIGHTING_SUBSCRIBE:
                if probe not in subscribe_names:
                    subscribe_names.append(probe)

        if any(
            rt.module_name == "PED-WXR" and bid in self._serial_ports
            for bid, rt in self._runtimes.items()
        ):
            for probe in WXR_LIGHT_PROBE_TARGETS:
                if probe not in subscribe_names:
                    subscribe_names.append(probe)

        if any(
            _is_acp_module(rt.module_name) and bid in self._serial_ports
            for bid, rt in self._runtimes.items()
        ):
            acp_lvar_targets = 0
            for bid, runtime in self._runtimes.items():
                if bid not in self._serial_ports or not _is_acp_module(runtime.module_name):
                    continue
                seen_input_keys: set[str] = set()
                for mapping in runtime.input_index.values():
                    dedupe_key = (
                        getattr(mapping, "hardware_name", "")
                        or getattr(mapping, "name", "")
                        or str(id(mapping))
                    )
                    if dedupe_key in seen_input_keys:
                        continue
                    seen_input_keys.add(dedupe_key)
                    for action in (
                        mapping.action_on,
                        mapping.action_off,
                        getattr(mapping, "action_left", ""),
                        getattr(mapping, "action_right", ""),
                    ):
                        target = _extract_write_lvar(action or "")
                        if not target:
                            continue
                        acp_lvar_targets += 1
                        if target not in subscribe_names:
                            subscribe_names.append(target)
            for ann_lvar in ACP_GSX_LED_LVARS.values():
                if ann_lvar not in subscribe_names:
                    subscribe_names.append(ann_lvar)
            for ann_lvar in ACP_ANNU_SUBSCRIBE_LVARS:
                if ann_lvar not in subscribe_names:
                    subscribe_names.append(ann_lvar)
            for crew_lvar in (
                CREW_ANSAGEN_PAX_CALL_LVAR,
                CREW_ANSAGEN_PAX_CALL_ACK_LVAR,
            ):
                if crew_lvar not in subscribe_names:
                    subscribe_names.append(crew_lvar)
            #region debug-point acp-output-push-plan
            debug_event(
                "acp.output_push.plan",
                acp_targets=int(acp_lvar_targets),
                subscribe_names=int(len(subscribe_names)),
            )
            #endregion
            for probe in (
                *TCAS_AC_BUS_LVARS,
                ANN_LT_TEST_LVAR,
                "L:A_PED_LIGHTING_PEDESTAL",
            ):
                key = probe if probe.startswith("L:") else f"L:{probe}"
                if key not in subscribe_names:
                    subscribe_names.append(key)

        if any(
            rt.module_name == "CPT-DOOR" and bid in self._serial_ports
            for bid, rt in self._runtimes.items()
        ):
            for probe in (
                *CPT_DOOR_BACKLIGHT_LVARS,
                *CPT_DOOR_INTEG_PROBE_LVARS,
                "L:A_MIP_LIGHTING_FLOOD_MAIN",
                "L:A_MIP_LIGHTING_FLOOD_PEDESTAL",
                "L:A_FO_LIGHTING_FLOOD_MAIN",
                "L:A_FO_LIGHTING_FLOOD",
                *TCAS_AC_BUS_LVARS,
                ANN_LT_TEST_LVAR,
            ):
                key = probe if probe.startswith("L:") else f"L:{probe}"
                if key not in subscribe_names:
                    subscribe_names.append(key)

        if chrono_online:
            for probe in CHRONO_LIVE_LVARS:
                if probe not in subscribe_names:
                    subscribe_names.append(probe)

        if self._lvar_output_listener is not None:
            remove_lvar_listener(self._lvar_output_listener)

        if not hasattr(self, "_lvar_queue"):
            self._lvar_queue = queue.Queue()

        def _on_lvar(name: str, value: float) -> None:
            self._lvar_queue.put((name, value))

        self._lvar_output_listener = _on_lvar
        add_lvar_listener(_on_lvar)

        backend = self._sim_backend
        live_names = {
            name
            for name in subscribe_names
            if _normalize_subscribe_key(name) in TCAS_LIVE_LVARS
            or _normalize_subscribe_key(name) in RMP_LIVE_LVARS
            or _normalize_subscribe_key(name) in TCAS_LIGHT_PUSH_KEYS
            or "I_PED_RMP" in _normalize_subscribe_key(name)
            or "I_ASP_" in _normalize_subscribe_key(name)
            or "A_ASP_" in _normalize_subscribe_key(name)
            or "S_ASP_" in _normalize_subscribe_key(name)
            or "I_ASP2_" in _normalize_subscribe_key(name)
            or "A_ASP2_" in _normalize_subscribe_key(name)
            or "S_ASP2_" in _normalize_subscribe_key(name)
            or "I_OH_" in _normalize_subscribe_key(name)
            or "MIP_CLOCK" in _normalize_subscribe_key(name)
            or "ZULU" in _normalize_subscribe_key(name)
        }
        if chrono_online:
            for probe in CHRONO_LIVE_LVARS:
                live_names.add(probe)
        from wasm_interface import WasmClientInterface

        for probe in TCAS_LIGHTING_LIVE:
            live_names.add(probe)
            live_names.add(WasmClientInterface._normalize_lvar_name(probe))
        for probe in (*CPT_DOOR_BACKLIGHT_LVARS, *CPT_DOOR_INTEG_PROBE_LVARS):
            live_names.add(probe)
            live_names.add(WasmClientInterface._normalize_lvar_name(probe))
        subscribed = False
        iface = WasmInterfaceService.instance()
        if iface.is_connected:
            subscribed = iface.subscribe_lvars(
                subscribe_names, live_names=live_names
            )
        if backend is not None and hasattr(backend, "subscribe_lvars"):
            try:
                subscribed = backend.subscribe_lvars(
                    subscribe_names, live_names=live_names
                ) or subscribed
            except TypeError:
                try:
                    subscribed = backend.subscribe_lvars(subscribe_names) or subscribed
                except Exception:
                    pass
            except Exception:
                pass
        if subscribed or (self._wasm_output_path_ready() and subscribe_names):
            self._wasm_output_push_active = True
            route = "wasm_interface.py (MobiFlight-WASM Live)"
            #region debug-point acp-output-push-active
            if any(
                _is_acp_module(rt.module_name) and bid in self._serial_ports
                for bid, rt in self._runtimes.items()
            ):
                debug_event(
                    "acp.output_push.active",
                    subscribe_names=int(len(subscribe_names)),
                    live_names=int(len(live_names)),
                    route=str(route),
                )
            #endregion
            now = time.monotonic()
            if now - self._output_push_ui_log_at >= 30.0:
                self._output_push_ui_log_at = now
                self.log_message.emit(
                    f"Output Live-Push: {len(subscribe_names)} LVars "
                    f"({', '.join(n.replace('L:', '') for n in subscribe_names[:4])}"
                    f"{', …' if len(subscribe_names) > 4 else ''}) "
                    f"via {route}.",
                    "ok",
                )
            _log.info(
                "Output Live-Push: %s LVars via %s",
                len(subscribe_names),
                route,
            )
            for bid, rt in self._runtimes.items():
                if bid in self._serial_ports and _is_acp_module(rt.module_name):
                    self._refresh_all_leds(bid, force=True)
                    self._acp_sync_backlight(bid, force=True)
                    self._acp_log_annu_diag(
                        bid,
                        "Output Live-Push aktiv — Sim→LED Sync",
                        force=True,
                    )

    def _on_output_lvar_push(self, lvar_name: str, value: float) -> None:
        if not self._running or not self._wasm_output_push_active:
            return
        key = _normalize_subscribe_key(lvar_name)

        if "E_PED_RMP" in key:
            from app.services.rmp_mf_writer import note_e_ped_rmp_push

            note_e_ped_rmp_push(key, value)

        if "N_PED_RMP" in key and ("_STDBY" in key.upper() or "_ACTIVE" in key.upper()):
            self._rmp_on_rmp_freq_push(lvar_name)

        if self._wxr_board_ids() and key in WXR_LIGHT_PROBE_KEYS:
            wxr_confirmed = any(
                self._runtimes.get(wid) is not None
                and self._runtimes[wid].wxr_lighting_confirmed
                for wid in self._wxr_board_ids()
            )
            if value > 0.01 or wxr_confirmed:
                if self._wxr_note_light_sample(key, value):
                    self._wxr_bl_dirty = True
                    for wxr_id in self._wxr_board_ids():
                        wxr_rt = self._runtimes.get(wxr_id)
                        if wxr_rt and wxr_rt.wxr_backlight_init_done:
                            self._wxr_sync_backlight(wxr_id, force=True)

        # Chrono: nur bei echter Änderung refreshen (N_*=0-Spam = Flackern).
        if "MIP_CLOCK" in key:
            for chrono_id, chrono_rt in self._runtimes.items():
                if chrono_rt.module_name != "Chrono" or chrono_id not in self._serial_ports:
                    continue
                if self._chrono_on_sim_lvar(chrono_id, key, value):
                    self._refresh_chrono_displays(chrono_id, force=True)

        if "A_PED_LIGHTING_PEDESTAL" in key:
            for rmp_id in self._rmp_board_ids():
                rmp_rt = self._runtimes.get(rmp_id)
                if rmp_rt is None:
                    continue
                if value > TCAS_BACKLIGHT_CONFIRM_MIN_PCT:
                    rmp_rt.rmp_lighting_seen = True
                    rmp_rt.rmp_lighting_confirmed = True
                if rmp_rt.rmp_backlight_init_done:
                    self._rmp_sync_backlight(rmp_id, force=True)
                elif (
                    value > TCAS_BACKLIGHT_CONFIRM_MIN_PCT
                    and self._pedestal_ac_powered()
                ):
                    self._rmp_init_backlight(rmp_id)
            for acp_id, acp_rt in self._runtimes.items():
                if not _is_acp_module(acp_rt.module_name):
                    continue
                if not self._acp_sidecar_reachable(acp_id, acp_rt):
                    continue
                if value > TCAS_BACKLIGHT_CONFIRM_MIN_PCT:
                    acp_rt.acp_lighting_confirmed = True
                    acp_rt.acp_lighting_seen = True
                else:
                    acp_rt.acp_lighting_confirmed = False
                if acp_rt.acp_backlight_init_done:
                    self._acp_sync_backlight(acp_id, force=True)
                elif value > TCAS_BACKLIGHT_CONFIRM_MIN_PCT:
                    self._acp_init_backlight(acp_id)
            for ecam_id, ecam_rt in self._runtimes.items():
                if ecam_rt.module_name != "PED-ECAM-SW" or ecam_id not in self._serial_ports:
                    continue
                if value > TCAS_BACKLIGHT_CONFIRM_MIN_PCT:
                    ecam_rt.ecam_lighting_seen = True
                if not ecam_rt.disco_active and not self._ecam_startup_active(
                    ecam_rt, time.monotonic()
                ):
                    self._ecam_sync_backlight(ecam_id, force=True)
            self._tcas_bl_dirty = True
            self._cpt_door_bl_dirty = True
            if self._wxr_board_ids():
                for wxr_id in self._wxr_board_ids():
                    wxr_rt = self._runtimes.get(wxr_id)
                    if wxr_rt and value > TCAS_BACKLIGHT_CONFIRM_MIN_PCT:
                        wxr_rt.wxr_lighting_confirmed = True
                        wxr_rt.wxr_lighting_seen = True
                    if wxr_rt and wxr_rt.wxr_backlight_init_done:
                        self._wxr_sync_backlight(wxr_id, force=True)
                    elif wxr_rt:
                        self._wxr_init_backlight(wxr_id)
                self._wxr_bl_dirty = True

        if ANN_LT_TEST_LVAR.replace("L:", "") in key or "INT_LT_ANN_LT" in key:
            self._tcas_bl_dirty = True
            self._cpt_door_bl_dirty = True
            if self._wxr_board_ids():
                self._wxr_bl_dirty = True
            if self._lvars:
                for rmp_id in self._rmp_board_ids():
                    rmp_rt = self._runtimes.get(rmp_id)
                    if rmp_rt and rmp_rt.rmp_backlight_init_done:
                        self._rmp_sync_backlight(rmp_id, force=True)
                for acp_id, acp_rt in self._runtimes.items():
                    if not _is_acp_module(acp_rt.module_name):
                        continue
                    if not self._acp_sidecar_reachable(acp_id, acp_rt):
                        continue
                    if acp_rt.acp_backlight_init_done:
                        self._acp_sync_backlight(acp_id, force=True)
                    else:
                        self._acp_init_backlight(acp_id)

        if key in TCAS_LIGHT_PUSH_KEYS:
            self._tcas_note_light_sample(lvar_name, value)
            self._tcas_bl_dirty = True
            self._cpt_door_bl_dirty = True
            is_ped = "A_PED_LIGHTING_PEDESTAL" in key
            for _bid, rt in self._runtimes.items():
                if rt.module_name != "ATC-TCAS":
                    continue
                if is_ped:
                    rt.tcas_lighting_seen = True
                    rt.tcas_lighting_confirmed = True
                break
            for acp_id, acp_rt in self._runtimes.items():
                if not _is_acp_module(acp_rt.module_name):
                    continue
                if not self._acp_sidecar_reachable(acp_id, acp_rt):
                    continue
                if is_ped and value > TCAS_BACKLIGHT_CONFIRM_MIN_PCT:
                    acp_rt.acp_lighting_confirmed = True

        if "A_MIP_LIGHTING_INTEG_MAIN" in key and self._lvars:
            for cd_id, cd_rt in self._runtimes.items():
                if (
                    cd_rt.module_name == "CPT-DOOR"
                    and cd_id in self._serial_ports
                ):
                    pct = _tcas_lvar_percent(self._lvars, CPT_DOOR_BACKLIGHT_LVAR)
                    if pct is not None:
                        cd_rt.cpt_door_ped_live = True
                        if pct > TCAS_BACKLIGHT_CONFIRM_MIN_PCT:
                            cd_rt.cpt_door_lighting_confirmed = True
                            cd_rt.cpt_door_lighting_seen = True
                    self._cpt_door_bl_dirty = True
                    self._tcas_bl_dirty = True

        if (
            self._lvars
            and any(
                token in key
                for token in (
                    "A_MIP_LIGHTING_FLOOD_MAIN",
                    "A_MIP_LIGHTING_FLOOD_PEDESTAL",
                    "A_FO_LIGHTING_FLOOD",
                )
            )
        ):
            for cd_id, cd_rt in self._runtimes.items():
                if cd_rt.module_name == "CPT-DOOR" and cd_id in self._serial_ports:
                    flood_main = _tcas_lvar_percent(
                        self._lvars, CPT_DOOR_MIP_FLOOD_MAIN_LVAR
                    )
                    flood_ped = _tcas_lvar_percent(
                        self._lvars, CPT_DOOR_MIP_FLOOD_PED_LVAR
                    )
                    if flood_main is not None or flood_ped is not None:
                        if not getattr(self, "_cpt_door_flood_push_logged", False):
                            self._cpt_door_flood_push_logged = True
                            main_txt = (
                                f"{flood_main:.0f}%"
                                if flood_main is not None
                                else "—"
                            )
                            ped_txt = (
                                f"{flood_ped:.0f}%"
                                if flood_ped is not None
                                else "—"
                            )
                            self.log_message.emit(
                                f"CPT-DOOR: Flood-LVars live — MAIN={main_txt} "
                                f"PED={ped_txt} (VC sollte mit Poti mitgehen).",
                                "ok",
                            )
                    break

        if key in TCAS_POWER_REEVAL_KEYS:
            for board_id, runtime in self._runtimes.items():
                if (
                    runtime.module_name == "ATC-TCAS"
                    and board_id in self._serial_ports
                ):
                    self._tcas_power_reeval.add(board_id)
                    break

        if "S_PED_RMP" in key and "_POWER" in key:
            self._rmp_sync_power_from_sim(key, float(value))

        if key in TCAS_ATC_FAIL_REEVAL_KEYS:
            self._tcas_atc_fail_dirty = True

        if key in TCAS_DISPLAY_REEVAL_KEYS:
            now = time.monotonic()
            for board_id, runtime in self._runtimes.items():
                if (
                    runtime.module_name == "ATC-TCAS"
                    and board_id in self._serial_ports
                    and not runtime.disco_active
                    and runtime.splash_cleared
                    and not self._tcas_user_editing(runtime)
                ):
                    runtime.tcas_display_burst_until = max(
                        runtime.tcas_display_burst_until,
                        now + 0.35,
                    )
                    runtime.tcas_display_dirty = True

        bindings = self._lvar_output_bindings.get(key)
        if not bindings:
            return

        for binding in bindings:
            runtime = self._runtimes.get(binding.board_id)
            if runtime is None:
                continue
            if binding.board_id not in self._serial_ports:
                if not self._acp_sidecar_reachable(binding.board_id, runtime):
                    continue
            if runtime.module_name == "ATC-TCAS":
                continue
            if runtime.module_name == "CPT-DOOR":
                self._sync_cpt_door_outputs(binding.board_id)
                continue
            if runtime.disco_active:
                continue
            if not _rmp_outputs_active(runtime, time.monotonic()):
                continue

            source_raw = _source_raw_from_lvar_value(
                binding.mapping.source or "", value
            )

            if binding.kind == "led":
                if _is_rmp_module(runtime.module_name) and not runtime.rmp_leds_synced:
                    if "I_PED_RMP" not in (binding.mapping.source or "").upper():
                        continue
                if runtime.module_name == "PED-WXR":
                    self._wxr_bl_dirty = True
                    continue
                if runtime.module_name == "ATC-TCAS":
                    self._apply_tcas_backlight(binding.board_id)
                    continue
                if _is_acp_module(runtime.module_name) and binding.bit < ACP_BACKLIGHT_SR_BITS:
                    continue
                if _is_acp_module(runtime.module_name):
                    if binding.bit >= ACP_BACKLIGHT_SR_BITS:
                        held = int(getattr(runtime, "acp_annu_held_bit", -1) or -1)
                        if held >= ACP_BACKLIGHT_SR_BITS:
                            continue
                        self._acp_sync_annu_leds(binding.board_id, runtime)
                    continue
                if _is_rmp_module(runtime.module_name) and "I_PED_RMP" in (
                    binding.mapping.source or ""
                ).upper():
                    from app.services.rmp_lvars import rmp_indicator_lit

                    new_val = 1 if rmp_indicator_lit(source_raw) else 0
                else:
                    result = _apply_output_modifiers(
                        binding.mapping, source_raw, pwm=False
                    )
                    new_val = 1 if result else 0
                if runtime.led_bit_state.get(binding.bit) == new_val:
                    continue
                runtime.led_bit_state[binding.bit] = new_val
                if _is_rmp_module(runtime.module_name):
                    self._send_rmp_sr(binding.board_id)
                    if (
                        not self._lvars
                        or not _ann_lt_test_active(self._lvars)
                    ) and (
                        "VHF" in (binding.mapping.name or "").upper()
                        or binding.bit == 2
                    ):
                        runtime.last_display_text.pop(0, None)
                        self._rmp_refresh_display_module(
                            binding.board_id, 0, force=True
                        )
                else:
                    self._send_sr_mask(self._build_sr_mask(runtime), binding.board_id)
            elif binding.kind == "pwm":
                if _is_rmp_module(runtime.module_name) and not runtime.rmp_leds_synced:
                    continue
                if runtime.module_name in ("PED-WXR", "PED-ECAM-SW") or _is_acp_module(
                    runtime.module_name
                ):
                    continue
                if (
                    runtime.module_name == "ATC-TCAS"
                    and not self._tcas_ac_powered(binding.board_id)
                ):
                    continue
                target_pin = _normalize_output_pin(
                    binding.mapping.pin or binding.mapping.device or binding.mapping.name
                )
                if runtime.module_name == "ATC-TCAS" and target_pin == "Backlight_Brt":
                    self._apply_tcas_backlight(binding.board_id)
                    continue
                if target_pin == "LED_ATC_FAIL":
                    if runtime.module_name == "ATC-TCAS" and self._lvars:
                        self._sync_tcas_atc_fail_led(binding.board_id)
                    continue
                pwm_value = _apply_output_modifiers(
                    binding.mapping, source_raw, pwm=True
                )
                if pwm_value is None:
                    continue
                pwm_value = int(pwm_value)
                if runtime.last_output_values.get(target_pin) == pwm_value:
                    continue
                runtime.last_output_values[target_pin] = pwm_value
                self._send_pwm(target_pin, pwm_value, binding.board_id)
            elif binding.kind == "display":
                if not runtime.splash_cleared:
                    continue
                if _is_rmp_module(runtime.module_name) and binding.display_module in (
                    0,
                    RMP_STDBY_DISPLAY_MODULE,
                ):
                    profile = self._rmp_profile_for_runtime(runtime)
                    if profile is not None and self._rmp_xfer_blocks_sim_display(
                        runtime, profile, time.monotonic()
                    ):
                        continue
                if runtime.module_name == "ATC-TCAS":
                    text = self._resolve_tcas_display_text(runtime, max_age=0.0)
                else:
                    text = _format_display_text(
                        binding.mapping,
                        self._lvars,
                        max_age=0.0,
                        runtime=runtime,
                        display_module=binding.display_module,
                        rmp_profile=self._rmp_profile_for_runtime(runtime)
                        if _is_rmp_module(runtime.module_name)
                        else None,
                    )
                if text is None:
                    continue
                safe = (
                    _rmp_hardware_display_text(text)
                    if _is_rmp_module(runtime.module_name)
                    else text
                )
                previous = runtime.last_display_text.get(binding.display_module)
                if previous == safe:
                    continue
                self._send_display(binding.display_module, text, binding.board_id)

        if "I_PED_RMP" in key:
            for rmp_id in self._rmp_board_ids():
                rt = self._runtimes.get(rmp_id)
                if not rt or not _rmp_outputs_active(rt, time.monotonic()):
                    continue
                if not _rmp_lvar_belongs_to_runtime(key, rt):
                    continue
                if rt.rmp_pending_channel_bit is not None:
                    for led_bit, mapping in rt.led_mappings:
                        if led_bit != rt.rmp_pending_channel_bit:
                            continue
                        output_value = _resolve_output_value(
                            mapping, self._lvars, self._simvars, fast=True
                        )
                        if _rmp_sr_led_value(mapping, output_value) == 1:
                            rt.rmp_pending_channel_bit = None
                            rt.rmp_channel_led_hold_until = 0.0
                        break
                self._rmp_refresh_annunciator_leds(rmp_id, force=True)
                self._rmp_poll_indicator_outputs(rmp_id)
                if "VHF3" in key or "VHF1" in key or "VHF2" in key or "HF" in key:
                    rt.last_display_text.pop(0, None)
                    self._rmp_refresh_display_module(rmp_id, 0, force=True)

    def _acp_seed_mux_baselines(
        self,
        board_id: str,
        runtime: BoardRuntime,
        mux_values: dict[int, int],
    ) -> None:
        """MUX-Baseline nach Connect verankern — kein Sim-Write."""
        if not _is_acp_module(runtime.module_name) or not mux_values:
            return
        prefix = _acp_runtime_prefix(runtime.module_name)
        now = time.monotonic()
        for ch, raw in mux_values.items():
            if not (1 <= ch <= 15):
                continue
            key = f"{board_id}:{prefix}-MUX:{ch}"
            cur = int(raw)
            if key not in self._last_pot_raw_sent:
                self._last_pot_raw_sent[key] = cur
            if key not in self._acp_mux_last_seen:
                self._acp_mux_last_seen[key] = cur
                self._acp_mux_channel_seen_at[key] = now
        if not runtime.acp_mux_baselines_seeded:
            runtime.acp_mux_baselines_seeded = True

    def _acp_track_mux_idle_baseline(
        self,
        board_id: str,
        runtime: BoardRuntime,
        mux_values: dict[int, int],
    ) -> None:
        """Idle: nur last_seen — last_sent nicht mitblenden (sonst Potis tot)."""
        if not _is_acp_module(runtime.module_name) or not mux_values:
            return
        prefix = _acp_runtime_prefix(runtime.module_name)
        for ch, raw in mux_values.items():
            if not (1 <= ch <= 15):
                continue
            key = f"{board_id}:{prefix}-MUX:{ch}"
            self._acp_mux_last_seen[key] = int(raw)

    def _acp_log_mux_probe(
        self,
        board_id: str,
        runtime: BoardRuntime,
        mux_values: dict[int, int],
        *,
        touch_set: frozenset[int],
    ) -> None:
        if not mux_values or touch_set:
            return
        now = time.monotonic()
        if now - self._acp_mux_probe_logged_at.get(board_id, 0.0) < ACP_MUX_PROBE_LOG_SEC:
            return
        prefix = _acp_runtime_prefix(runtime.module_name)
        best_ch = 0
        best_delta = 0
        for ch, raw in mux_values.items():
            if not (1 <= ch <= 15):
                continue
            key = f"{board_id}:{prefix}-MUX:{ch}"
            prev = self._last_pot_raw_sent.get(key)
            if prev is None:
                continue
            delta = abs(int(raw) - int(prev))
            if delta > best_delta:
                best_delta = delta
                best_ch = ch
        if best_delta < ACP_MUX_TOUCH_MIN_DELTA:
            return
        self._acp_mux_probe_logged_at[board_id] = now
        self.log_message.emit(
            f"[ACP-MUX] {runtime.module_name}: Kanal {best_ch} Δ{best_delta} "
            f"(raw={mux_values.get(best_ch)}) — Filter blockiert, Baseline wird neu gesetzt.",
            "info",
        )

    def _acp_mux_reseed_baselines(
        self,
        board_id: str,
        mux_values: dict[int, int],
        runtime: BoardRuntime,
        *,
        skip_channel: int | None = None,
    ) -> None:
        acp_prefix = _acp_runtime_prefix(runtime.module_name)
        for ch, raw in mux_values.items():
            if not (1 <= ch <= 15) or ch == skip_channel:
                continue
            key = f"{board_id}:{acp_prefix}-MUX:{ch}"
            self._last_pot_raw_sent[key] = int(raw)

    def _acp_mux_channels_with_real_delta(
        self,
        board_id: str,
        mux_values: dict[int, int],
        runtime: BoardRuntime,
    ) -> frozenset[int]:
        """Nur echte Poti-Bewegung — Mehrkanal-Rausch-Bursts ignorieren."""
        if not _is_acp_module(runtime.module_name) or not mux_values:
            return frozenset()
        now = time.monotonic()
        connect_guard = (
            runtime.acp_connect_at > 0.0
            and (now - runtime.acp_connect_at) < ACP_MUX_CONNECT_GUARD_SEC
        )
        acp_prefix = _acp_runtime_prefix(runtime.module_name)
        candidates: list[tuple[int, int]] = []
        for ch, raw in mux_values.items():
            if not (1 <= ch <= 15):
                continue
            key = f"{board_id}:{acp_prefix}-MUX:{ch}"
            cur = int(raw)
            self._acp_mux_last_seen[key] = cur
            prev_sent = self._last_pot_raw_sent.get(key)
            if prev_sent is None:
                self._last_pot_raw_sent[key] = cur
                continue
            delta = abs(cur - int(prev_sent))
            if delta >= ACP_MUX_TOUCH_MIN_DELTA:
                candidates.append((ch, delta))
        if connect_guard:
            self._acp_mux_reseed_baselines(board_id, mux_values, runtime)
            return frozenset()
        if not candidates:
            return frozenset()
        if len(candidates) == 1:
            ch, delta = candidates[0]
            raw = int(mux_values.get(ch, 0))
            if self._acp_mux_raw_actionable(raw, delta):
                return frozenset({ch})
            self._acp_mux_reseed_baselines(board_id, mux_values, runtime)
            return frozenset()
        candidates.sort(key=lambda item: item[1], reverse=True)
        best_ch, best_delta = candidates[0]
        second_delta = candidates[1][1]
        best_raw = int(mux_values.get(best_ch, 0))
        dominant = best_delta >= ACP_MUX_CONNECT_GUARD_DELTA or (
            best_delta >= ACP_MUX_BURST_MIN_DOMINANT
            and best_delta >= max(12, int(second_delta * ACP_MUX_BURST_DOMINANCE_RATIO))
        )
        if dominant and self._acp_mux_raw_actionable(best_raw, best_delta):
            self._acp_mux_reseed_baselines(
                board_id, mux_values, runtime, skip_channel=best_ch
            )
            return frozenset({best_ch})
        self._acp_mux_reseed_baselines(board_id, mux_values, runtime)
        if len(candidates) >= 3:
            if now - self._acp_mux_probe_logged_at.get(board_id, 0.0) >= ACP_MUX_PROBE_LOG_SEC:
                self._acp_mux_probe_logged_at[board_id] = now
                self.log_message.emit(
                    f"[ACP-MUX] {runtime.module_name}: {len(candidates)} Kanäle "
                    f"gleichzeitig (max Δ{best_delta}) — Rausch-Burst, Baseline neu.",
                    "info",
                )
        return frozenset()

    def _flush_acp_wasm_writes(self, *, min_flushes: int = 2) -> None:
        from app.services.wasm_interface_service import WasmInterfaceService

        svc = WasmInterfaceService.instance()
        if not svc.is_connected:
            return
        with svc._lock:
            client = svc._client
        flush = getattr(client, "flush_write", None) if client is not None else None
        if not callable(flush):
            return
        for _ in range(max(1, int(min_flushes))):
            flush()

    def _should_forward_pot(
        self,
        board_id: str,
        device_key: str,
        raw_value: int,
        scaled_value: float,
        action: str | None = None,
        *,
        touch_confirmed: bool = False,
    ) -> bool:
        now = time.monotonic()
        interval_key = f"{board_id}:{device_key}"
        min_interval = self._settings.pot_min_interval_ms / 1000.0
        deadband_raw = self._settings.pot_deadband_raw
        deadband_scaled = self._settings.pot_deadband_scaled
        runtime = self._runtimes.get(board_id)
        if runtime and runtime.module_name == "CPT-DOOR":
            # Adaptive Deadband: bei kleinem ADC-Span (Flachband schwach) sonst
            # nie ein Sim-Write (Deadband 70 bei Span 20 = tot).
            min_interval = max(min_interval, 0.12)
            span = 0
            for _dev in ("A0", "A1", "A2"):
                if _dev in device_key.upper():
                    _lo, _hi = self._cpt_door_analog_range.get(
                        f"{board_id}:{_dev}", (raw_value, raw_value)
                    )
                    span = max(0, int(_hi) - int(_lo))
                    break
            if board_id in self._cpt_door_unstable_warned and span >= 400:
                min_interval = max(min_interval, 0.35)
                deadband_raw = max(deadband_raw, 48)
                deadband_scaled = max(deadband_scaled, 0.04)
            elif span > 0 and span < 220:
                deadband_raw = max(3, min(14, span // 8))
                deadband_scaled = max(0.006, deadband_raw / 1023.0)
            else:
                deadband_raw = max(deadband_raw, 18)
                deadband_scaled = max(deadband_scaled, 0.015)
        elif runtime and _is_acp_module(runtime.module_name):
            mux_path = "MUX" in device_key.upper()
            if mux_path or touch_confirmed:
                min_interval = max(min_interval, ACP_MUX_MIN_INTERVAL_SEC)
                deadband_raw = max(deadband_raw, ACP_MUX_TOUCH_MIN_DELTA)
                deadband_scaled = max(deadband_scaled, 0.008)
            else:
                min_interval = max(min_interval, 0.10)
                deadband_raw = max(deadband_raw, 24)
                deadband_scaled = max(deadband_scaled, 0.022)
            if "MUX2" in device_key.upper():
                deadband_raw = max(deadband_raw, 8 if (mux_path or touch_confirmed) else 28)
                deadband_scaled = max(
                    deadband_scaled, 0.008 if (mux_path or touch_confirmed) else 0.028
                )
        elif runtime and runtime.module_name == "PED-ECAM-SW":
            # ECAM-Rotary / Poti: 80ms min-interval, kein ADC-Rauschen durchlassen
            min_interval = max(min_interval, 0.08)
            deadband_raw = max(deadband_raw, 6)
            deadband_scaled = max(deadband_scaled, 0.006)
        elif runtime and runtime.module_name == "PED-WXR":
            # TILT/GAIN rauschen stark (raw ±5…10) und fluten sonst WASM + Live-Log
            action_u = (action or "").upper()
            key_u = device_key.upper()
            min_interval = max(min_interval, 0.12)
            if "TILT" in key_u or "A_WR_TILT" in action_u:
                deadband_raw = max(deadband_raw, 32)
                deadband_scaled = max(deadband_scaled, 0.45)
            elif "GAIN" in key_u or "A_WR_GAIN" in action_u:
                deadband_raw = max(deadband_raw, 20)
                deadband_scaled = max(deadband_scaled, 0.25)
            else:
                deadband_raw = max(deadband_raw, 14)
                deadband_scaled = max(deadband_scaled, 0.08)
        elif runtime and runtime.module_name == "SPEED-BRAKE":
            # Strong anti-jitter defaults: avoid ghost movement when panel is idle.
            min_interval = max(min_interval, 0.08)
            deadband_raw = max(deadband_raw, 12)
            deadband_scaled = max(deadband_scaled, 0.02)
        elif runtime and _is_rmp_module(runtime.module_name):
            # RMP Encoder-Poti (falls analog): 60ms min-interval
            min_interval = max(min_interval, 0.06)
            deadband_raw = max(deadband_raw, 4)
            deadband_scaled = max(deadband_scaled, 0.004)
#region debug-point A:acp-pot-filter-config
        if runtime and _is_acp_module(runtime.module_name):
            elapsed_ms = (now - self._last_pot_send_at.get(interval_key, 0.0)) * 1000.0
            debug_event(
                "acp.pot.filter.config",
                board_id=str(board_id),
                device_key=str(device_key),
                raw_value=int(raw_value),
                scaled_value=float(scaled_value),
                elapsed_ms=float(elapsed_ms),
                min_interval_ms=int(min_interval * 1000),
                deadband_raw=int(deadband_raw),
                deadband_scaled=float(deadband_scaled),
            )
#endregion
        if now - self._last_pot_send_at.get(interval_key, 0.0) < min_interval:
#region debug-point B:acp-pot-filter-interval
            if runtime and _is_acp_module(runtime.module_name):
                debug_event(
                    "acp.pot.filter.blocked",
                    board_id=str(board_id),
                    device_key=str(device_key),
                    reason="min_interval",
                    raw_value=int(raw_value),
                    scaled_value=float(scaled_value),
                    elapsed_ms=int((now - self._last_pot_send_at.get(interval_key, 0.0)) * 1000),
                    min_interval_ms=int(min_interval * 1000),
                )
#endregion
            return False

        previous_raw = self._last_pot_raw_sent.get(interval_key)
        # ACP: erster Sample nur Baseline — Connect-MUX-Dump nicht 15× WASM fluten
        # (sonst PanelHubAcp.Command + USB winerror 22). Sim erst bei echter Poti-Bewegung.
        if (
            runtime
            and _is_acp_module(runtime.module_name)
            and previous_raw is None
        ):
            self._last_pot_send_at[interval_key] = now
            self._last_pot_raw_sent[interval_key] = raw_value
            self._last_mux_analog_value[interval_key] = scaled_value
            return False
        if previous_raw is not None:
            if abs(raw_value - previous_raw) < deadband_raw:
#region debug-point C:acp-pot-filter-raw-deadband
                if runtime and _is_acp_module(runtime.module_name):
                    delta = abs(raw_value - previous_raw)
                    if (
                        not touch_confirmed
                        and delta <= ACP_MUX_IDLE_TRACK_MAX
                    ):
                        blended = int(
                            round(int(previous_raw) * 0.72 + int(raw_value) * 0.28)
                        )
                        self._last_pot_raw_sent[interval_key] = blended
                    debug_event(
                        "acp.pot.filter.blocked",
                        board_id=str(board_id),
                        device_key=str(device_key),
                        reason="deadband_raw",
                        raw_value=int(raw_value),
                        previous_raw=int(previous_raw),
                        raw_delta=int(abs(raw_value - previous_raw)),
                        deadband_raw=int(deadband_raw),
                    )
#endregion
                return False

        previous_scaled = self._last_mux_analog_value.get(interval_key)
        if previous_scaled is not None:
            if abs(scaled_value - previous_scaled) < deadband_scaled:
#region debug-point D:acp-pot-filter-scaled-deadband
                if runtime and _is_acp_module(runtime.module_name):
                    debug_event(
                        "acp.pot.filter.blocked",
                        board_id=str(board_id),
                        device_key=str(device_key),
                        reason="deadband_scaled",
                        scaled_value=float(scaled_value),
                        previous_scaled=float(previous_scaled),
                        scaled_delta=float(abs(scaled_value - previous_scaled)),
                        deadband_scaled=float(deadband_scaled),
                    )
#endregion
                return False

        self._last_pot_send_at[interval_key] = now
        self._last_pot_raw_sent[interval_key] = raw_value
#region debug-point E:acp-pot-filter-forward
        if runtime and _is_acp_module(runtime.module_name):
            debug_event(
                "acp.pot.filter.forward",
                board_id=str(board_id),
                device_key=str(device_key),
                raw_value=int(raw_value),
                scaled_value=float(scaled_value),
                elapsed_ms=0.0,
            )
#endregion
        return True

    def _normalize_acp_volume_raw(
        self,
        board_id: str,
        device_key: str,
        raw_value: int,
        action: str | None = None,
    ) -> int:
        runtime = self._runtimes.get(board_id)
        action_upper = _normalized_action(action).upper() if action else ""
        is_acp_volume = (
            runtime is not None
            and _is_acp_module(runtime.module_name)
            and _is_acp_volume_action(action_upper)
        )
        if not is_acp_volume:
            return raw_value

        edge_key = f"{board_id}:{device_key}"
        latched = self._acp_volume_edge_latch.get(edge_key, "")
        original_raw = raw_value

        # Absolute ACP pots chatter near the electrical end-stops. Snap the
        # edge noise to 0/1023 so the sim stops exactly with the hardware.
        low_enter = 48
        low_exit = 72
        # Encoder-Rauschen auf MUX (1014/1022/…) nicht als Poti-Maximum werten.
        high_enter = 1018
        high_exit = 1010
        if raw_value <= low_enter or (latched == "low" and raw_value <= low_exit):
            self._acp_volume_edge_latch[edge_key] = "low"
            # #region debug-point C:acp-volume-normalize
            debug_event(
                "acp.volume.normalize",
                board_id=str(board_id),
                device_key=str(device_key),
                raw_value=int(original_raw),
                normalized=0,
                edge="low",
                latched_before=str(latched),
            )
            # #endregion
            return 0
        if raw_value >= high_enter or (latched == "high" and raw_value >= high_exit):
            self._acp_volume_edge_latch[edge_key] = "high"
            # #region debug-point C:acp-volume-normalize
            debug_event(
                "acp.volume.normalize",
                board_id=str(board_id),
                device_key=str(device_key),
                raw_value=int(original_raw),
                normalized=1023,
                edge="high",
                latched_before=str(latched),
            )
            # #endregion
            return 1023

        if latched:
            self._acp_volume_edge_latch.pop(edge_key, None)
        # #region debug-point C:acp-volume-normalize
        debug_event(
            "acp.volume.normalize",
            board_id=str(board_id),
            device_key=str(device_key),
            raw_value=int(original_raw),
            normalized=int(raw_value),
            edge="none",
            latched_before=str(latched),
        )
        # #endregion
        return raw_value

    def _fail(self, message: str) -> None:
        self.log_message.emit(message, "error")
        self._cleanup()
        self.state_changed.emit(BridgeState(running=False, message=message))


class FenixBridge(QObject):
    log_message = Signal(str, str)
    state_changed = Signal(object)
    pcb_active_changed = Signal(str, bool)
    board_seat_changed = Signal(str, str, str)
    module_serial_changed = Signal(str, str)

    def __init__(self, settings: SettingsManager | None = None) -> None:
        super().__init__()
        self._settings = settings or SettingsManager()
        self._worker: FenixBridgeWorker | None = None
        self._state = BridgeState()
        self._start_guard = False
        self._last_stop_at = 0.0
        self._local_skip_modules: set[str] = set()
        self._unmapped_log_at: dict[str, float] = {}
        # Proxy für GSX-Fensterfokus MUSS hier (Main-Thread, FenixBridge wird
        # dort erzeugt) initialisiert werden, nicht erst beim ersten Aufruf
        # aus dem FenixBridgeWorker-Hintergrund-Thread — siehe
        # _get_gsx_focus_proxy()/_MainThreadGsxFocusProxy.
        _get_gsx_focus_proxy()

    @property
    def state(self) -> BridgeState:
        return self._state

    @property
    def is_running(self) -> bool:
        return self._state.running

    @property
    def is_busy(self) -> bool:
        if self._start_guard:
            return True
        worker = self._worker
        if worker is not None and worker.isRunning():
            return True
        return (time.monotonic() - self._last_stop_at) < 2.0

    def set_local_skip_modules(self, modules: set[str] | frozenset[str]) -> None:
        """Panel Hub: ACP über Sidecar — Bridge öffnet diese Module nicht."""
        self._local_skip_modules = {str(m).strip() for m in modules if str(m).strip()}
        worker = self._worker
        if worker is not None:
            worker._local_skip_modules = set(self._local_skip_modules)

    def set_acp_sidecar_led_hook(self, hook) -> None:
        """Panel Hub: I_ASP*/ANN-LT → Sidecar statt Bridge-COM."""
        worker = self._worker
        if worker is not None:
            worker._acp_sidecar_led_hook = hook
        self._acp_sidecar_led_hook = hook

    def distributed_status_snapshot(self) -> dict[str, object]:
        worker = self._worker
        hub = getattr(worker, "_distributed_hub", None) if worker else None
        if hub is not None:
            return hub.status_snapshot()
        return {
            "running": False,
            "port": self._settings.distributed_master_port,
            "agent_count": 0,
            "claimed_modules": [],
            "agents": [],
        }

    def start(self, boards: list[PcbBoard], mappings: dict[str, ProjectConfig]) -> None:
        #region debug-point B:fenix-bridge-start
        from PySide6.QtCore import QThread, QTimer

        owner_thread = self.thread()
        current_thread = QThread.currentThread()
        if owner_thread is not None and current_thread is not owner_thread:
            # Qt-QObjecte (inkl. QThread-Childs) nur im Owner-Thread erzeugen.
            # Sonst kann es beim App-Start zu "different thread"-Abstürzen kommen.
            deferred_boards = list(boards)
            deferred_mappings = dict(mappings)
            debug_event(
                "fenix.bridge.start.deferred",
                reason="cross_thread_call",
                boards=int(len(deferred_boards)),
            )
            QTimer.singleShot(
                0,
                self,
                lambda b=deferred_boards, m=deferred_mappings: self.start(b, m),
            )
            return

        debug_event(
            "fenix.bridge.start.enter",
            boards=int(len(boards)),
            worker_running=bool(self._worker is not None and self._worker.isRunning()),
            start_guard=bool(self._start_guard),
        )
        if self._start_guard:
            return
        worker = self._worker
        if worker is not None and worker.isRunning():
            return

        self._start_guard = True
        started_worker = False
        try:
            if worker:
                debug_event("fenix.bridge.start.step", stage="reuse_worker")
                if worker.isRunning():
                    debug_event("fenix.bridge.start.step", stage="worker_stop")
                    if not wait_for_qthread_worker(worker, timeout=5.0):
                        safe_release_qthread(worker)
                        self._start_guard = False
                        debug_event(
                            "fenix.bridge.start.deferred",
                            reason="old_worker_still_running",
                        )
                        return
                worker.release_serial_ports()
                old_worker = worker
                self._worker = None
                safe_release_qthread(old_worker)
                self._state = BridgeState(running=False, message="Gestoppt")

            connected = [
                board
                for board in boards
                if (board.usb_connected or bool((board.serial_port or "").strip()))
                and (
                    _bridge_serial_board(board)
                    or board.module_name in _VIRTUAL_BRIDGE_MODULES
                )
            ]
            debug_event("fenix.bridge.start.step", stage="after_connected_filter", connected=int(len(connected)))

            #region debug-point acp-runtime-config
            acp_connected = [board for board in connected if _is_acp_module(board.module_name)]
            if acp_connected:
                debug_event(
                    "acp.runtime.config",
                    source_file=str(__file__),
                    acp_req_interval=float(ACP_REQ_INTERVAL_SEC),
                    acp_button_debounce=float(ACP_BUTTON_DEBOUNCE_SEC),
                    acp_input_grace=float(ACP_INPUT_GRACE_SEC),
                    connected_ports=[str(board.serial_port or "") for board in acp_connected],
                )
            #endregion
            sim_only_mode = not connected
            if sim_only_mode:
                self.log_message.emit(
                    "Keine USB-Panels erkannt — Bridge läuft im SIM-Only-Modus.",
                    "warn",
                )

            active_mappings = {
                board.module_name: mappings[board.module_name]
                for board in connected
                if board.module_name in mappings
            }
            if connected and not active_mappings:
                self.log_message.emit(
                    "Kein Mapping für verbundene PCBs gefunden.",
                    "error",
                )
                return

            if connected:
                debug_event("fenix.bridge.start.step", stage="before_check_ecam_fw", connected=int(len(connected)))
                self._check_ecam_fw_version(connected)
                debug_event("fenix.bridge.start.step", stage="after_check_ecam_fw", connected=int(len(connected)))

            debug_event(
                "fenix.bridge.start.step",
                stage="before_worker_create",
                mappings=int(len(mappings)),
                active=int(len(active_mappings)),
            )
            self._worker = FenixBridgeWorker(
                boards,
                dict(mappings),
                settings=self._settings,
                parent=self,
            )
            self._worker._local_skip_modules = set(self._local_skip_modules)
            hook = getattr(self, "_acp_sidecar_led_hook", None)
            if hook is not None:
                self._worker._acp_sidecar_led_hook = hook
            from PySide6.QtCore import Qt
            self._worker.log_message.connect(self.log_message, Qt.ConnectionType.QueuedConnection)
            self._worker.log_message.connect(_mirror_bridge_log, Qt.ConnectionType.QueuedConnection)
            self._worker.state_changed.connect(self._on_state_changed, Qt.ConnectionType.QueuedConnection)
            self._worker.pcb_active_changed.connect(self.pcb_active_changed, Qt.ConnectionType.QueuedConnection)
            self._worker.board_seat_changed.connect(self.board_seat_changed, Qt.ConnectionType.QueuedConnection)
            self._worker.module_serial_changed.connect(self.module_serial_changed, Qt.ConnectionType.QueuedConnection)
            self._worker.finished.connect(self._on_finished, Qt.ConnectionType.QueuedConnection)
            debug_event("fenix.bridge.start.step", stage="before_worker_start")
            self._worker.start()
            debug_event("fenix.bridge.start.step", stage="after_worker_start")
            started_worker = True
        finally:
            if not started_worker:
                self._start_guard = False
            debug_event(
                "fenix.bridge.start.exit",
                started_worker=bool(started_worker),
                worker_running=bool(self._worker is not None and self._worker.isRunning()),
                start_guard=bool(self._start_guard),
            )
        #endregion

    def power_off_panels_before_stop(
        self, boards: list[PcbBoard] | None = None
    ) -> None:
        """Panel aus — nur über bereits offene Worker-COM (kein Re-Open)."""
        del boards  # kein Direct-Reopen — das war das USB-„Doing“ beim Schließen
        from PySide6.QtCore import QThread

        worker = self._worker
        if worker is not None and worker.isRunning():
            try:
                if worker.thread() == QThread.currentThread():
                    worker.shutdown_hardware_now()
            except Exception:
                pass

    def shutdown(
        self,
        boards: list[PcbBoard] | None = None,
        *,
        skip_serial_shutdown: bool = True,
        blocking: bool = False,
    ) -> None:
        """Stop the bridge worker and release COM ports safely.

        Default: kein ``_shutdown_boards_direct``-Reopen. Re-Open nach Close
        resettet Pro Micros (USB-Klick) und lässt die Panels tot zurück.
        """
        board_list = list(boards or [])
        worker = self._worker
        timeout = 8.0 if blocking else 1.5
        worker_stopped = True

        if worker and worker.isRunning():
            try:
                worker._shutting_down = True
                worker._running = False
            except Exception:
                pass
            worker_stopped = wait_for_qthread_worker(worker, timeout=timeout)
            if not worker_stopped:
                self.log_message.emit(
                    "Fenix-Bridge: Worker-Stop Timeout — COM-Freigabe verzögert.",
                    "warn",
                )
                try:
                    worker.requestInterruption()
                except Exception:
                    pass
                try:
                    worker.terminate()
                    worker.wait(1500)
                except Exception:
                    pass
                worker_stopped = not worker.isRunning()
                if worker_stopped:
                    self.log_message.emit(
                        "Fenix-Bridge: Worker per Not-Stopp beendet.",
                        "warn",
                    )

        if worker and worker_stopped and not worker.isRunning():
            try:
                worker.release_serial_ports()
            except Exception:
                pass
        elif worker and not worker_stopped:
            try:
                from app.services.serial_devices import (
                    clear_live_port_registry,
                    release_port_ownership,
                )

                clear_live_port_registry()
                serial_ports = getattr(worker, "_serial_ports", None) or {}
                for port_handle in serial_ports.values():
                    port_name = getattr(port_handle, "port", "") or ""
                    if port_name:
                        release_port_ownership(
                            port_name,
                            "fenix_bridge",
                            quarantine_ms=0,
                        )
            except Exception:
                pass

        if self._worker is worker:
            self._worker = None
            safe_release_qthread(worker)

        self._state = BridgeState(
            running=False,
            message="Gestoppt",
            msfs_connected=_wasm_interface_connected(),
        )
        self.state_changed.emit(self._state)
        self.pcb_active_changed.emit("all_stopped", False)

        # Nur Notfall: wenn der Worker Ports nicht freigeben konnte.
        # Normalfall: skip — Re-Open = USB-Disconnect-Sturm.
        if not skip_serial_shutdown and board_list:
            _shutdown_boards_direct(board_list)

        try:
            from app.services.mobiflight_rmp_guard import restore_ohp_rmp_for_mobiflight

            restore = restore_ohp_rmp_for_mobiflight(
                mcc_path=str(
                    getattr(self._settings, "mobiflight_ped_fenix_mcc", "") or ""
                ).strip()
                or None
            )
            if restore.message:
                self.log_message.emit(f"RMP-Guard: {restore.message}", "info")
        except Exception:
            pass

    def stop(self) -> None:
        self.shutdown()

    def attach_boards(
        self,
        boards: list[PcbBoard],
        mappings: dict[str, ProjectConfig],
    ) -> None:
        worker = self._worker
        if worker is None or not worker.isRunning():
            return
        connected = [
            board
            for board in boards
            if ((board.usb_connected and board.serial_port) or not _bridge_serial_board(board))
            and board.module_name not in self._local_skip_modules
        ]
        if not connected:
            return
        boards_with_mapping = [
            board for board in connected if board.module_name in mappings
        ]
        if not boards_with_mapping:
            return
        worker.queue_attach(boards_with_mapping, mappings)

    def pending_attach_board_ids(self) -> frozenset[str]:
        worker = self._worker
        if worker is None or not worker.isRunning():
            return frozenset()
        return worker.pending_attach_board_ids()

    def reconnect_board(
        self,
        board: PcbBoard,
        mappings: dict[str, ProjectConfig],
    ) -> None:
        worker = self._worker
        if worker is None or not worker.isRunning():
            #region debug-point E:acp-reconnect-skip-worker
            if _is_acp_module(board.module_name):
                debug_event(
                    "acp.reconnect.skip",
                    board_id=str(board.id),
                    reason="worker_not_running",
                )
            #endregion
            return
        if not board.usb_connected or not board.serial_port:
            #region debug-point E:acp-reconnect-skip-board
            if _is_acp_module(board.module_name):
                debug_event(
                    "acp.reconnect.skip",
                    board_id=str(board.id),
                    reason="board_not_connected",
                    usb_connected=bool(board.usb_connected),
                    port=str(board.serial_port),
                )
            #endregion
            return
        mapping = mappings.get(board.module_name)
        #region debug-point E:acp-reconnect-request
        if _is_acp_module(board.module_name):
            debug_event(
                "acp.reconnect.request",
                board_id=str(board.id),
                port=str(board.serial_port),
                mapping_present=bool(mapping is not None),
            )
        #endregion
        worker.queue_reconnect(board, mapping)

    def _check_ecam_fw_version(self, boards: list[PcbBoard]) -> None:
        """Nur Firmware-Version melden — kein Auto-Flash (verhindert Upload-Schleifen)."""
        for board in boards:
            if board.module_name != "PED-ECAM-SW" or not board.serial_port:
                continue
            port = board.serial_port
            port_mode = pro_micro_port_mode(port, fast=True)
            if port_mode == "busy":
                access = describe_com_port_access(port)
                warn_key = f"port-busy:ecam-fw:{port}"
                now = time.monotonic()
                if now - self._unmapped_log_at.get(warn_key, 0.0) >= 5.0:
                    self._unmapped_log_at[warn_key] = now
                    detail = access.message or (
                        f"{port}: COM-Port belegt — andere App schließen."
                    )
                    self.log_message.emit(f"PED-ECAM-SW: {detail}", "warn")
                continue
            # Kein Schreibtest mehr auf bestaetigten Bootloader-Ports (VID/PID
            # ist zuverlaessig, siehe pro_micro_port_mode) — verhindert, dass
            # dieser einmalige Start-Check das Board erneut im Bootloader
            # festhaelt oder einen haengenden nativen I/O-Call ausloest.
            if port_mode == "bootloader":
                access = describe_com_port_access(port)
                if access.status in ("busy_external", "busy_internal"):
                    warn_key = f"port-busy:ecam-fw:{port}"
                    now = time.monotonic()
                    if now - self._unmapped_log_at.get(warn_key, 0.0) >= 5.0:
                        self._unmapped_log_at[warn_key] = now
                        detail = access.message or (
                            f"{port}: COM-Port belegt — andere App schließen."
                        )
                        self.log_message.emit(f"PED-ECAM-SW: {detail}", "warn")
                    continue
                self.log_message.emit(
                    f"PED-ECAM-SW: {port} = Bootloader ohne Firmware-Antwort — "
                    "USB 5 s abziehen & einstecken.",
                    "warn",
                )
                continue
            time.sleep(0.2)
            current_fw = _probe_board_fw_version(port)
            if current_fw.startswith("Feltypaede") or current_fw.startswith("MAQ"):
                self.log_message.emit(
                    f"PED-ECAM-SW: Feltypaede-Firmware ({current_fw}) auf {port} — "
                    "Text-Protokoll wird automatisch genutzt.",
                    "ok",
                )
            elif current_fw == ECAM_EXPECTED_FW:
                self.log_message.emit(
                    f"PED-ECAM-SW: Firmware {current_fw} auf {port}.",
                    "ok",
                )
            elif current_fw:
                self.log_message.emit(
                    f"PED-ECAM-SW: Firmware {current_fw} auf {port} — "
                    f"Update auf v{ECAM_EXPECTED_FW} nur manuell "
                    f"(Tab „Flash Pro Micro“) oder Feltypaede ECAM.ino behalten.",
                    "warn",
                )

    def _auto_flash_ecam_boards(self, boards: list[PcbBoard]) -> None:
        """Veraltet — Auto-Flash deaktiviert, nur noch manuell über Flash-Tab."""
        self._check_ecam_fw_version(boards)

    def sync_pcb_active_flags(self) -> None:
        #region debug-point B:fenix-bridge-sync-active
        worker = self._worker
        debug_event(
            "fenix.bridge.sync_active.enter",
            worker_running=bool(worker is not None and worker.isRunning()),
        )
        try:
            if worker is not None and worker.isRunning():
                worker.sync_pcb_active_flags()
        finally:
            debug_event(
                "fenix.bridge.sync_active.exit",
                worker_running=bool(worker is not None and worker.isRunning()),
            )
        #endregion

    def resync_rmp_displays(self) -> None:
        worker = self._worker
        if worker is not None and worker.isRunning():
            worker.resync_rmp_displays()

    @Slot(object)
    def _on_state_changed(self, state: BridgeState) -> None:
        # @Slot(...) siehe Kommentar bei _mirror_bridge_log — verhindert den
        # PySide6/shiboken Proxy-Erstellungs-Race bei dieser QueuedConnection
        # vom Bridge-Worker-Thread.
        #region debug-point B:fenix-bridge-state-changed
        debug_event(
            "fenix.bridge.state_changed",
            running=bool(state.running),
            msfs_connected=bool(state.msfs_connected),
            message=str(state.message),
        )
        #endregion
        self._state = state
        self.state_changed.emit(state)
        if state.running and state.msfs_connected:
            self.sync_pcb_active_flags()

    @Slot()
    def _on_finished(self) -> None:
        self._last_stop_at = time.monotonic()
        self._start_guard = False
        self._state = BridgeState(
            running=False,
            message="Gestoppt",
            msfs_connected=_wasm_interface_connected(),
        )
        self.state_changed.emit(self._state)
        # Only clear _worker if it is the one that just finished (not a new
        # worker that was already started).  We check isRunning() because
        # sender() may be None for QueuedConnection.
        worker = self._worker
        if worker is not None and not worker.isRunning():
            self._worker = None
            safe_release_qthread(worker)


def _shutdown_boards_direct(boards: list[PcbBoard]) -> None:
    if serial is None:
        return
    for board in boards:
        port_name = (board.serial_port or board.last_serial_port or "").strip()
        if not port_name:
            continue
        if _is_acp_module(board.module_name):
            commands = (
                "LED1:00000000;\nLED2:00000000;\nLED3:00000000;\nLED4:00000000;\n",
                "BL:0;\n",
                "AN:0;\n",
            )
        elif board.module_name == "ATC-TCAS":
            commands = (
                '{"panel_power":0}\n',
                '{"msfs":0}\n',
                build_maq_atc_command(
                    led1=0,
                    atc_fail=False,
                    bl=0,
                    dsp1="    ",
                    dsp2=0,
                    dsp3="    ",
                    online=False,
                ),
                '{"sr":0}\n',
                '{"splash":0}\n',
                '{"disp":0,"text":"    "}\n',
                '{"device":"Backlight_Brt","state":0}\n',
                '{"device":"LED_ATC_FAIL","state":0}\n',
            )
        elif board.module_name == "PED-WXR":
            commands = (
                '{"sr":0}\n',
                '{"device":"Backlight_Brt","state":0}\n',
            )
        elif board.module_name == "PED-ECAM-SW":
            commands = (
                '{"sr":0}\n',
                '{"device":"Backlight_BRT","state":0}\n',
                '{"device":"Annu_BRT","state":0}\n',
            )
        elif board.module_name == "CPT-DOOR":
            commands = (build_cpt_door_command(led1=0, led2=0, bl=0),)
        elif _is_rmp_module(board.module_name):
            from app.services.maq_rmp_protocol import build_rmp_power_off_commands

            commands = build_rmp_power_off_commands()
        else:
            commands = (
                '{"sr":0}\n',
                '{"disp":0,"text":"      "}\n',
                '{"disp":1,"text":"      "}\n',
                '{"device":"Backlight_BRT","state":0}\n',
                '{"device":"ILS_SEL","state":0}\n',
                '{"device":"MLS_SEL","state":0}\n',
            )
        port = None
        try:
            port = _open_serial_port(port_name)
            for payload in commands:
                port.write(payload.encode("utf-8"))
            time.sleep(0.15)
        except (serial.SerialException, OSError):
            pass
        finally:
            safe_close_serial(port)


def _open_serial_port(port_name: str, *, dtr_rts_enabled: bool = False):
    port = serial.Serial()
    port.port = port_name
    port.baudrate = 115200
    port.timeout = 0
    # 250ms war zu knapp bei parallelen Pedestal-Writes → RMP-FO Write timeout.
    port.write_timeout = 0.5
    port.dsrdtr = False
    port.rtscts = False
    port.dtr = bool(dtr_rts_enabled)
    # Hard-Timeout: open() kann im nativen Win32-Call für immer haengen bleiben,
    # wenn der Port auf Treiberebene in einem kaputten Zustand ist (siehe COM4/
    # Hyd-Fuel-Faelle). Diese Funktion wird u.a. synchron auf dem UI-Thread aus
    # _shutdown_boards_direct() beim Schliessen von main.py aufgerufen — ohne
    # Hard-Timeout wuerde EIN haengender Port die Abschaltung ALLER anderen
    # Panels in derselben Schleife verhindern (beobachtet als "Panels schalten
    # sich beim Schliessen nicht mehr ab"). Bei Timeout wird _HardOpenTimeout
    # geworfen, die von OSError erbt — bestehende "except (..., OSError)"-
    # Aufrufer behandeln das automatisch wie jeden anderen Open-Fehler.
    try:
        # allow_owner: Ownership wurde VOR dem Open gesetzt — ohne Ausnahme
        # blockiert native_open_precheck den Port als „fenix_bridge“ und kein
        # serielles Panel kommt jemals online (MCDU/HID bleibt davon unberührt).
        open_configured_serial_with_hard_timeout(
            port,
            hard_timeout_s=0.6,
            allow_owner="fenix_bridge",
        )
    except HardOpenTimeout:
        quarantine_stuck_port(port_name, seconds=15.0)
        raise
    except PermissionError:
        # ComPortBusyError / busy_external — Gatekeeper hat bereits quarantäniert.
        raise
    # DTR/RTS niedrig halten. Kein EscapeCommFunction mehr — zusätzliches
    # CLRDTR nach Open hat bei manchen CDC-Stacks einen zweiten Reset-Puls
    # erzeugt (USB-Ding + ERROR 22).
    if not dtr_rts_enabled:
        try:
            port.dsrdtr = False
            port.rtscts = False
            port.dtr = False
            port.rts = False
        except (OSError, AttributeError, TypeError):
            pass
        # Pro Micro nach Open-DTR-Pulse ausbooten lassen.
        time.sleep(0.7)
    else:
        port.rts = True
    install_write_hard_timeout_guard(port, hard_timeout_s=0.55)
    return port


def _build_input_index(inputs: list[InputMapping]) -> dict[str, InputMapping]:
    active_mappings = [mapping for mapping in inputs if mapping.active]
    by_name = {mapping.name: mapping for mapping in active_mappings}
    by_any: dict[str, InputMapping] = {}
    for mapping in active_mappings:
        if mapping.name and mapping.name not in by_any:
            by_any[mapping.name] = mapping
        if mapping.hardware_name and mapping.hardware_name not in by_any:
            by_any[mapping.hardware_name] = mapping
        if mapping.device and mapping.device not in by_any:
            by_any[mapping.device] = mapping

    index: dict[str, InputMapping] = {}
    index.update(by_name)

    for hardware_name, mapping_name in HARDWARE_NAME_ALIASES.items():
        mapping = by_any.get(mapping_name)
        if mapping is not None:
            index[hardware_name] = mapping

    for mapping in active_mappings:
        if not mapping.active or not mapping.hardware_name:
            continue
        # InputShifter:0–5 sind Chrono-Alias-Keys — dürfen PED-ECAM-SW/Hyd Fuel
        # nicht blockieren (sonst HYD/ENG/BLD tot trotz korrektem JSON-Mapping).
        if mapping.hardware_name in HARDWARE_NAME_ALIASES:
            existing = index.get(mapping.hardware_name)
            if existing is not None and existing is not mapping:
                continue
        if mapping.hardware_name not in index:
            index[mapping.hardware_name] = mapping
        if mapping.device and mapping.device not in index:
            index[mapping.device] = mapping

    return index


def _is_panel_serial_handshake_line(line: str) -> bool:
    """Protokoll-/Ready-Zeilen — duerfen nie durch Pedestal-Crosstalk blockiert werden."""
    stripped = line.strip()
    if not stripped:
        return False
    lower = stripped.lower()
    if '"status"' in lower and '"ready"' in lower:
        return True
    if '"wxr_sel"' in lower:
        return True
    if is_cpt_door_ident_line(stripped):
        return True
    if is_rmp_ident_line(stripped):
        return True
    if is_maq_atc_ident_line(stripped):
        return True
    if is_feltypaede_ident_line(stripped):
        return True
    return False


def _parse_ready_panel(line: str) -> str:
    if '"panel"' not in line:
        return ""
    try:
        import json

        payload = json.loads(line)
        return str(payload.get("panel", "")).strip()
    except (json.JSONDecodeError, TypeError, ValueError):
        return ""


def _resolve_board_seat(
    runtime: BoardRuntime,
    firmware_seat: str = "",
    firmware_label: str = "",
) -> tuple[str, str]:
    """Mapping-Seat hat Vorrang — RMP/ACP-Firmware meldet oft immer CPT/links."""
    mapping = getattr(runtime, "mapping", None)
    seat = (getattr(mapping, "pilot_seat", None) or "").strip().upper()
    label = (getattr(mapping, "seat_label", None) or "").strip()
    if not seat:
        seat = (firmware_seat or "").strip().upper()
    if not label:
        label = (firmware_label or "").strip()
    return seat, label


def _parse_ready_pilot_seat(line: str) -> str:
    if '"pilot_seat"' not in line:
        return ""
    try:
        import json

        payload = json.loads(line)
        return str(payload.get("pilot_seat", "")).strip().upper()
    except (json.JSONDecodeError, TypeError, ValueError):
        return ""


def _parse_ready_seat_label(line: str) -> str:
    if '"seat_label"' not in line:
        return ""
    try:
        import json

        payload = json.loads(line)
        return str(payload.get("seat_label", "")).strip()
    except (json.JSONDecodeError, TypeError, ValueError):
        return ""


def _parse_ready_fw_version(line: str) -> str:
    if '"fw"' not in line:
        return ""
    try:
        import json

        payload = json.loads(line)
        return str(payload.get("fw", "")).strip()
    except (json.JSONDecodeError, TypeError, ValueError):
        return ""


def _parse_ready_isr(line: str) -> int | None:
    if '"isr"' not in line.lower():
        return None
    try:
        import json

        payload = json.loads(line)
        value = payload.get("isr")
        if value is None:
            # Manche Firmware-Varianten senden Großschreibung.
            value = payload.get("ISR")
        if value is None:
            return None
        return int(value)
    except (json.JSONDecodeError, TypeError, ValueError):
        return None


def _probe_board_fw_version(port: str) -> str:
    from app.services.maq_ident import parse_maq_ident_line

    if serial is None or not port:
        return ""
    handle = None
    try:
        handle = serial.Serial(
            port,
            115200,
            timeout=0.15,
            dsrdtr=False,
            rtscts=False,
        )
        handle.dtr = False
        handle.reset_input_buffer()
        handle.write(b"VER;\n")
        handle.write(b"REQ;\n")
        handle.write(b'{"probe":1}\n')
        handle.flush()
        time.sleep(0.12)
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            raw = handle.readline()
            if not raw:
                continue
            line = raw.decode("utf-8", errors="ignore").strip()
            ident = parse_maq_ident_line(line)
            if ident:
                if ident.is_maq:
                    return (
                        f"MAQ {ident.firmware_version}"
                        if ident.firmware_version
                        else "MAQ"
                    )
                if ident.firmware_family == "feltypaede":
                    return (
                        f"Feltypaede {ident.firmware_version}"
                        if ident.firmware_version
                        else "Feltypaede"
                    )
                if ident.firmware_version:
                    return f"{ident.panel} v{ident.firmware_version}"
                return ident.panel
            if is_feltypaede_ident_line(line):
                label = parse_feltypaede_firmware_label(line)
                upper = line.upper()
                if "MAQ" in upper and "FELTYPAEDE" not in upper:
                    return f"MAQ {label}" if label else "MAQ"
                return f"Feltypaede {label}" if label else "Feltypaede"
            upper = line.upper()
            if upper.startswith("PUSH;") and "IN1:" in upper and "IN2:" in upper:
                return "Feltypaede 3.0 push"
            fw = _parse_ready_fw_version(line)
            if fw:
                return fw
    except (OSError, serial.SerialException):
        return ""
    finally:
        safe_close_serial(handle)
    return ""


def _parse_hardware_line(line: str) -> tuple[str, bool, int | None, int | None]:
    # Feltypaede-Sammelzeilen (mehrere MUX/IN-Tokens in einer Zeile) sollen
    # zentral ueber parse_pot_values/parse_input_mask laufen.
    if ";" in line and ("MUX" in line or "IN1:" in line or "IN2:" in line):
        return "", False, None, None

    if line.startswith("{"):
        try:
            import json

            payload = json.loads(line)
            if "wxr_sel" in payload:
                return "", False, None, None
            if "device" in payload:
                device = str(payload.get("device", ""))
                # Das ACP sendet {"device":"ACP1-IN:1","state":1}
                # Mux-Potis kommen vermutlich mit {"device":"ACP1-MUX:1", "value": 500}
                if "value" in payload:
                    val = int(payload.get("value", 0))
                    # MUX Potis senden manchmal invertierte Werte (0-1023), Mobiflight erwartet aber oft die genaue Skalierung.
                    # Die App übergibt den Wert 1:1, die Skalierung passiert im Mapping ("@ 1000 / 0 max 1 min")
                    return device, True, None, val
                if "dir" in payload:
                    return device, True, int(payload.get("dir", 0)), None
                return device, bool(payload.get("state", 0)), None, None
            
            # Fallback für Firmware, die {"enc1": 1} oder ähnliches sendet
            for key, val in payload.items():
                if key.lower().startswith("enc"):
                    return key, True, int(val), None
                if key.lower().startswith("pot"):
                    return key, True, None, int(val)
            # WICHTIG: gültiges JSON ohne "device"/"enc*"/"pot*"-Feld (z.B. das
            # Status-Paket {"status":"ready","panel":...,"fw":...,"inputs":N},
            # das den früheren '"status" in line and "ready" in line'-Check aus
            # irgendeinem Grund nicht getroffen hat — z.B. weil zwei serielle
            # Zeilen ohne Trenner zusammengeklebt wurden) NIE an den naiven
            # ":"-Split unten durchfallen lassen — das erzeugt sonst Muell-
            # Gerätenamen wie "{\"status\"" oder Fragmente von "fw"/"inputs"
            # und damit sinnlose "Kein Mapping für ..."-Warnungen (beobachtet
            # bei ATC-TCAS). Ein erkanntes, aber nicht behandeltes JSON-Objekt
            # ist ein No-Op, kein Fallback auf Text-Protokoll-Parsing.
            return "", False, None, None
        except (json.JSONDecodeError, TypeError, ValueError):
            return "", False, None, None

    stripped = line.strip()
    if stripped.startswith(",") or (
        stripped.startswith('"') and "device" not in stripped.lower()
    ):
        return "", False, None, None

    if ":" in line:
        device, raw = line.split(":", 1)
        device = device.strip()
        raw = raw.strip().rstrip(";")
        if device.startswith("ENC"):
            try:
                return device, True, int(raw), None
            except ValueError:
                pass
        if device.startswith("MUX"):
            try:
                # Prefix wird in _handle_hardware_line via _acp_runtime_prefix
                # auf ACP1/ACP2 normalisiert — hier nur Kanalnummer.
                channel = device[3:].lstrip(":")
                mapped_device = f"MUX:{channel}"
                return mapped_device, True, None, int(raw)
            except ValueError:
                pass
        return device, raw in {"1", "true", "on", "ON"}, None, None
    return "", False, None, None


def _mux_analog_unchanged(action: str, previous: float, scaled: float) -> bool:
    command = _normalized_action(action)
    if "DISPLAY_BRIGHTNESS_ECAM" in command.upper():
        return abs(previous - scaled) < 0.03
    if "near" in command.lower():
        return int(round(previous)) == int(round(scaled))
    if "A_WR_TILT" in command.upper():
        return abs(previous - scaled) < 0.55
    if "A_WR_GAIN" in command.upper():
        return abs(previous - scaled) < 0.35
    if "VOLUME" in command.upper():
        return abs(previous - scaled) < 0.02
    return abs(previous - scaled) < 0.001


def _analog_log_suppressed(
    module_name: str,
    action: str,
    previous: float | None,
    scaled: float,
) -> bool:
    command = _normalized_action(action)
    if module_name == "CPT-DOOR" and "A_MIP_LIGHTING" in command.upper():
        if previous is None:
            return False
        return abs(previous - scaled) < 0.02
    if module_name == "PED-WXR":
        if previous is None:
            return False
        if "A_WR_TILT" in command.upper():
            return abs(previous - scaled) < 0.8
        if "A_WR_GAIN" in command.upper():
            return abs(previous - scaled) < 0.4
        return abs(previous - scaled) < 0.15
    if module_name != "PED-ECAM-SW":
        return False
    if "DISPLAY_BRIGHTNESS_ECAM" not in command.upper():
        return False
    if previous is None:
        return False
    return abs(previous - scaled) < 0.03



def _wxr_sys_value(sys1_on: bool, sys2_on: bool) -> int:
    """SYS-1 Hardware → Fenix SYS-1 (0); SYS-2 Hardware → Fenix SYS-2 (2); beide/keiner → AUTO (1)."""
    if sys1_on and not sys2_on:
        return 0
    if sys2_on and not sys1_on:
        return 2
    return 1


def _fenix_ped_rmp_lvar(target: str) -> bool:
    upper = (target or "").upper()
    return "PED_RMP" in upper or upper.startswith("L:E_PED_")


def _send_fenix_rmp_calc(sim_backend, command: str) -> bool:
    if not command:
        return False
    return bool(_send_calc_action(sim_backend, _normalized_action(command)))


def _send_fenix_rmp_literal(sim_backend, target: str, value: float) -> bool:
    if not target:
        return False
    short = target[2:] if target.startswith("L:") else target
    return _send_calc_action(sim_backend, f"{float(value):g} (>L:{short})")


def _send_calc_action(sim_backend, command: str) -> bool:
    stripped = (command or "").strip()
    if not stripped:
        return False
    if sim_backend is not None:
        send_calc = getattr(sim_backend, "send_lvar_calc_code", None) or getattr(
            sim_backend, "send_calc_code", None
        )
        if send_calc is not None:
            try:
                if send_calc(stripped):
                    return True
            except Exception:
                # Native/WASM bridge can fail during startup/shutdown transitions.
                pass
    # RMP-Lane zuerst — bei diesem Rig kommen nur PanelHubRmp-Writes in Fenix an.
    try:
        from app.services.fenix_mf_write import fenix_mf_calc

        if fenix_mf_calc(stripped, settle_s=0.0):
            return True
    except Exception:
        pass
    from app.services.wasm_interface_service import WasmInterfaceService

    svc = WasmInterfaceService.instance()
    if svc.is_connected:
        try:
            return bool(
                svc.send_mf_command(
                    f"MF.SimVars.Set.1 {stripped}",
                    settle_s=0.0,
                    lane="rmp",
                )
            )
        except TypeError:
            try:
                return bool(
                    svc.send_mf_command(
                        f"MF.SimVars.Set.1 {stripped}", settle_s=0.0
                    )
                )
            except Exception:
                return False
        except Exception:
            return False
    return False


def _send_lvar_calc(sim_backend, command: str) -> bool:
    return _send_calc_action(sim_backend, command)


def _prefer_calc_write(target: str, *, sim_backend=None) -> bool:
    if not target:
        return False
    upper = target.upper()
    if upper.startswith("L:E_PED_RMP") or _fenix_ped_rmp_lvar(target):
        return True
    # Fenix Overhead: set_lvar meldet oft OK ohne Cockpit-Effekt — Calc über PanelHubRmp.
    if any(
        token in upper
        for token in (
            "S_OH_SIGNS",
            "S_OH_INT_LT",
            "S_OH_IN_LT",
            "A_OH_LIGHTING_OVD",
            "A_OH_PNEUMATIC_LDG_ELEV",
            "S_OH_PNEUMATIC_PRESS",
            "S_STANDBY_COMPASS",
            "S_OH_PROBE_HEAT",
            "S_OH_ELEC_APU",
        )
    ):
        return True
    if sim_backend is None:
        return False
    backend_name = str(getattr(sim_backend, "name", "") or "").lower()
    if "mobiflight" not in backend_name and "wasm" not in backend_name:
        return False
    if (
        upper.startswith("L:A_ASP_") or upper.startswith("L:A_ASP2_")
    ) and "_VOLUME" in upper:
        # Absolute ACP volume writes should overwrite directly instead of queueing
        # many calc actions that make the simulator trail behind the knob.
        return False
    if upper.startswith("L:E_PED_"):
        return True
    if "A_FC_SPEEDBRAKE" in upper:
        return True
    return (
        upper.startswith("L:A_ASP_")
        or upper.startswith("L:A_ASP2_")
        or upper.startswith("L:S_ASP_")
        or upper.startswith("L:S_ASP2_")
    )


def _execute_mux_analog_action(
    lvars: LvarClient | None,
    action: str,
    analog_value: int,
    *,
    sim_backend=None,
) -> bool:
    if not action or lvars is None:
        return False
    command = _normalized_action(action)
    target = _extract_write_lvar(command)
    if not target:
        return False
    scaled = _mobiflight_analog_value(command, analog_value)
    if scaled is None:
        return False
    calc_command = f"{scaled:g} (>L:{target[2:]})" if target.startswith("L:") else ""
    prefer_calc = _prefer_calc_write(target, sim_backend=sim_backend)
    ok = False
    write_mode = "none"
    target_u = target.upper()
    is_asp_volume = (
        (target_u.startswith("L:A_ASP_") or target_u.startswith("L:A_ASP2_"))
        and "_VOLUME" in target_u
    )
    if prefer_calc and calc_command:
        write_mode = "calc-preferred"
        ok = _send_calc_action(sim_backend, calc_command)
    elif is_asp_volume:
        # Coalesce: Mid-ADC-Rauschen darf den einen MF-Slot nicht vollstopfen.
        write_mode = "lvars.set-coalesce"
        try:
            from app.services.wasm_interface_service import WasmInterfaceService

            ok = bool(
                WasmInterfaceService.instance().set_lvar(
                    target, float(scaled), coalesce=True, lane="acp"
                )
            )
        except Exception:
            ok = bool(lvars.set(target, scaled))
    elif lvars.set(target, scaled):
        write_mode = "lvars.set"
        ok = True
    else:
        write_mode = "calc-fallback"
        ok = _send_calc_action(sim_backend, calc_command)
    #region debug-point D:acp-mux-execute
    if target.upper().startswith("L:A_ASP_") or target.upper().startswith("L:A_ASP2_"):
        debug_event(
            "acp.mux.execute",
            target=str(target),
            action=str(action),
            raw_value=int(analog_value),
            scaled_value=float(scaled),
            prefer_calc=bool(prefer_calc),
            write_mode=str(write_mode),
            ok=bool(ok),
        )
    #endregion
    return ok


def _mobiflight_analog_value(command: str, analog_value: int) -> float | None:
    """Map MUX ADC (0..1023) using Mobiflight-style analog formulas."""
    raw = float(analog_value)

    # "@ 1023 / 16000 * 2000 -" → (raw/1023)*16000 - 2000  (Fenix LDG ELEV ft)
    feet_span_match = re.search(
        r"@\s*([\d.]+)\s*/\s*([\d.]+)\s*\*\s*([\d.]+)\s*-",
        command,
        re.IGNORECASE,
    )
    if feet_span_match:
        divisor = float(feet_span_match.group(1))
        span = float(feet_span_match.group(2))
        offset = float(feet_span_match.group(3))
        scaled = (raw / divisor) * span - offset if divisor else -offset
        lo = -offset
        hi = span - offset
        # Fenix AUTO-Detent ≈ -3
        if abs(scaled - (-3.0)) <= 80.0:
            return -3.0
        return max(lo, min(hi, scaled))

    if "A_OH_PNEUMATIC_LDG_ELEV" in command.upper():
        scaled = (raw / 1023.0) * 16000.0 - 2000.0
        if abs(scaled - (-3.0)) <= 80.0:
            return -3.0
        return max(-2000.0, min(14000.0, scaled))

    subtract_match = re.search(
        r"@\s*([\d.]+)\s*-\s*([\d.]+)\s*/(?:\s*(?:near\s*0|0))?\s*max\s*([\d.]+)\s*min",
        command,
        re.IGNORECASE,
    )
    if subtract_match:
        offset = float(subtract_match.group(1))
        divisor = float(subtract_match.group(2))
        max_value = float(subtract_match.group(3))
        # Mobiflight-RPN "@ 15 - 336 /" means "(raw - 15) / 336".
        scaled = (raw - offset) / divisor if divisor else 0.0
        if "near" in command.lower():
            scaled = round(scaled)
        return max(0.0, min(max_value, scaled))

    divide_match = re.search(
        r"@\s*([\d.]+)\s*/\s*0\s*max\s*([\d.]+)\s*min",
        command,
        re.IGNORECASE,
    )
    if divide_match:
        divisor = float(divide_match.group(1))
        max_value = float(divide_match.group(2))
        scaled = raw / divisor if divisor else 0.0
        return max(0.0, min(max_value, scaled))

    divide_near_match = re.search(
        r"@\s*([\d.]+)\s*/\s*near\s*0\s*max\s*([\d.]+)\s*min",
        command,
        re.IGNORECASE,
    )
    if divide_near_match:
        divisor = float(divide_near_match.group(1))
        max_value = float(divide_near_match.group(2))
        scaled = round(raw / divisor) if divisor else 0.0
        return max(0.0, min(max_value, scaled))

    wxr_tilt_match = re.search(
        r"@\s*34\.1\s*/\s*15\s*-\s*-?15\s*max\s*15\s*min",
        command,
        re.IGNORECASE,
    )
    if wxr_tilt_match:
        scaled = (raw / 34.1) - 15.0
        return max(-15.0, min(15.0, scaled))

    wxr_gain_match = re.search(
        r"@\s*113\.6667\s*/\s*5\s*-\s*-?5\s*max\s*4\s*min",
        command,
        re.IGNORECASE,
    )
    if wxr_gain_match:
        scaled = (raw / 113.6667) - 5.0
        return max(WXR_GAIN_LVAR_MIN, min(WXR_GAIN_LVAR_MAX, scaled))

    if "A_WR_TILT" in command.upper():
        scaled = (raw / 34.1) - 15.0
        return max(-15.0, min(15.0, scaled))

    if "A_WR_GAIN" in command.upper():
        scaled = (raw / 113.6667) - 5.0
        return max(WXR_GAIN_LVAR_MIN, min(WXR_GAIN_LVAR_MAX, scaled))

    if "@ 1023 /" in command or "@1023/" in command.replace(" ", ""):
        return max(0.0, min(1.0, raw / 1023.0))

    return max(0.0, min(1.0, raw / 1023.0))


def _resolve_hardware_name(device_name: str) -> str:
    return HARDWARE_NAME_ALIASES.get(device_name, device_name)


def _rmp_panel_powered(runtime: BoardRuntime) -> bool:
    """RMP ON/OFF-Schalter — False = Panel aus, keine Sim→LED-Synchronisation."""
    return runtime.rmp_power_on is not False


def _rmp_inputs_active(runtime: BoardRuntime, now: float) -> bool:
    """Tasten/Encoder — immer wenn Hardware bereit (ON/OFF nur Outputs/Sim-LEDs)."""
    if not _is_rmp_module(runtime.module_name):
        return True
    if not runtime.hardware_ready:
        return False
    return True


def _rmp_outputs_active(runtime: BoardRuntime, now: float) -> bool:
    if not _is_rmp_module(runtime.module_name):
        return True
    if not runtime.hardware_ready:
        return False
    return _rmp_panel_powered(runtime)


def _normalized_action(action: str) -> str:
    if "|" in action:
        return action.split("|")[-1].strip()
    return action.strip()


def _has_real_action(action: str) -> bool:
    command = _normalized_action(action)
    return bool(command) and ("L:" in command or ">L:" in command)


def _should_process_input(mapping: InputMapping, pressed: bool) -> bool:
    if pressed:
        return True
    if (mapping.device or "").upper() == "CLR":
        return True
    if not _has_real_action(mapping.action_off):
        return False
    return _normalized_action(mapping.action_on) != _normalized_action(mapping.action_off)


def _execute_encoder_action(
    lvars: LvarClient | None,
    action: str,
    hevents: BackendHeventClient | None = None,
    *,
    sim_backend=None,
) -> bool:
    if not action or lvars is None:
        return False
    if _execute_delta_lvar_action(lvars, action, sim_backend=sim_backend):
        return True
    if _execute_custom_action(
        lvars,
        action,
        hevents,
        sim_backend=sim_backend,
    ):
        return True

    command = _normalized_action(action)
    if not command:
        return False
    target = _extract_write_lvar(command)
    if not target:
        return False
    if "++" in command:
        if lvars.increment(target):
            return True
        return _send_calc_action(sim_backend, command)
    if "--" in command:
        if lvars.decrement(target):
            return True
        return _send_calc_action(sim_backend, command)
    return False


def _execute_delta_lvar_action(
    lvars: LvarClient | None,
    action: str,
    *,
    sim_backend=None,
) -> bool:
    if not action or lvars is None:
        return False
    command = _normalized_action(action)
    match = re.search(
        r"\(L:([^)]+)\)\s+([\d.]+)\s+([+\-])\s+(?:[\d.]+\s+(?:max|min)\s+)?\(>L:",
        command,
    )
    if match:
        source = f"L:{match.group(1).strip()}"
        delta = float(match.group(2))
        operator = match.group(3)
        target = _extract_write_lvar(command)
        if not target:
            return False
        if "A_FC_SPEEDBRAKE" in command.upper():
            return _send_calc_action(sim_backend, command)
        if _prefer_calc_write(target, sim_backend=sim_backend):
            return _send_calc_action(sim_backend, command)
        current = lvars.get_fast(source, max_age=0.0)
        if current is None:
            current = 0.0
        new_value = current + delta if operator == "+" else current - delta
        clamp = re.search(
            r"[+\-]\s+[\d.]+\s+([\d.]+)\s+(max|min)\s+\(>L:",
            command,
        )
        if clamp:
            bound = float(clamp.group(1))
            if clamp.group(2) == "max":
                new_value = max(bound, new_value)
            else:
                new_value = min(bound, new_value)
        elif "VOLUME" in target.upper():
            new_value = max(0.0, min(1.0, new_value))
        return lvars.set(target, new_value)
    if "(>L:" in command and ("++" in command or "--" in command):
        target = _extract_write_lvar(command)
        if not target:
            return False
        if "++" in command:
            return lvars.increment(target)
        if "--" in command:
            return lvars.decrement(target)
    return False


def _execute_custom_action(
    lvars: LvarClient | None,
    action: str,
    hevents: HeventClient | None = None,
    simvars: SimVarClient | None = None,
    *,
    sim_backend=None,
) -> bool:
    if not action or "MSFS2020CustomInputAction" not in action:
        return False
    if lvars is None:
        return False

    command = _normalized_action(action)
    if not command:
        return False

    if hevents is not None and _execute_hevent_action(
        hevents, lvars, command, simvars=simvars
    ):
        return True

    if "!" in command:
        # Nicht blockieren: mehrere gleichzeitige Button-Presses dürfen nicht
        # durch künstliche Sleeps serialisiert werden.
        if _send_calc_action(sim_backend, command):
            return True
        return _send_calc_action(sim_backend, command)

    target = _extract_write_lvar(command)
    if not target:
        if "(>H:" in command or "if{" in command:
            return _send_calc_action(sim_backend, command)
        return False

    if "(>H:" in command or "if{" in command:
        if _send_calc_action(sim_backend, command):
            return True
        return False

    literal = _extract_literal_value(command)
    if literal is not None:
        # Mehrere (>L:…)-Writes vollständig als Calc senden (nicht nur erste LVar).
        if command.count("(>L:") > 1:
            return _send_calc_action(sim_backend, command)
        calc_command = (
            f"{literal:g} (>L:{target[2:]})" if target.startswith("L:") else command
        )
        if _prefer_calc_write(target, sim_backend=sim_backend):
            return _send_calc_action(sim_backend, calc_command)
        if _fenix_ped_rmp_lvar(target):
            return _send_calc_action(sim_backend, calc_command)
        if lvars.set(target, literal):
            return True
        return _send_calc_action(sim_backend, calc_command)

    try:
        if "++" in command:
            if _prefer_calc_write(target, sim_backend=sim_backend):
                return _send_calc_action(sim_backend, command)
            if lvars.increment(target):
                return True
            return _send_calc_action(sim_backend, command)
        if "--" in command:
            if _prefer_calc_write(target, sim_backend=sim_backend):
                return _send_calc_action(sim_backend, command)
            if lvars.decrement(target):
                return True
            return _send_calc_action(sim_backend, command)
        if "!" in command:
            if _prefer_calc_write(target, sim_backend=sim_backend):
                return _send_calc_action(sim_backend, command)
            if lvars.toggle(target):
                return True
            return _send_calc_action(sim_backend, command)
        if _prefer_calc_write(target, sim_backend=sim_backend):
            return _send_calc_action(sim_backend, command)
        if lvars.set(target, 1.0):
            return True
        return _send_calc_action(sim_backend, command)
    except Exception:
        return _send_calc_action(sim_backend, command)


def _execute_hevent_action(
    hevents: HeventClient,
    lvars: LvarClient,
    command: str,
    simvars: SimVarClient | None = None,
) -> bool:
    if "if{" in command or "(>L:" in command or "(>K:" in command:
        return False
    if "A320_Neo_ATC_BTN" in command:
        from app.services.tcas_mf_writer import send_hevent

        match = re.search(r"A320_Neo_ATC_BTN_(\d+)", command)
        if match:
            return send_hevent(f"A320_Neo_ATC_BTN_{match.group(1)}")
        if "A320_Neo_ATC_BTN_CLR" in command:
            return send_hevent("A320_Neo_ATC_BTN_CLR")
        if "A320_Neo_ATC_BTN_IDENT" in command:
            return send_hevent("A320_Neo_ATC_BTN_IDENT")
        event_match = re.search(r"\(>H:([^)]+)\)", command)
        if event_match:
            return hevents.send(event_match.group(1).strip())
        return False

    if command.startswith("(>H:") and command.count("(>H:") == 1 and "(>L:" not in command:
        event_match = re.search(r"\(>H:([^)]+)\)", command)
        if event_match:
            return hevents.send(event_match.group(1).strip())

    return False


def _execute_tcas_digit(lvars: LvarClient, hevents: HeventClient, digit: int) -> bool:
    from app.services.tcas_commands import _press_digit
    from app.services.tcas_lvar_client import TcasLvarClient

    backend = getattr(hevents, "_backend", None)
    lvar = TcasLvarClient(backend) if backend is not None else TcasLvarClient(lvars)
    return _press_digit(digit, lvar)


def _execute_tcas_clr(
    lvars: LvarClient,
    hevents: HeventClient,
    simvars: SimVarClient | None = None,
) -> bool:
    from app.services.tcas_commands import execute_tcas_clr_press
    from app.services.tcas_lvar_client import TcasLvarClient

    backend = getattr(hevents, "_backend", None)
    lvar = TcasLvarClient(backend) if backend is not None else TcasLvarClient(lvars)
    return execute_tcas_clr_press(lvar, backend)


def _extract_literal_value(command: str) -> float | None:
    match = re.match(r"^(\d+(?:\.\d+)?)\s+\(>L:", command.strip())
    if match:
        return float(match.group(1))
    return None


def _normalize_lvar_name(raw: str) -> str:
    name = raw.strip()
    if not name:
        return ""
    if not name.startswith("L:"):
        name = f"L:{name}"
    comma = name.find(",")
    if comma != -1:
        name = name[:comma].strip()
    return name


def _extract_write_lvar(command: str) -> str:
    marker = "(>L:"
    start = command.find(marker)
    if start != -1:
        start += len(marker)
        end = command.find(")", start)
        if end == -1:
            end = len(command)
        return _normalize_lvar_name(command[start:end])

    if "!" in command:
        matches = re.findall(r"\(L:([^)]+)\)", command)
        if matches:
            return _normalize_lvar_name(matches[-1])
    return ""


def _parse_simvar(source: str) -> tuple[str, str] | None:
    source = source.strip()
    if not source.startswith("(A:") or not source.endswith(")"):
        return None
    inner = source[3:-1]
    if "," in inner:
        name, units = inner.rsplit(",", 1)
        return name.strip(), units.strip().title()
    return inner.strip(), "Number"


def _extract_lvar(source: str) -> str:
    if not source:
        return ""
    source = source.strip()
    if source.startswith("L:"):
        return source
    if source.startswith("(") and "L:" in source:
        start = source.find("L:")
        end = source.find(",", start)
        if end == -1:
            end = source.find(")", start)
        if end == -1:
            end = len(source)
        return source[start:end].strip()
    return ""


def _extract_subscribe_target(source: str) -> str:
    """MobiFlight MF.SimVars.Add-Ziel für Live-Push (L: oder A:)."""
    source = source.strip()
    if not source:
        return ""

    if source.startswith("(A:"):
        end = source.find(")")
        if end > 0:
            tail = source[end + 1 :].strip()
            base = source[: end + 1]
            return f"{base} {tail}".strip() if tail else base

    lvar = _extract_lvar(source)
    if lvar:
        return _normalize_lvar_name(lvar)

    simvar = _parse_simvar(source)
    if simvar:
        return f"(A:{simvar[0]}, {simvar[1]})"
    return ""


def _wxr_probe_value_to_percent(key: str, value: float) -> float:
    key_u = key.strip().upper()
    val = float(value)
    if "100 *" in key_u:
        return max(0.0, min(100.0, val))
    if key_u.startswith("(L:"):
        if abs(val) <= 1.0:
            return max(0.0, min(100.0, val * 100.0))
        return max(0.0, min(100.0, val))
    if "LIGHT POTENTIOMETER" in key_u:
        return max(0.0, min(100.0, val))
    return max(0.0, min(100.0, val))


def _wxr_percent_to_pwm(percent: float) -> int:
    """WXR CTRL-WXR.ino: duty = 255 - state (nochmal invertiert).

    Host muss deshalb Mobi-Kurve senden — sonst ist INT LT 100 % = PWM 254 =
    duty 1 = Panel aus („voll drehen → aus / falsche Seite“).
    """
    return _rmp_mobi_pwm_from_percent(percent)


def _normalize_subscribe_key(name: str) -> str:
    return name.strip().upper()


def _normalize_output_pin(pin: str) -> str:
    if pin == "Anunnciator Brt":
        return "Annunciator Brt"
    return pin


def _rmp_runtime_profile_key(runtime: BoardRuntime) -> str:
    seat = (getattr(runtime.mapping, "pilot_seat", "") or "").upper()
    module = (runtime.module_name or "").strip().upper()
    if seat == "FO" or module == "RMP-FO":
        return "fo"
    return "captain"


def _rmp_lvar_belongs_to_runtime(lvar_key: str, runtime: BoardRuntime) -> bool:
    """I_/N_PED-RMP-LVars nur dem passenden Board (RMP1 vs RMP2) zuordnen."""
    profile = get_rmp_profile(_rmp_runtime_profile_key(runtime))
    return profile.prefix.upper() in (lvar_key or "").upper()


def _rmp_mapping_annunciator_key(name: str) -> str | None:
    upper = (name or "").upper()
    if "ADF" in upper:
        return "ADF"
    if "ILS" in upper:
        return "ILS"
    if "MLS" in upper or "GLS" in upper:
        return "MLS"
    return None


def _rmp_is_channel_led_mapping(mapping: OutputMapping) -> bool:
    """Kanal-Annuniatoren (VHF/HF/NAV/…) — während lokalem Tastendruck nicht überschreiben."""
    name = (mapping.name or "").upper()
    if not name.startswith("PED-RMP"):
        return False
    return any(
        token in name
        for token in ("VHF", "HF1", "HF2", "-AM", "NAV", "VOR")
    )


def _rmp_hardware_annunciator_led(mapping: OutputMapping) -> bool:
    """Legacy-Hook — ADF/ILS/MLS folgen Fenix I_PED_* (Sim-Sync)."""
    return False


def _rmp_sr_led_value(
    mapping: OutputMapping, output_value: int | None
) -> int | None:
    from app.services.rmp_lvars import rmp_indicator_lit

    src = (mapping.source or "").upper()
    if "I_PED_RMP" in src:
        return 1 if rmp_indicator_lit(output_value) else 0
    if output_value is None:
        return None
    return 1 if output_value else 0


def _resolve_output_value(
    mapping: OutputMapping,
    lvars: LvarClient,
    simvars: SimVarClient | None,
    fast: bool = False,
) -> int | None:
    pin = _normalize_output_pin(mapping.pin or mapping.device or mapping.name)

    if pin == "Backlight_Brt":
        return _resolve_tcas_integral_backlight(lvars, simvars)

    if pin == "LED_ATC_FAIL":
        max_age = 0.05 if fast else 0.0
        return _resolve_tcas_atc_fail(lvars, max_age=max_age)

    if mapping.transform and not mapping.source:
        try:
            return max(0, min(255, int(float(mapping.transform))))
        except ValueError:
            return None

    simvar = _parse_simvar(mapping.source)
    if simvar and simvars is not None:
        raw = simvars.get(simvar[0], simvar[1])
        if raw is not None:
            return _apply_output_modifiers(mapping, raw, pwm=True)
        # SimVar über SimConnect nicht verfügbar — MobiFlight-Cache für (A:...) versuchen
        src = (mapping.source or "").strip()
        if src.startswith("(A:"):
            from app.services.sim_backend.wasm_push import lvar_cache_get
            cached = lvar_cache_get(src, max_age=0.5)
            if cached is None:
                cached = lvar_cache_get(src, max_age=0.0)
            if cached is not None:
                pwm = pin in PWM_OUTPUT_PINS
                return _apply_output_modifiers(mapping, float(cached), pwm=pwm)
        return None

    max_age = 0.05 if fast else 0.0
    raw = _read_source_value(mapping.source, lvars, max_age=max_age)
    if raw is None and pin in {"Backlight_BRT", "Backlight_Brt", "Annu_BRT"}:
        src = (mapping.source or "").upper()
        if "A_PED_LIGHTING_PEDESTAL" in src:
            return _resolve_tcas_integral_backlight(lvars, simvars)
        fallback = _resolve_integral_backlight(lvars, simvars)
        if fallback is not None:
            return fallback
    if raw is None:
        return None

    pwm = pin in PWM_OUTPUT_PINS
    return _apply_output_modifiers(mapping, raw, pwm=pwm)


def _apply_transform(expression: str, raw: float) -> float:
    expr = expression.strip()
    if expr == "$":
        return raw
    if expr == "$+1":
        return raw + 1.0
    if_match = re.match(r"^if\(\$==(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)\)$", expr)
    if if_match:
        compare = float(if_match.group(1))
        true_value = float(if_match.group(2))
        false_value = float(if_match.group(3))
        return true_value if raw == compare else false_value
    if "-" in expr and "*" in expr and "$" in expr:
        # z.B. 254-$*2.5
        parts = expr.split("-", 1)
        if len(parts) == 2 and parts[1].startswith("$*"):
            factor = float(parts[1][2:])
            return float(parts[0]) - raw * factor
    try:
        return float(expr)
    except ValueError:
        return raw


def _source_raw_from_lvar_value(source: str, lvar_value: float) -> float:
    """Wendet Source-Ausdruck (z. B. ``100 *``) auf einen gepushten LVAR-Wert an."""
    source_stripped = (source or "").strip()
    if not source_stripped:
        return float(lvar_value)

    value = float(lvar_value)
    tail = source_stripped
    lvar = _extract_lvar(source_stripped)
    if tail.startswith("(") and ")" in tail:
        tail = tail[tail.index(")") + 1 :].strip()
    elif lvar and tail.upper().startswith(lvar.upper()):
        tail = tail[len(lvar) :].strip()

    if "*" in tail and abs(value) <= 1.0:
        try:
            result = value
            for part in tail.split("*"):
                part = part.strip()
                if part:
                    result *= float(part)
            return result
        except ValueError:
            return value
    return value


def _read_source_value(
    source: str,
    lvars: LvarClient,
    max_age: float = 0.0,
) -> float | None:
    from app.services.sim_backend.wasm_push import lvar_cache_get

    source_stripped = source.strip()
    # A-Var Calc-Code direkt aus MobiFlight-Cache lesen  (z.B. "(A:LIGHT POTENTIOMETER:85, percent)")
    if source_stripped.startswith("(A:"):
        cache_age = max_age if max_age > 0 else 0.12
        cached = lvar_cache_get(source_stripped, max_age=cache_age)
        if cached is None:
            cached = lvar_cache_get(source_stripped, max_age=0.0)
        return float(cached) if cached is not None else None

    lvar = _extract_lvar(source)
    if not lvar:
        return None

    alt_lvars: list[str] = []
    upper_lvar = lvar.upper()
    if upper_lvar.startswith("L:I_OH_"):
        alt_lvars.append(f"L:S_OH_{lvar[7:]}")
        alt_lvars.append(f"L:A_OH_{lvar[7:]}")

    cache_age = max_age if max_age > 0 else 0.12
    cached = lvar_cache_get(lvar, max_age=cache_age)
    raw = cached
    if raw is None:
        raw = lvars.get_fast(lvar, max_age=max_age)
    if raw is None:
        for alt in alt_lvars:
            raw = lvar_cache_get(alt, max_age=cache_age)
            if raw is None:
                raw = lvars.get_fast(alt, max_age=max_age)
            if raw is not None:
                lvar = alt
                break
    if raw is None:
        subscribe_targets = [lvar, *alt_lvars]
        need_subscribe = any(
            _normalize_subscribe_key(name) not in _ON_DEMAND_SUBSCRIBE_TRIED
            for name in subscribe_targets
        )
        if need_subscribe:
            for name in subscribe_targets:
                _ON_DEMAND_SUBSCRIBE_TRIED.add(_normalize_subscribe_key(name))
            backend = getattr(lvars, "_backend", None)
            subscribe = getattr(backend, "subscribe_lvars", None)
            if callable(subscribe):
                try:
                    subscribe(subscribe_targets, live_names=set(subscribe_targets))
                except TypeError:
                    try:
                        subscribe(subscribe_targets)
                    except Exception:
                        pass
                except Exception:
                    pass
            for name in subscribe_targets:
                raw = lvar_cache_get(name, max_age=0.0)
                if raw is None:
                    raw = lvars.get_fast(name, max_age=0.0)
                if raw is not None:
                    lvar = name
                    break
    if raw is None:
        return None

    return _source_raw_from_lvar_value(source, float(raw))


def _tcas_light_value_to_percent(key: str, value: float) -> float:
    """Fenix INT LT PED/MAIN — Push-Wert → 0–100 % (MobiFlight-kompatibel)."""
    if key in WXR_LIGHT_PROBE_KEYS:
        return _wxr_probe_value_to_percent(key, value)
    val = float(value)
    norm = _normalize_subscribe_key(key)
    if "A_PED_LIGHTING" in norm or "A_OH_LIGHTING" in norm:
        if abs(val) <= 1.0:
            return max(0.0, min(100.0, val * 100.0))
        return max(0.0, min(100.0, val))
    if abs(val) <= 1.0:
        return max(0.0, min(100.0, val * 100.0))
    return max(0.0, min(100.0, val))


_ANN_LT_LAST_LOG: dict[str, float] = {}
_ON_DEMAND_SUBSCRIBE_TRIED: set[str] = set()


def _cpt_door_hw_bl_pwm(sim_pwm: int) -> int:
    """CPT_DOOR.ino Pin 9: active-HIGH — Sim-PWM 0=aus, 254=hell."""
    return max(0, min(255, int(sim_pwm)))


def _cpt_door_analog_usable(
    raw: int, *, lo: int = 1023, hi: int = 0, track_lo: int = 1023, track_hi: int = 0
) -> bool:
    """Poti durchlassen sobald Bewegung/Extrem sichtbar — nicht erst ab span 150.

    Früher: Werte ~60–80 (schwaches Flachband) wurden für immer verworfen,
    obwohl der User die Potis verdreht — „Flood tot“ trotz Stecker.
    """
    track_span = int(track_hi) - int(track_lo)
    if track_span >= 40:
        return True
    if raw >= 100:  # schon deutlich über Float-Boden
        return True
    if raw >= CPT_DOOR_ANALOG_MIN_HIGH:
        return True
    if raw <= CPT_DOOR_ANALOG_TRUST_LOW and lo <= CPT_DOOR_ANALOG_TRUST_LOW:
        return True
    if hi >= 100 and raw > CPT_DOOR_ANALOG_TRUST_LOW:
        return True
    if lo <= CPT_DOOR_ANALOG_TRUST_LOW and raw < CPT_DOOR_ANALOG_MIN_HIGH:
        return True
    # Erste Samples im niedrigen Band: trotzdem durch (Deadband filtert Rauschen).
    if 0 <= raw <= 200 and track_span >= 12:
        return True
    return False


def _cpt_door_analog_extreme_glitch(prev: int | None, raw: int, lo: int, hi: int) -> bool:
    """Mitte→0/1023 ohne je echte Extremstellung = Kontaktfehler, nicht weiterleiten."""
    if raw <= CPT_DOOR_ANALOG_TRUST_LOW and lo > CPT_DOOR_ANALOG_TRUST_LOW:
        if prev is None or prev >= CPT_DOOR_ANALOG_MIN_HIGH:
            return True
    if raw >= CPT_DOOR_ANALOG_TRUST_HIGH and hi < CPT_DOOR_ANALOG_TRUST_HIGH:
        if prev is None or prev <= CPT_DOOR_FLOAT_BAND_HI:
            return True
    return False


def _cpt_door_analog_flip_glitch(prev: int, raw: int, dt_sec: float) -> bool:
    """1023↔0 Sprünge in <90 ms = Kontakt/Rauschen, nicht weiterleiten."""
    if dt_sec > CPT_DOOR_ANALOG_FLIP_MS:
        return False
    if prev > 350 and raw < 120:
        return True
    if prev < 120 and raw > 350:
        return True
    if prev > 750 and raw < 500:
        return True
    if prev < 500 and raw > 750:
        return True
    return False


def _ann_lt_test_active(lvars: LvarClient) -> bool:
    """True, wenn der Overhead-ANN-LT-Schalter in TEST steht (alle LEDs voll)."""
    from app.services.sim_backend.wasm_push import lvar_cache_get

    # Fenix MCC schreibt oft S_OH_IN_LT_ANN_LT; Bridge-Sync nutzt INT.
    candidates = (ANN_LT_TEST_LVAR, "L:S_OH_IN_LT_ANN_LT")
    val = None
    used = ANN_LT_TEST_LVAR
    for name in candidates:
        raw = lvar_cache_get(name, max_age=30.0)
        if raw is None:
            raw = lvars.get_fast(name, max_age=30.0)
        if raw is None:
            continue
        val = int(round(float(raw)))
        used = name
        break
    if val is None:
        return False
    prev = _ANN_LT_LAST_LOG.get(used)
    if prev != val:
        _ANN_LT_LAST_LOG[used] = val
        label = "TEST" if val == 2 else ("dim" if val == 0 else "brt")
        _log.info("[ANN-LT] %s = %d (%s)", used, val, label)
    # 0=Dim, 1=Brt, 2=Test — nur Test erzwingt alle Annunciators
    return val == 2


def _tcas_lvar_percent(
    lvars: LvarClient,
    name: str,
) -> float | None:
    """Einzelnen INT-LT-LVar lesen (Push-Cache-zuerst, kein TCP-Blocking) → 0–100 %."""
    from app.services.sim_backend.wasm_push import lvar_cache_get

    # Push-Cache zuerst: max_age=30s verhindert TCP-Fallback (WasmBridgeClient.get_lvar
    # hat 2s Timeout und blockiert den Bridge-Worker-Thread).
    raw = lvar_cache_get(name, max_age=30.0)
    if raw is None:
        # WasmBridgeClient-Cache mit großzügigem max_age (kein TCP bei Cache-Hit)
        raw = lvars.get_fast(name, max_age=30.0)
    if raw is not None:
        val = float(raw)
        if abs(val) <= 1.0:
            return max(0.0, min(100.0, val * 100.0))
        return max(0.0, min(100.0, val))
    calc = f"({name}) 100 *"
    raw = lvar_cache_get(calc, max_age=999.0)
    if raw is not None:
        return max(0.0, min(100.0, float(raw)))
    return None


def _pedestal_int_lt_ped_percent(
    lvars: LvarClient,
    simvars: SimVarClient | None,
    *,
    ped_only: bool = False,
) -> float:
    """INT LT PED (Pedestal) — gemeinsame Fenix-Beleuchtung für Pedestal-Panels.

    ped_only=True (ACP/TCAS/WXR/ECAM): nur L:A_PED_LIGHTING_PEDESTAL, sonst 0 %.
    ped_only=False (RMP): Ped zuerst, dann OVD/Poti, sonst 0 %.
    """
    if _ann_lt_test_active(lvars):
        return 100.0

    ped = _tcas_lvar_percent(lvars, PEDESTAL_INT_LT_PED_LVAR)
    if ped is not None:
        return ped
    if ped_only:
        if simvars is not None:
            for idx in (85, 15, 86):
                percent = simvars.get(f"LIGHT POTENTIOMETER:{idx}", "Percent")
                if percent is not None:
                    return max(0.0, min(100.0, float(percent)))
        return 0.0

    ovd = _tcas_lvar_percent(lvars, "L:A_OH_LIGHTING_OVD")
    if ovd is not None:
        return ovd

    if simvars is not None:
        for idx in (85, 15, 86):
            percent = simvars.get(f"LIGHT POTENTIOMETER:{idx}", "Percent")
            if percent is not None:
                return max(0.0, min(100.0, float(percent)))

    return 0.0


def _tcas_integral_lighting_percent(
    lvars: LvarClient,
    simvars: SimVarClient | None,
) -> float:
    """TCAS Backlight — eigenständig nur INT LT PED (wie WXR/ECAM)."""
    return _pedestal_int_lt_ped_percent(lvars, simvars, ped_only=True)


def _tcas_potentiometer_percent(simvars: SimVarClient | None) -> float:
    if simvars is None:
        return 0.0
    best = 0.0
    for idx in (85, 15, 86):
        percent = simvars.get(f"LIGHT POTENTIOMETER:{idx}", "Percent")
        if percent is not None:
            best = max(best, max(0.0, min(100.0, float(percent))))
    return best


def _tcas_integral_percent_to_pwm(percent: float) -> int:
    """0–100 % → 0..254 (hoch = hell, 0 = aus).

    Die Hardware ist active-low; die Invertierung passiert in der Firmware
    (applyOutputs). Hier bleibt die intuitive Skala hoch = hell.
    """
    pct = max(0.0, min(100.0, float(percent)))
    if pct <= TCAS_BACKLIGHT_CONFIRM_MIN_PCT:
        return 0
    return max(1, min(254, int(round(pct * 254.0 / 100.0))))


def _tcas_backlight_is_on(percent: float | None) -> bool:
    return percent is not None and float(percent) > TCAS_BACKLIGHT_CONFIRM_MIN_PCT


def _tcas_backlight_sr_mask(pwm: int, percent: float | None = None) -> int:
    """SR-Labels an, solange INT LT PED > 0 % (active-low: PWM-Wert irrelevant)."""
    del pwm
    return 0xFF if _tcas_backlight_is_on(percent) else 0


def _resolve_tcas_integral_backlight(
    lvars: LvarClient,
    simvars: SimVarClient | None,
) -> int:
    """TCAS — nur INT LT PED, nur bei AC-Strom."""
    if not _tcas_ac_bus_powered(lvars):
        return 0
    pct = _tcas_integral_lighting_percent(lvars, simvars)
    return _tcas_integral_percent_to_pwm(pct)


def _interpolate_pedestal_backlight(percent: float) -> int:
    percent = max(0.0, min(100.0, percent))
    # MobiFlight ATC-TCAS: 0 % Poti -> PWM 255, 100 % Poti -> PWM 100
    pwm = 255.0 - percent * 1.55
    return max(0, min(255, int(round(pwm))))


def _resolve_integral_backlight(
    lvars: LvarClient,
    simvars: SimVarClient | None,
) -> int:
    from app.services.sim_backend.wasm_push import lvar_cache_get as _lc
    powered = _lc("L:A32NX_ELEC_AC_1_BUS_IS_POWERED", max_age=30.0)
    if powered is None:
        powered = lvars.get_fast("L:A32NX_ELEC_AC_1_BUS_IS_POWERED", max_age=30.0)
    if powered is None or float(powered) == 0:
        return 0
    if simvars is not None:
        percent = simvars.get("LIGHT POTENTIOMETER:85", "Percent")
        if percent is not None:
            return _interpolate_pedestal_backlight(float(percent))
    return 0


def _tcas_ac_bus_powered(lvars: LvarClient, max_age: float = 0.5) -> bool:
    from app.services.sim_backend.wasm_push import lvar_cache_get

    saw_reading = False
    # Push-Cache zuerst mit großzügigem max_age — kein TCP-Blocking
    for name in TCAS_AC_BUS_LVARS:
        raw = lvar_cache_get(name, max_age=30.0)
        if raw is None:
            raw = lvars.get_fast(name, max_age=30.0)
        if raw is None:
            continue
        saw_reading = True
        if float(raw) > 0.01:
            return True
    if saw_reading:
        # LVar-Daten vorhanden, aber kein Bus mit Strom → False
        return False
    # Kein LVar-Readback → SimVar-Fallback (Push-Cache für EXTERNAL POWER)
    for sim_key in (
        "(A:EXTERNAL POWER ON:1, Bool)",
        "(A:EXTERNAL POWER ON:1, Number)",
    ):
        raw = lvar_cache_get(sim_key, max_age=30.0)
        if raw is not None and float(raw) > 0.01:
            return True
    # Kein Readback verfügbar (leerer Cache beim Start) → optimistisch True
    # vermeidet spuriöses Backlight-Aus direkt nach App-Start
    return True


def _pedestal_ac_bus_powered(lvars: LvarClient, max_age: float = 0.5) -> bool:
    """EXT PWR / AC-Bus — gilt für alle Pedestal-Panels (nicht TCAS-spezifisch)."""
    return _tcas_ac_bus_powered(lvars, max_age)


def _tcas_ac_bus_confirmed_off(lvars: LvarClient, max_age: float = 0.5) -> bool:
    """True nur wenn Bus-LVars gelesen wurden und alle ≈0 (nicht „noch unbekannt“)."""
    from app.services.sim_backend.wasm_push import lvar_cache_get

    saw_reading = False
    for max_probe_age in (max_age, 2.0, 999.0):
        for name in TCAS_AC_BUS_LVARS:
            raw = lvars.get_fast(name, max_age=max_probe_age)
            if raw is None:
                raw = lvar_cache_get(name, max_age=max_probe_age)
            if raw is None:
                continue
            saw_reading = True
            if float(raw) > 0.01:
                return False
        if saw_reading:
            return True
        for sim_key in (
            "(A:EXTERNAL POWER ON:1, Bool)",
            "(A:EXTERNAL POWER ON:1, Number)",
            "A:EXTERNAL POWER ON:1",
        ):
            raw = lvar_cache_get(sim_key, max_age=max_probe_age)
            if raw is None:
                continue
            saw_reading = True
            if float(raw) > 0.01:
                return False
        if saw_reading:
            return True
    return False


def _tcas_panel_has_power(lvars: LvarClient, max_age: float = 0.05) -> bool:
    return _tcas_ac_bus_powered(lvars, max_age=max_age)


def _resolve_tcas_atc_fail(lvars: LvarClient, max_age: float = 0.05) -> int:
    if not _tcas_panel_has_power(lvars, max_age):
        return 0
    from app.services.sim_backend.wasm_push import lvar_cache_get

    for name in ("L:I_XPDR_FAIL",):
        raw: float | None = None
        for age in (max_age, 0.5, 2.0, 999.0):
            raw = lvars.get_fast(name, max_age=age)
            if raw is None:
                raw = lvar_cache_get(name, max_age=age)
            if raw is not None:
                break
        if raw is None:
            continue
        val = float(raw)
        # Nur 0/1 — Squawk/Frequenz (z. B. 2000) darf FAIL nicht einschalten
        if val < 0.0 or val > 1.5:
            continue
        return 1 if val >= 0.5 else 0
    return 0


def _read_tcas_squawk(
    lvars: LvarClient,
    simvars: SimVarClient | None,
    max_age: float,
) -> int | None:
    from app.services.tcas_lvars import is_valid_xpdr_code

    ages = (max_age, 2.0) if max_age < 2.0 else (max_age,)
    candidates: list[int] = []
    for age in ages:
        for name in (
            "L:N_FREQ_XPDR_SELECTED",
            "L:N_FREQ_STANDBY_XPDR_SELECTED",
            "L:A32NX_TRANSPONDER_CODE",
        ):
            freq_raw = lvars.get_fast(name, max_age=age)
            if freq_raw is not None:
                val = int(freq_raw)
                if is_valid_xpdr_code(val):
                    candidates.append(val)
        for name in (
            "L:TRANSPONDER CODE:1",
            "L:XMLVAR_TransponderCode",
        ):
            raw = lvars.get_fast(name, max_age=age)
            if raw is not None:
                val = int(raw)
                if is_valid_xpdr_code(val):
                    candidates.append(val)
        from app.services.sim_backend.wasm_push import lvar_cache_get

        for sim_key in (
            "(A:TRANSPONDER CODE:1, Number)",
            "A:TRANSPONDER CODE:1",
        ):
            cached = lvar_cache_get(sim_key, max_age=age if age > 0 else 999.0)
            if cached is not None:
                val = int(cached)
                if is_valid_xpdr_code(val):
                    candidates.append(val)
    if simvars is not None:
        code = simvars.get("TRANSPONDER CODE:1", "Number")
        if is_valid_xpdr_code(code):
            candidates.append(int(code))
    if not candidates:
        return None
    valid = [c for c in candidates if 1000 <= c <= 7777]
    if valid:
        return valid[0]
    return candidates[0]


def _ensure_tcas_xpndr_lvars(lvars: LvarClient) -> None:
    for name, default in (
        ("L:XPNDR_clr", 0.0),
        ("L:XPNDR_pos", 0.0),
        ("L:XPNDR_temp", 0.0),
        ("L:XPNDR_timeout", 0.0),
        ("L:XPNDR_act", 0.0),
        ("L:XPNDR_key", 0.0),
    ):
        if lvars.get_fast(name, max_age=999.0) is None:
            lvars.set(name, default)


def _tcas_simulation_time(simvars: SimVarClient | None) -> float | None:
    if simvars is None:
        return None
    for name, units in (("SIMULATION TIME", "seconds"), ("SIMULATION TIME", "Seconds")):
        value = simvars.get(name, units)
        if value is not None:
            return float(value)
    return None


def _process_tcas_xpndr_act(
    lvars: LvarClient,
    simvars: SimVarClient | None,
    sim_backend=None,
) -> None:
    from app.services.tcas_commands import process_xpndr_act
    from app.services.tcas_lvar_client import TcasLvarClient

    backend = sim_backend
    if backend is None and hasattr(lvars, "_backend"):
        backend = getattr(lvars, "_backend", None)
    lvar = TcasLvarClient(backend) if backend is not None else None
    if lvar is None:
        return
    sim_time = _tcas_simulation_time(simvars)
    process_xpndr_act(lvar, backend, sim_time=sim_time)


def _poll_tcas_timeout(lvars: LvarClient, simvars: SimVarClient | None) -> None:
    timeout = float(lvars.get_fast("L:XPNDR_timeout", max_age=0.0) or 0.0)
    if timeout <= 0:
        return
    sim_time = _tcas_simulation_time(simvars)
    if sim_time is None or sim_time <= timeout:
        return
    lvars.set("L:XPNDR_timeout", 0.0)
    lvars.set("L:XPNDR_temp", 0.0)
    lvars.set("L:XPNDR_pos", 0.0)
    lvars.set("L:XPNDR_clr", 0.0)


def _format_tcas_display(
    lvars: LvarClient,
    max_age: float = 0.05,
    simvars: SimVarClient | None = None,
    squawk_cache: BoardRuntime | None = None,
    *,
    allow_partial: bool = True,
) -> str | None:
    from app.services.tcas_lvars import format_fenix_xpdr_display, is_valid_xpdr_code

    get = lvars.get_fast
    fenix_text = format_fenix_xpdr_display(
        get, max_age=max_age, allow_partial=allow_partial
    )
    if fenix_text is not None:
        freq = _read_tcas_squawk(lvars, simvars, max_age)
        if squawk_cache is not None and is_valid_xpdr_code(freq):
            squawk_cache.tcas_squawk_cache = int(freq)
        return fenix_text

    clr = lvars.get_fast("L:XPNDR_clr", max_age=max_age)
    if clr is not None and float(clr) > 0:
        pos_raw = lvars.get_fast("L:XPNDR_pos", max_age=max_age)
        temp_raw = lvars.get_fast("L:XPNDR_temp", max_age=max_age)
        pos = int(pos_raw or 0)
        temp = int(temp_raw or 0)
        if 0 <= pos <= 4 and 0 <= temp <= 9999:
            code = f"{temp:04d}"[-4:]
            if pos == 0:
                return "    "
            if pos == 1:
                return "@   "
            if pos == 2:
                return f"@{code[1:].rjust(3)}"
            if pos == 3:
                return f"@{code[2:].rjust(2)}"
            return code.rjust(4)

    freq = _read_tcas_squawk(lvars, simvars, max_age)
    if is_valid_xpdr_code(freq):
        if squawk_cache is not None:
            squawk_cache.tcas_squawk_cache = int(freq)
        return f"{freq:04d}"[-4:]

    if freq == 8000:
        if squawk_cache is not None:
            squawk_cache.tcas_squawk_cache = None
        return "    "

    if squawk_cache is not None and squawk_cache.tcas_squawk_cache is not None:
        return f"{squawk_cache.tcas_squawk_cache:04d}"[-4:]

    return "    "


def _format_display_text(
    mapping: OutputMapping,
    lvars: LvarClient,
    max_age: float = 0.05,
    *,
    runtime: BoardRuntime | None = None,
    display_module: int | None = None,
    rmp_profile=None,
) -> str | None:
    from app.services.rmp_lvars import format_rmp_display_from_mapping, rmp_normalize_freq_hz

    sentinel = FREQ_SENTINEL
    if mapping.compare_operand == "=" and mapping.compare_value:
        try:
            sentinel = int(float(mapping.compare_value))
        except ValueError:
            pass

    if (
        runtime is not None
        and _is_rmp_module(runtime.module_name)
        and display_module is not None
    ):
        import time as _time

        local_hz = runtime.rmp_local_hz.get(display_module)
        if local_hz is not None and _time.monotonic() < runtime.rmp_encoder_edit_until:
            return _rmp_format_display_hz(
                display_module,
                mapping,
                int(local_hz),
                sentinel=sentinel,
                lvars=lvars,
                profile=rmp_profile,
            )
        raw = _read_source_value(mapping.source, lvars, max_age=max_age)
        if raw is None:
            return None
        hz = rmp_normalize_freq_hz(raw)
        if hz is None:
            hz = int(round(float(raw)))
        return _rmp_format_display_hz(
            display_module,
            mapping,
            hz,
            sentinel=sentinel,
            lvars=lvars,
            profile=rmp_profile,
        )

    raw = _read_source_value(mapping.source, lvars, max_age=max_age)
    if raw is None:
        return None

    sentinel_text = mapping.compare_if.strip() if mapping.compare_if else "dAtA"
    course_mode = bool((mapping.compare_if or "").startswith("C-"))
    return format_rmp_display_from_mapping(
        raw,
        sentinel=sentinel,
        sentinel_text=sentinel_text,
        course_mode=course_mode,
    )


def _apply_output_modifiers(mapping: OutputMapping, raw: float, pwm: bool) -> int:
    value = raw

    if mapping.transform:
        value = _apply_transform(mapping.transform, raw)

    if mapping.compare_if or mapping.compare_else:
        try:
            if mapping.compare_operand == "=" and mapping.compare_value != "":
                cmp_target = float(mapping.compare_value)
                if value == cmp_target:
                    value = float(mapping.compare_if)
                else:
                    value = float(mapping.compare_else)
            else:
                truthy = bool(int(value)) if value in (0, 1) else value > 0
                value = float(mapping.compare_if) if truthy else float(mapping.compare_else)
        except ValueError:
            value = 1.0 if value else 0.0

    if pwm:
        # Nach Transform: Wert ist bereits 0–255 (kein %-Scaling mehr)
        if mapping.transform:
            return max(0, min(255, int(value)))
        if 0.0 <= value <= 1.0:
            return max(0, min(255, int(value * 255)))
        if 0.0 <= value <= 100.0:
            return max(0, min(255, int(value * 255 / 100)))
        return max(0, min(255, int(value)))

    if value in (0, 1) or value in (0.0, 1.0):
        return 1 if int(value) else 0
    return 1 if float(value) > 0.0 else 0
