#!/usr/bin/env python3
"""
MSFS Bridge -> UDP :5005

  DOME + COM1 + komplettes OHP AIR COND / BLEED / PRESS
  (alle L:S_/I_/A_OH_PNEUMATIC_* aus fnx-aircraft-320)

  -> packs / pack_flow / xbleed / temps / switches / annun_sr
"""

from __future__ import annotations

import json
import os
import socket
import sys
import time
from pathlib import Path
from typing import Any, Optional

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass

# Projektroot fuer modules.*
_ROOT = Path(__file__).resolve().parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from modules.air_cond_lvars import (  # noqa: E402
    PACK_FLOW,
    PACK_FLOW_LABELS,
    TEMP_LVARS,
    XBLEED,
    XBLEED_LABELS,
    all_subscribe_lvars,
    annun_mask_from_snap,
    switches_from_snap,
)

def _door_hosts() -> tuple[str, ...]:
    """UDP-Ziele: Env → sonst config.py (Pi + localhost), nie nur 127.0.0.1 vergessen."""
    raw = os.environ.get("DOOR_DISPLAY_HOSTS") or os.environ.get("DOOR_DISPLAY_HOST", "")
    if not (raw or "").strip():
        try:
            import config as _cfg

            hosts_cfg = getattr(_cfg, "DOOR_DISPLAY_HOSTS", None)
            if isinstance(hosts_cfg, (list, tuple)) and hosts_cfg:
                return tuple(str(h).strip() for h in hosts_cfg if str(h).strip())
            one = str(getattr(_cfg, "DOOR_DISPLAY_HOST", "") or "").strip()
            if one:
                return (one,)
            pi = str(getattr(_cfg, "PI_DASHBOARD_IP", "") or "").strip()
            if pi:
                return (pi, "127.0.0.1")
        except Exception:  # noqa: BLE001
            pass
        raw = "127.0.0.1"
    hosts = tuple(h.strip() for h in raw.split(",") if h.strip())
    return hosts or ("127.0.0.1",)


DOOR_HOSTS = _door_hosts()
DOOR_HOST = DOOR_HOSTS[0]
DOOR_PORT = int(os.environ.get("DOOR_DISPLAY_PORT", "5005"))
BRIDGE_CMD_BIND = os.environ.get("BRIDGE_CMD_BIND", "0.0.0.0")
POLL_S = float(os.environ.get("DOOR_LVAR_POLL_S", "0.1"))
DEBOUNCE_ON_S = float(os.environ.get("DOOR_DOME_DEBOUNCE_S", "0.25"))
DEBOUNCE_OFF_S = float(os.environ.get("DOOR_DOME_DEBOUNCE_OFF_S", "0.55"))
# Nach Pi-Neustart: Status periodisch erneut senden (nicht nur bei Änderung)
HEARTBEAT_S = float(os.environ.get("DOOR_UDP_HEARTBEAT_S", "5.0"))
PED_SOFTWARE = Path(
    os.environ.get("PED_SOFTWARE", r"C:\Users\skytycoon\Desktop\ped software")
)

PRIMARY_LVAR = "L:S_OH_INT_LT_DOME"
PACK1 = "L:S_OH_PNEUMATIC_PACK_1"
PACK2 = "L:S_OH_PNEUMATIC_PACK_2"
PACK1_OFF_LT = "L:I_OH_PNEUMATIC_PACK_1_L"
PACK2_OFF_LT = "L:I_OH_PNEUMATIC_PACK_2_L"
BAT1 = "L:S_OH_ELEC_BAT1"
BAT2 = "L:S_OH_ELEC_BAT2"
AIR_CKPT = TEMP_LVARS["air_cond_ckpt"]
AIR_FWD = TEMP_LVARS["air_cond_fwd"]
AIR_AFT = TEMP_LVARS["air_cond_aft"]
COM1_RPN = "(A:COM TRANSMIT FREQUENCY:1, Megahertz)"
COM1_RPN_ALT = "(A:COM ACTIVE FREQUENCY:1, MHz)"
COM1_STBY_RPN = "(A:COM STANDBY FREQUENCY:1, MHz)"

AIR_COND_EPS = float(os.environ.get("DOOR_AIR_COND_EPS", "0.02"))

WASM_VARS = (
    PRIMARY_LVAR,
    BAT1,
    BAT2,
    *all_subscribe_lvars(),
    COM1_RPN,
    COM1_RPN_ALT,
    COM1_STBY_RPN,
)


def safe_print(msg: str) -> None:
    try:
        print(msg, flush=True)
    except UnicodeEncodeError:
        print(msg.encode("ascii", errors="replace").decode("ascii"), flush=True)


def send_udp(payload: dict) -> None:
    """UDP an alle Door-Displays (Pi + lokale PC-GUI)."""
    data = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setblocking(False)
    try:
        for host in DOOR_HOSTS:
            try:
                sock.sendto(data, (host, DOOR_PORT))
            except OSError as exc:
                safe_print(f"[BRIDGE] UDP Fehler {host}:{DOOR_PORT}: {exc}")
    finally:
        try:
            sock.close()
        except OSError:
            pass


def send_dome_udp(dome_lt: int, lvar: str, raw: float) -> None:
    dome_lt = max(0, min(2, int(dome_lt)))
    send_udp(
        {
            "dome_lt": dome_lt,
            "int_lt": dome_lt,
            "lvar": lvar,
            "value": dome_lt,
            "raw": raw,
            "status": {0: "DOME_OFF", 1: "FLIGHT_IN_PROGRESS", 2: "BOARDING"}[dome_lt],
            "reason": {0: "DOME_OFF", 1: "DOME_DIM", 2: "DOME_BRT"}[dome_lt],
        }
    )
    safe_print(f"[SIMVAR EVENT] Dome Light Status: {dome_lt} -> UDP ({lvar})")


def send_packs_udp(pack1_on: bool, pack2_on: bool) -> None:
    payload = {
        "pack1_on": bool(pack1_on),
        "pack2_on": bool(pack2_on),
        "packs_on": bool(pack1_on or pack2_on),
    }
    send_udp(payload)
    safe_print(
        f"[SIMVAR EVENT] PACK1={'ON' if pack1_on else 'OFF'} "
        f"PACK2={'ON' if pack2_on else 'OFF'} -> UDP"
    )


def normalize_pack_flow(v: float) -> int:
    """0=LO, 1=NORM, 2=HI (Fenix S_OH_PNEUMATIC_PACK_FLOW)."""
    return max(0, min(2, int(round(float(v)))))


def send_pack_flow_udp(flow: int) -> None:
    flow = normalize_pack_flow(flow)
    label = PACK_FLOW_LABELS.get(flow, "NORM")
    send_udp({"pack_flow": flow, "pack_flow_label": label})
    safe_print(f"[SIMVAR EVENT] PACK FLOW {label} ({flow}) -> UDP")


def normalize_xbleed(v: float) -> int:
    return max(0, min(2, int(round(float(v)))))


def send_xbleed_udp(pos: int) -> None:
    pos = normalize_xbleed(pos)
    label = XBLEED_LABELS.get(pos, "AUTO")
    send_udp({"xbleed": pos, "xbleed_label": label})
    safe_print(f"[SIMVAR EVENT] XBLEED {label} ({pos}) -> UDP")


def clamp01(v: float) -> float:
    return max(0.0, min(1.0, float(v)))


def normalize_air_temp(v: float) -> float:
    """A_OH_PNEUMATIC_*_TEMP: 0..1, °C 18..30, oder 0..300."""
    x = float(v)
    if x > 40.0:
        return clamp01(x / 300.0)
    if x > 1.5:
        return clamp01((x - 18.0) / 12.0)
    return clamp01(x)


def send_air_cond_udp(ckpt: float, fwd: float, aft: float) -> None:
    payload = {
        "air_cond_ckpt": round(ckpt, 3),
        "air_cond_fwd": round(fwd, 3),
        "air_cond_aft": round(aft, 3),
    }
    send_udp(payload)
    safe_print(
        f"[SIMVAR EVENT] AIR COND CKPT={payload['air_cond_ckpt']:.2f} "
        f"FWD={payload['air_cond_fwd']:.2f} AFT={payload['air_cond_aft']:.2f} -> UDP"
    )


def send_air_cond_panel_udp(payload: dict[str, Any]) -> None:
    """Komplettes Panel-Snapshot inkl. Annun-SR fuer Pico-Firmware."""
    body = {"air_cond_panel": True, **payload}
    send_udp(body)
    safe_print(
        f"[SIMVAR EVENT] AIR COND PANEL "
        f"flow={body.get('pack_flow_label')} "
        f"xbleed={body.get('xbleed_label')} "
        f"sr={body.get('annun_sr')} -> UDP"
    )


def send_com1_udp(
    freq: Optional[str] = None,
    stby: Optional[str] = None,
) -> None:
    """Active und/oder STBY an Door-GUI."""
    payload: dict[str, Any] = {}
    if freq is not None:
        payload["com1"] = freq
        payload["com1_active"] = freq
    if stby is not None:
        payload["com1_stby"] = stby
    if payload:
        send_udp(payload)


def send_camera_locked_udp(locked: bool, camera_id: int = 0) -> None:
    send_udp(
        {
            "camera_locked": bool(locked),
            "camera_id": int(camera_id),
        }
    )


CAMERA_LOCK_ID = int(os.environ.get("CAMERA_LOCK_ID", "0"))
CAMERA_LOCK_CMD_PORT = int(
    os.environ.get(
        "BRIDGE_CMD_PORT",
        os.environ.get("CAMERA_LOCK_CMD_PORT", "5006"),
    )
)
CAMERA_LOCK_REAPPLY_S = float(os.environ.get("CAMERA_LOCK_REAPPLY_S", "8.0"))
CAMERA_LOCK_ENABLED = os.environ.get("HOME_COCKPIT_CAMERA_LOCK", "1").strip().lower() not in (
    "0",
    "false",
    "no",
    "off",
)


class CameraLocker:
    """
    Sekundäre Sicht entkoppeln: VIEW_LINKING_SET=0 (Views nicht mitführen).

    Optional VIEW_CAMERA_SELECT_START mit camera_id (Custom Camera Index).
    Hinweis: SimConnect steuert die aktive/shared View-Kette — echtes
    per-HWND-Lock gibt MSFS nicht; Unlink + Custom Camera ist der praktikable Weg.
    """

    def __init__(self, camera_id: int = 0) -> None:
        self.camera_id = int(camera_id)
        self.sm = None
        self.ok = False
        self.locked = False
        self._ev_link = None
        self._ev_cam = None
        self._ev_toggle = None

    def connect(self) -> bool:
        try:
            from ctypes import c_ulong

            from SimConnect import SimConnect  # type: ignore
        except ImportError:
            safe_print("[CAMERA] SimConnect-Paket fehlt")
            return False
        try:
            self.sm = SimConnect()
            self._ev_link = self.sm.map_to_sim_event(b"VIEW_LINKING_SET")
            self._ev_cam = self.sm.map_to_sim_event(b"VIEW_CAMERA_SELECT_START")
            self._ev_toggle = self.sm.map_to_sim_event(b"VIEW_LINKING_TOGGLE")
            self._c_ulong = c_ulong
            self.ok = True
            safe_print(
                f"[CAMERA] SimConnect ready — lock camera_id={self.camera_id}"
            )
            return True
        except Exception as exc:  # noqa: BLE001
            safe_print(f"[CAMERA] connect fail: {exc}")
            self.disconnect()
            return False

    def lock_secondary_camera_view(self, camera_id: Optional[int] = None) -> bool:
        """VIEW_LINKING aus + Custom-Camera wählen; UDP camera_locked."""
        if not self.ok or self.sm is None:
            return False
        cid = self.camera_id if camera_id is None else int(camera_id)
        self.camera_id = cid
        try:
            # 0 = Views nicht verlinken (Pilot-Pan folgt nicht in allen Fenstern)
            if self._ev_link is not None:
                self.sm.send_event(self._ev_link, self._c_ulong(0))
            # Custom / numbered camera (MSFS Camera Select)
            if self._ev_cam is not None and cid >= 0:
                self.sm.send_event(self._ev_cam, self._c_ulong(cid))
            self.locked = True
            send_camera_locked_udp(True, cid)
            safe_print(f"[CAMERA] locked camera_id={cid} (VIEW_LINKING_SET=0)")
            return True
        except Exception as exc:  # noqa: BLE001
            safe_print(f"[CAMERA] lock fail: {exc}")
            self.locked = False
            send_camera_locked_udp(False, cid)
            return False

    def disconnect(self) -> None:
        self.ok = False
        self.locked = False
        self._ev_link = None
        self._ev_cam = None
        self._ev_toggle = None
        sm = self.sm
        self.sm = None
        if sm is not None:
            try:
                sm.exit()
            except Exception:  # noqa: BLE001
                pass


class Com1Tuner:
    """COM1 Active per SimConnect setzen (EINFUNK)."""

    def __init__(self) -> None:
        self.sm = None
        self.ok = False
        self._c_ulong = None
        self._ev_hz = None
        self._ev_stby_hz = None
        self._ev_stby_bcd = None
        self._ev_swap = None
        self._ev_set = None

    def connect(self) -> bool:
        try:
            from ctypes import c_ulong

            from SimConnect import SimConnect  # type: ignore
        except ImportError:
            return False
        try:
            self.sm = SimConnect()
            self._c_ulong = c_ulong
            self._ev_hz = self.sm.map_to_sim_event(b"COM_RADIO_SET_HZ")
            self._ev_stby_hz = self.sm.map_to_sim_event(b"COM_STBY_RADIO_SET_HZ")
            self._ev_stby_bcd = self.sm.map_to_sim_event(b"COM_STBY_RADIO_SET")
            self._ev_swap = self.sm.map_to_sim_event(b"COM_STBY_RADIO_SWAP")
            self._ev_set = self.sm.map_to_sim_event(b"COM_RADIO_SET")
            self.ok = True
            safe_print("[COM1] SimConnect tuner ready (ACTIVE_HZ + STBY_HZ)")
            return True
        except Exception as exc:  # noqa: BLE001
            safe_print(f"[COM1] connect fail: {exc}")
            self.disconnect()
            return False

    @staticmethod
    def _mhz_to_bcd(mhz: float) -> int:
        khz = int(round(float(mhz) * 1000.0))
        s = f"{khz:06d}"[-6:]
        bcd = 0
        for ch in s:
            bcd = (bcd << 4) | int(ch)
        return bcd << 8

    def set_com1(
        self, freq: str | float, *, target: str = "active"
    ) -> bool:
        try:
            raw = float(str(freq).replace(",", ".").strip())
            mhz_s = normalize_com_mhz(raw)
        except (TypeError, ValueError):
            mhz_s = None
        if mhz_s is None:
            safe_print(f"[COM1] ungültige Frequenz: {freq!r}")
            return False
        if not self.ok or self.sm is None:
            if not self.connect():
                return False
        assert self.sm is not None and self._c_ulong is not None
        mhz = float(mhz_s)
        tgt = "stby" if str(target).lower() in {"stby", "standby", "s"} else "active"
        try:
            hz = int(round(mhz * 1_000_000))
            bcd = self._mhz_to_bcd(mhz)
            if tgt == "stby":
                if self._ev_stby_hz is not None:
                    self.sm.send_event(self._ev_stby_hz, self._c_ulong(hz))
                elif self._ev_stby_bcd is not None:
                    self.sm.send_event(self._ev_stby_bcd, self._c_ulong(bcd))
                else:
                    return False
                send_com1_udp(stby=mhz_s)
            else:
                if self._ev_hz is not None:
                    self.sm.send_event(self._ev_hz, self._c_ulong(hz))
                elif self._ev_stby_hz is not None and self._ev_swap is not None:
                    self.sm.send_event(self._ev_stby_hz, self._c_ulong(hz))
                    self.sm.send_event(self._ev_swap, self._c_ulong(0))
                elif self._ev_set is not None:
                    self.sm.send_event(self._ev_set, self._c_ulong(bcd))
                else:
                    return False
                send_com1_udp(freq=mhz_s)
            safe_print(f"[COM1] EINFUNK {tgt.upper()} -> {mhz_s} Hz={hz}")
            return True
        except Exception as exc:  # noqa: BLE001
            safe_print(f"[COM1] set fail: {exc}")
            self.disconnect()
            return False

    def disconnect(self) -> None:
        self.ok = False
        self._ev_hz = self._ev_stby_hz = self._ev_stby_bcd = None
        self._ev_swap = self._ev_set = None
        sm = self.sm
        self.sm = None
        if sm is not None:
            try:
                sm.exit()
            except Exception:  # noqa: BLE001
                pass


def _poll_bridge_cmd(sock: Optional[socket.socket]) -> Optional[dict]:
    """Nicht-blockierend: lock_camera / set_com1."""
    if sock is None:
        return None
    try:
        data, _addr = sock.recvfrom(2048)
    except BlockingIOError:
        return None
    except OSError:
        return None
    try:
        payload = json.loads(data.decode("utf-8", errors="replace"))
    except (UnicodeError, json.JSONDecodeError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def _open_bridge_cmd_socket(port: int) -> Optional[socket.socket]:
    bind_host = BRIDGE_CMD_BIND or "0.0.0.0"
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((bind_host, int(port)))
        sock.setblocking(False)
        safe_print(f"[BRIDGE] CMD-UDP lauscht {bind_host}:{port} (EINFUNK/Kamera)")
        return sock
    except OSError as exc:
        safe_print(f"[BRIDGE] CMD-UDP Bind fehlgeschlagen: {exc}")
        return None


def poll_key() -> Optional[int]:
    try:
        import msvcrt

        while msvcrt.kbhit():
            ch = msvcrt.getch()
            if ch in (b"0", b"1", b"2"):
                return int(ch.decode("ascii"))
    except ImportError:
        pass
    return None


def normalize_dome(v: float) -> int:
    return max(0, min(2, int(round(float(v)))))


def normalize_com_mhz(v: float) -> Optional[str]:
    mhz = float(v)
    if mhz > 1000:
        mhz /= 1_000_000.0
    if not (108.0 <= mhz <= 137.0):
        return None
    return f"{mhz:.3f}"


def fmt_val(v: Optional[float]) -> str:
    if v is None:
        return "n/a"
    if abs(v - round(v)) < 1e-6:
        return str(int(round(v)))
    return f"{v:.3f}"


class WasmBridgeReader:
    def __init__(self) -> None:
        self.client = None
        self.values: dict[int, float] = {}
        self.name_by_sid: dict[int, str] = {}
        self.ok = False
        self.status = "AUS"

    def connect(self) -> bool:
        safe_print("[WASM] DOME + FULL AIR COND/BLEED/PRESS + COM1 via MobiFlight...")
        if not PED_SOFTWARE.is_dir():
            self.status = f"FEHLER (ped software fehlt: {PED_SOFTWARE})"
            safe_print(f"[WASM] {self.status}")
            return False
        ped = str(PED_SOFTWARE.resolve())
        if ped not in sys.path:
            sys.path.insert(0, ped)
        try:
            from wasm_interface import (  # type: ignore
                WasmClientInterface,
                default_simconnect_dll_path,
            )
        except ImportError as exc:
            self.status = f"FEHLER (wasm_interface: {exc})"
            safe_print(f"[WASM] {self.status}")
            return False
        dll = default_simconnect_dll_path()
        if not dll:
            self.status = "FEHLER (SimConnect.dll fehlt)"
            safe_print(f"[WASM] {self.status}")
            return False
        try:
            client = WasmClientInterface(dll, client_name=b"FDC_DOOR_BRIDGE")
            client.add_value_handler(self._on_value)
            if not client.connect(timeout_s=15.0):
                self.status = "FEHLER (kein MF.Pong)"
                safe_print(f"[WASM] {self.status}")
                try:
                    client.disconnect()
                except Exception:  # noqa: BLE001
                    pass
                return False
            self.client = client
            for name in WASM_VARS:
                try:
                    sid = client.subscribe_lvar(name, live=True)
                except Exception as exc:  # noqa: BLE001
                    safe_print(f"[WASM] subscribe {name}: {exc}")
                    continue
                if sid is None or sid < 0:
                    safe_print(f"[WASM] subscribe fail: {name}")
                    continue
                self.name_by_sid[int(sid)] = name
                safe_print(f"[WASM] live: {name}")
            self.ok = bool(self.name_by_sid)
            self.status = "OK" if self.ok else "FEHLER (keine Subs)"
            safe_print(f"[WASM] Status: {self.status}")
            return self.ok
        except Exception as exc:  # noqa: BLE001
            self.status = f"FEHLER ({exc})"
            safe_print(f"[WASM] {self.status}")
            return False

    def _on_value(self, sub_id: int, val: float) -> None:
        self.values[int(sub_id)] = float(val)

    def snapshot(self) -> dict[str, Optional[float]]:
        out: dict[str, Optional[float]] = {n: None for n in WASM_VARS}
        for sid, name in self.name_by_sid.items():
            if sid in self.values:
                out[name] = self.values[sid]
        return out

    def read_dome(self) -> Optional[tuple[int, str, float]]:
        snap = self.snapshot()
        raw = snap.get(PRIMARY_LVAR)
        if raw is None:
            return None
        return normalize_dome(raw), PRIMARY_LVAR, float(raw)

    def _aircraft_powered(self, snap: dict[str, Optional[float]]) -> bool:
        bat1, bat2 = snap.get(BAT1), snap.get(BAT2)
        if bat1 is not None or bat2 is not None:
            return (bat1 or 0) > 0.5 or (bat2 or 0) > 0.5
        dome = snap.get(PRIMARY_LVAR)
        return dome is not None and float(dome) > 0.5

    def _first_val(
        self, snap: dict[str, Optional[float]], *names: str
    ) -> Optional[float]:
        for n in names:
            v = snap.get(n)
            if v is not None:
                return float(v)
        return None

    def read_packs(self) -> Optional[tuple[bool, bool]]:
        """
        (pack1_on, pack2_on)

        Primaer mit Strom: OFF-Licht I_OH_PNEUMATIC_PACK_x_L
          Licht AUS (0) => Pack ON, Licht AN (1) => Pack OFF
        Fallback: Switch S_OH_PNEUMATIC_PACK_x (1 = ON)
        """
        snap = self.snapshot()
        off1 = self._first_val(snap, PACK1_OFF_LT)
        off2 = self._first_val(snap, PACK2_OFF_LT)
        s1 = self._first_val(snap, PACK1)
        s2 = self._first_val(snap, PACK2)

        if off1 is None and off2 is None and s1 is None and s2 is None:
            return None

        if self._aircraft_powered(snap) and (off1 is not None or off2 is not None):
            p1 = (off1 < 0.5) if off1 is not None else bool(s1 and s1 > 0.5)
            p2 = (off2 < 0.5) if off2 is not None else bool(s2 and s2 > 0.5)
            return p1, p2

        return bool(s1 and s1 > 0.5), bool(s2 and s2 > 0.5)

    def read_pack_flow(self) -> Optional[int]:
        snap = self.snapshot()
        raw = self._first_val(snap, PACK_FLOW)
        if raw is None:
            return None
        return normalize_pack_flow(raw)

    def read_xbleed(self) -> Optional[int]:
        snap = self.snapshot()
        raw = self._first_val(snap, XBLEED)
        if raw is None:
            return None
        return normalize_xbleed(raw)

    def read_air_cond(self) -> Optional[tuple[float, float, float]]:
        snap = self.snapshot()
        ckpt = self._first_val(snap, AIR_CKPT)
        fwd = self._first_val(snap, AIR_FWD)
        aft = self._first_val(snap, AIR_AFT)
        if ckpt is None and fwd is None and aft is None:
            return None
        return (
            normalize_air_temp(ckpt if ckpt is not None else 0.5),
            normalize_air_temp(fwd if fwd is not None else 0.5),
            normalize_air_temp(aft if aft is not None else 0.5),
        )

    def read_air_cond_panel(self) -> Optional[dict[str, Any]]:
        """Komplettes AIR COND Panel fuer GUI + Pico Annunciators."""
        snap = self.snapshot()
        packs = self.read_packs()
        flow = self.read_pack_flow()
        xbleed = self.read_xbleed()
        air = self.read_air_cond()
        if packs is None and flow is None and air is None:
            return None

        mask, annun = annun_mask_from_snap(snap)
        switches = switches_from_snap(snap)
        temps: dict[str, float] = {}
        for key, lvar in TEMP_LVARS.items():
            raw = snap.get(lvar)
            if raw is not None:
                temps[key] = round(normalize_air_temp(float(raw)), 3)

        p1 = packs[0] if packs else bool(switches.get("PACK1"))
        p2 = packs[1] if packs else bool(switches.get("PACK2"))
        flow_i = flow if flow is not None else 1
        xb_i = xbleed if xbleed is not None else 1

        return {
            "pack1_on": p1,
            "pack2_on": p2,
            "packs_on": p1 or p2,
            "pack_flow": flow_i,
            "pack_flow_label": PACK_FLOW_LABELS.get(flow_i, "NORM"),
            "xbleed": xb_i,
            "xbleed_label": XBLEED_LABELS.get(xb_i, "AUTO"),
            "air_cond_ckpt": temps.get("air_cond_ckpt"),
            "air_cond_fwd": temps.get("air_cond_fwd"),
            "air_cond_aft": temps.get("air_cond_aft"),
            "cargo_aft_temp": temps.get("cargo_aft_temp"),
            "ldg_elev": temps.get("ldg_elev"),
            "switches": switches,
            "annun": annun,
            "annun_sr": mask,
        }

    def read_com1(self) -> Optional[str]:
        snap = self.snapshot()
        for key in (COM1_RPN, COM1_RPN_ALT):
            raw = snap.get(key)
            if raw is None:
                continue
            return normalize_com_mhz(float(raw))
        return None

    def read_com1_stby(self) -> Optional[str]:
        snap = self.snapshot()
        raw = snap.get(COM1_STBY_RPN)
        if raw is None:
            return None
        try:
            return normalize_com_mhz(float(raw))
        except (TypeError, ValueError):
            return None

    def disconnect(self) -> None:
        self.ok = False
        if self.client is not None:
            try:
                self.client.disconnect()
            except Exception:  # noqa: BLE001
                pass
        self.client = None
        self.values.clear()
        self.name_by_sid.clear()
        self.status = "AUS"


class NativeCom1Reader:
    """Fallback COM1 Active+STBY ueber Python-SimConnect AircraftRequests."""

    def __init__(self) -> None:
        self.sm = None
        self.aq = None
        self.ok = False

    def connect(self) -> bool:
        try:
            from SimConnect import AircraftRequests, SimConnect  # type: ignore
        except ImportError:
            return False
        try:
            self.sm = SimConnect()
            self.aq = AircraftRequests(self.sm, _time=0)
            self.ok = True
            safe_print(
                "[SIMCONNECT] COM1 native ready "
                "(COM_ACTIVE_FREQUENCY:1 + STANDBY)"
            )
            return True
        except Exception as exc:  # noqa: BLE001
            safe_print(f"[SIMCONNECT] COM1 connect fail: {exc}")
            self.ok = False
            return False

    def _read_named(self, name: str) -> Optional[str]:
        if not self.ok or self.aq is None:
            return None
        try:
            req = self.aq.find(name)
            if req is None:
                return None
            val = req.value
            if val is None:
                return None
            return normalize_com_mhz(float(val))
        except Exception:  # noqa: BLE001
            return None

    def read_com1(self) -> Optional[str]:
        return self._read_named("COM_ACTIVE_FREQUENCY:1")

    def read_com1_stby(self) -> Optional[str]:
        return self._read_named("COM_STANDBY_FREQUENCY:1")

    def disconnect(self) -> None:
        self.ok = False
        sm = self.sm
        self.sm = None
        self.aq = None
        if sm is not None:
            try:
                sm.exit()
            except Exception:  # noqa: BLE001
                pass


def _air_changed(
    cur: tuple[float, float, float],
    last: Optional[tuple[float, float, float]],
    eps: float,
) -> bool:
    if last is None:
        return True
    return any(abs(a - b) >= eps for a, b in zip(cur, last))


def _panel_sig(panel: dict[str, Any]) -> tuple[Any, ...]:
    return (
        panel.get("pack1_on"),
        panel.get("pack2_on"),
        panel.get("pack_flow"),
        panel.get("xbleed"),
        panel.get("air_cond_ckpt"),
        panel.get("air_cond_fwd"),
        panel.get("air_cond_aft"),
        panel.get("cargo_aft_temp"),
        panel.get("ldg_elev"),
        panel.get("annun_sr"),
        tuple(sorted((panel.get("switches") or {}).items())),
    )


def main() -> int:
    safe_print("[BRIDGE] DOME + FULL AIR COND/BLEED/PRESS + COM1 -> UDP")
    safe_print(
        f"[BRIDGE] Ziele :{DOOR_PORT} → {', '.join(DOOR_HOSTS)}"
    )
    if CAMERA_LOCK_ENABLED:
        safe_print(
            f"[BRIDGE] Camera-Lock aktiv (id={CAMERA_LOCK_ID}, "
            f"reapply={CAMERA_LOCK_REAPPLY_S}s)"
        )

    wasm = WasmBridgeReader()
    native = NativeCom1Reader()
    com1_tuner = Com1Tuner()
    camera = CameraLocker(CAMERA_LOCK_ID) if CAMERA_LOCK_ENABLED else None
    cmd_sock = _open_bridge_cmd_socket(CAMERA_LOCK_CMD_PORT)
    last_dome: Optional[int] = None
    pending_dome: Optional[int] = None
    pending_since = 0.0
    pending_meta: tuple[str, float] = (PRIMARY_LVAR, 0.0)
    last_packs: Optional[tuple[bool, bool]] = None
    last_pack_flow: Optional[int] = None
    last_xbleed: Optional[int] = None
    last_air: Optional[tuple[float, float, float]] = None
    last_panel_sig: Optional[tuple[Any, ...]] = None
    last_com1: Optional[str] = None
    last_com1_stby: Optional[str] = None
    last_retry = 0.0
    last_cam_lock = 0.0
    last_heartbeat = 0.0
    diagnosed = False
    diagnose_at = 0.0

    def _heartbeat_udp() -> None:
        """Pi nach Reboot bekommt sonst nie COM1/DOME, solange Werte unverändert bleiben."""
        if last_dome is not None:
            send_dome_udp(last_dome, PRIMARY_LVAR, float(last_dome))
        if last_packs is not None:
            send_packs_udp(last_packs[0], last_packs[1])
        if last_com1 is not None or last_com1_stby is not None:
            send_com1_udp(freq=last_com1, stby=last_com1_stby)

    try:
        while True:
            now = time.monotonic()
            k = poll_key()
            if k is not None:
                send_dome_udp(k, "KEYBOARD", float(k))
                last_dome = k
                pending_dome = None

            cmd = _poll_bridge_cmd(cmd_sock)
            if cmd is not None:
                cname = str(cmd.get("cmd") or "").strip().lower()
                if cname in (
                    "set_com1",
                    "einfunk",
                    "tune_com1",
                    "set_com1_stby",
                    "set_com1_active",
                ):
                    freq = cmd.get("freq") or cmd.get("frequency") or cmd.get("com1")
                    tgt = str(cmd.get("target") or "active").lower()
                    if cname == "set_com1_stby":
                        tgt = "stby"
                    elif cname == "set_com1_active":
                        tgt = "active"
                    if freq is not None:
                        com1_tuner.set_com1(freq, target=tgt)
                elif camera is not None and cname in (
                    "lock_camera",
                    "camera_reset",
                    "reset",
                ):
                    if "camera_id" in cmd:
                        try:
                            camera.camera_id = int(cmd["camera_id"])
                        except (TypeError, ValueError):
                            pass
                    if not camera.ok:
                        camera.connect()
                    if camera.ok:
                        camera.lock_secondary_camera_view()
                        last_cam_lock = now

            need_retry = (
                not wasm.ok
                or not native.ok
                or not com1_tuner.ok
                or (camera is not None and not camera.ok)
            )
            if need_retry and (now - last_retry) >= 5.0:
                last_retry = now
                if not wasm.ok:
                    try:
                        wasm.connect()
                    except Exception as exc:  # noqa: BLE001
                        safe_print(f"[WASM] Exception: {exc}")
                        wasm.disconnect()
                if not native.ok:
                    try:
                        native.connect()
                    except Exception:  # noqa: BLE001
                        native.disconnect()
                if not com1_tuner.ok:
                    try:
                        com1_tuner.connect()
                    except Exception:  # noqa: BLE001
                        com1_tuner.disconnect()
                if camera is not None and not camera.ok:
                    try:
                        camera.connect()
                    except Exception:  # noqa: BLE001
                        camera.disconnect()
                if wasm.ok and not diagnosed:
                    diagnose_at = now + 1.0

            if camera is not None and camera.ok:
                if (not camera.locked) or (now - last_cam_lock) >= CAMERA_LOCK_REAPPLY_S:
                    if camera.lock_secondary_camera_view():
                        last_cam_lock = now

            if wasm.ok:
                snap = wasm.snapshot()
                if not diagnosed and diagnose_at > 0 and now >= diagnose_at:
                    safe_print("=" * 60)
                    safe_print("[DIAGNOSE] Bridge Snapshot")
                    for name in WASM_VARS:
                        safe_print(f"[DIAGNOSE] {name} = {fmt_val(snap.get(name))}")
                    safe_print("=" * 60)
                    diagnosed = True

                hit = wasm.read_dome()
                if hit is not None:
                    mapped, src, raw = hit
                    need = DEBOUNCE_OFF_S if mapped == 0 else DEBOUNCE_ON_S
                    if mapped != last_dome:
                        if pending_dome != mapped:
                            pending_dome = mapped
                            pending_since = now
                            pending_meta = (src, raw)
                        elif (now - pending_since) >= need:
                            last_dome = mapped
                            send_dome_udp(mapped, pending_meta[0], pending_meta[1])
                            pending_dome = None
                    else:
                        pending_dome = None

                packs = wasm.read_packs()
                if packs is not None and packs != last_packs:
                    last_packs = packs
                    send_packs_udp(packs[0], packs[1])

                flow = wasm.read_pack_flow()
                if flow is not None and flow != last_pack_flow:
                    last_pack_flow = flow
                    send_pack_flow_udp(flow)

                xb = wasm.read_xbleed()
                if xb is not None and xb != last_xbleed:
                    last_xbleed = xb
                    send_xbleed_udp(xb)

                air = wasm.read_air_cond()
                if air is not None and _air_changed(air, last_air, AIR_COND_EPS):
                    last_air = air
                    send_air_cond_udp(air[0], air[1], air[2])

                panel = wasm.read_air_cond_panel()
                if panel is not None:
                    sig = _panel_sig(panel)
                    if sig != last_panel_sig:
                        last_panel_sig = sig
                        send_air_cond_panel_udp(panel)

                com1 = wasm.read_com1()
                stby = wasm.read_com1_stby()
                if com1 is None:
                    com1 = native.read_com1()
                if stby is None:
                    stby = native.read_com1_stby()
                if (com1 is not None and com1 != last_com1) or (
                    stby is not None and stby != last_com1_stby
                ):
                    if com1 is not None:
                        last_com1 = com1
                    if stby is not None:
                        last_com1_stby = stby
                    send_com1_udp(freq=last_com1, stby=last_com1_stby)
            elif native.ok:
                com1 = native.read_com1()
                stby = native.read_com1_stby()
                if (com1 is not None and com1 != last_com1) or (
                    stby is not None and stby != last_com1_stby
                ):
                    if com1 is not None:
                        last_com1 = com1
                    if stby is not None:
                        last_com1_stby = stby
                    send_com1_udp(freq=last_com1, stby=last_com1_stby)

            if HEARTBEAT_S > 0 and (now - last_heartbeat) >= HEARTBEAT_S:
                if last_dome is not None or last_com1 is not None or last_packs is not None:
                    _heartbeat_udp()
                    last_heartbeat = now

            time.sleep(POLL_S)
    except KeyboardInterrupt:
        safe_print("[BRIDGE] Beendet.")
    finally:
        wasm.disconnect()
        native.disconnect()
        com1_tuner.disconnect()
        if camera is not None:
            camera.disconnect()
        if cmd_sock is not None:
            try:
                cmd_sock.close()
            except OSError:
                pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
