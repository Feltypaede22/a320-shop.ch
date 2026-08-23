"""
MSFS COM1 Active / STBY umschalten — SimConnect lokal + Bridge-UDP :5006.
"""

from __future__ import annotations

import json
import logging
import socket
import sys
import threading
from typing import Literal, Optional

from modules.freq_match import normalize_freq

logger = logging.getLogger(__name__)

TuneTarget = Literal["active", "stby"]

_lock = threading.Lock()
_sm = None
_ok = False
_c_ulong = None
_ev_hz = None
_ev_stby_hz = None
_ev_stby_bcd = None
_ev_swap = None
_ev_set = None


def mhz_to_bcd_hz(mhz: float) -> int:
    """118.500 MHz -> 0x11850000 (Fallback COM_STBY_RADIO_SET)."""
    khz = int(round(float(mhz) * 1000.0))
    s = f"{khz:06d}"[-6:]
    bcd = 0
    for ch in s:
        bcd = (bcd << 4) | int(ch)
    return bcd << 8


def _ensure_simconnect() -> bool:
    global _sm, _ok, _c_ulong, _ev_hz, _ev_stby_hz, _ev_stby_bcd, _ev_swap, _ev_set
    if _ok and _sm is not None:
        return True
    try:
        from ctypes import c_ulong

        from SimConnect import SimConnect  # type: ignore
    except ImportError:
        logger.warning("SimConnect-Paket fehlt — COM1 nur via Bridge-UDP")
        return False
    try:
        _sm = SimConnect()
        _c_ulong = c_ulong
        _ev_hz = _sm.map_to_sim_event(b"COM_RADIO_SET_HZ")
        # MSFS: STBY zuverlässig nur über Hz (BCD oft wirkungslos / ohne 8.33)
        _ev_stby_hz = _sm.map_to_sim_event(b"COM_STBY_RADIO_SET_HZ")
        _ev_stby_bcd = _sm.map_to_sim_event(b"COM_STBY_RADIO_SET")
        _ev_swap = _sm.map_to_sim_event(b"COM_STBY_RADIO_SWAP")
        _ev_set = _sm.map_to_sim_event(b"COM_RADIO_SET")
        _ok = True
        logger.info("SimConnect COM1 tuner ready (ACTIVE_HZ + STBY_HZ)")
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("SimConnect COM1 connect fail: %s", exc)
        _disconnect()
        return False


def _disconnect() -> None:
    global _sm, _ok, _ev_hz, _ev_stby_hz, _ev_stby_bcd, _ev_swap, _ev_set
    _ok = False
    _ev_hz = _ev_stby_hz = _ev_stby_bcd = _ev_swap = _ev_set = None
    sm = _sm
    _sm = None
    if sm is not None:
        try:
            sm.exit()
        except Exception:  # noqa: BLE001
            pass


def set_com1_local(
    freq: str | float,
    *,
    target: TuneTarget = "active",
) -> bool:
    """Setzt COM1 Active oder STBY lokal per SimConnect."""
    norm = normalize_freq(freq)
    if not norm:
        return False
    mhz = float(norm)
    tgt = "stby" if str(target).lower() in {"stby", "standby", "s"} else "active"
    with _lock:
        if not _ensure_simconnect():
            return False
        assert _sm is not None and _c_ulong is not None
        try:
            hz = int(round(mhz * 1_000_000))
            bcd = mhz_to_bcd_hz(mhz)
            if tgt == "stby":
                if _ev_stby_hz is not None:
                    _sm.send_event(_ev_stby_hz, _c_ulong(hz))
                elif _ev_stby_bcd is not None:
                    _sm.send_event(_ev_stby_bcd, _c_ulong(bcd))
                else:
                    return False
            else:
                if _ev_hz is not None:
                    _sm.send_event(_ev_hz, _c_ulong(hz))
                elif _ev_stby_hz is not None and _ev_swap is not None:
                    _sm.send_event(_ev_stby_hz, _c_ulong(hz))
                    _sm.send_event(_ev_swap, _c_ulong(0))
                elif _ev_set is not None:
                    _sm.send_event(_ev_set, _c_ulong(bcd))
                else:
                    return False
            print(f"[EINFUNK] COM1 {tgt.upper()} -> {norm} Hz={hz}", flush=True)
            return True
        except Exception as exc:  # noqa: BLE001
            logger.warning("set_com1_local fail: %s", exc)
            _disconnect()
            return False


def request_com1_via_bridge(
    freq: str | float,
    *,
    host: str = "127.0.0.1",
    port: int = 5006,
    target: TuneTarget = "active",
) -> bool:
    """UDP an Bridge: set_com1 / set_com1_stby."""
    norm = normalize_freq(freq)
    if not norm:
        return False
    tgt = "stby" if str(target).lower() in {"stby", "standby", "s"} else "active"
    cmd = "set_com1_stby" if tgt == "stby" else "set_com1"
    payload = {"cmd": cmd, "freq": norm, "target": tgt}
    data = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setblocking(False)
    try:
        sock.sendto(data, (host, int(port)))
        return True
    except OSError:
        return False
    finally:
        try:
            sock.close()
        except OSError:
            pass


def einfunk_com1(
    freq: str | float,
    *,
    bridge_host: str = "127.0.0.1",
    bridge_port: int = 5006,
    allow_local: bool = True,
    target: TuneTarget = "active",
) -> bool:
    """Frequenz → COM1 Active oder STBY (PC lokal + Bridge-UDP)."""
    local_ok = False
    if allow_local and sys.platform == "win32":
        local_ok = set_com1_local(freq, target=target)
    udp_ok = request_com1_via_bridge(
        freq, host=bridge_host, port=bridge_port, target=target
    )
    if udp_ok and not local_ok:
        print(
            f"[EINFUNK] COM1 {target.upper()} -> {normalize_freq(freq)} "
            f"(UDP {bridge_host}:{bridge_port})",
            flush=True,
        )
    return local_ok or udp_ok
