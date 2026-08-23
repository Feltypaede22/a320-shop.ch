from __future__ import annotations

import collections
import logging
import os
import struct
import threading
import time
from ctypes import POINTER, Structure, byref, c_byte, c_void_p, cast, sizeof
from ctypes.wintypes import DWORD, HANDLE
from pathlib import Path
from typing import Callable, Optional

try:
    from SimConnect.Attributes import SimConnectDll
    from SimConnect.Constants import SIMCONNECT_UNUSED
    from SimConnect.Enum import (
        SIMCONNECT_CLIENT_DATA_PERIOD,
        SIMCONNECT_CLIENT_DATA_REQUEST_FLAG,
        SIMCONNECT_RECV_CLIENT_DATA,
    )
except ImportError:
    # Fallback for alternate package layouts.
    from SimConnect import SimConnectDll  # type: ignore
    from SimConnect.Constants import SIMCONNECT_UNUSED  # type: ignore
    from SimConnect.Enum import (  # type: ignore
        SIMCONNECT_CLIENT_DATA_PERIOD,
        SIMCONNECT_CLIENT_DATA_REQUEST_FLAG,
        SIMCONNECT_RECV_CLIENT_DATA,
    )

_log = logging.getLogger(__name__)


_WASM_CMD_NAME = b"MobiFlight.Command"
_WASM_LVARS_NAME = b"MobiFlight.LVars"
_WASM_RSP_NAME = b"MobiFlight.Response"
# Eigenes MF-Client-Fenster (nicht MobiFlight.Command — das ist für MF-Desktop).
# Docs: nach MF.Clients.Add.<Name> → <Name>.Command / .LVars / .Response nutzen.
# Vier MF-Clients (PanelHubRmp/Acp/Tcas/Other) — je eigener Command-Buffer.
# LVar-Subscribe nur über PanelHubRmp.LVars; Writes pro Lane getrennt.
_WASM_BUF_SIZE = 1024
_WASM_LVARS_BUF_SIZE = 4096
_CDA_CMD_ID = 0x4D46_0001
_CDA_RSP_ID = 0x4D46_0002
_CDA_LVARS_ID = 0x4D46_0003
_CDA_CLIENT_CMD_ID = 0x4D46_0011
_CDA_CLIENT_RSP_ID = 0x4D46_0012
_CDA_CLIENT_LVARS_ID = 0x4D46_0013
_DEF_CMD = 1
_DEF_RSP = 2
_DEF_CLIENT_CMD = 11
_DEF_CLIENT_RSP = 12
_REQ_RSP = 100
_REQ_CLIENT_RSP = 101
# Mindestabstand pro Lane-Channel (~35 ms) — verhindert Buffer-Overwrite.
_MF_CMD_MIN_GAP_S = 0.035
try:
    from app.services.mf_lanes import (
        MF_LANE_CLIENT,
        MF_LANES,
        MF_LANE_MAX,
        MF_LVARS_CLIENT,
        MF_WRITE_CLIENT,
        all_write_client_names,
        infer_mf_lane,
        lane_client_name,
        normalize_lane,
        write_channels_label,
    )
except Exception:  # pragma: no cover - Standalone-Skript ohne app/
    MF_LANES = ("tcas", "rmp", "acp", "other")
    MF_LANE_MAX = {lane: 128 for lane in MF_LANES}
    MF_LANE_CLIENT = {
        "rmp": "PanelHubRmp",
        "acp": "PanelHubRmp",
        "tcas": "PanelHubRmp",
        "other": "PanelHubRmp",
    }
    MF_LVARS_CLIENT = "PanelHubRmp"
    MF_WRITE_CLIENT = "PanelHub"

    def normalize_lane(lane: str | None) -> str:
        key = (lane or "other").strip().lower()
        return key if key in MF_LANE_MAX else "other"

    def lane_client_name(lane: str | None) -> str:
        return MF_LANE_CLIENT.get(normalize_lane(lane), MF_LANE_CLIENT["other"])

    def all_write_client_names() -> tuple[str, ...]:
        return tuple(MF_LANE_CLIENT[lane] for lane in MF_LANES)

    def infer_mf_lane(text: str, *, explicit: str | None = None) -> str:
        return normalize_lane(explicit) if explicit else "other"

    def write_channels_label() -> str:
        return " | ".join(f"{MF_LANE_CLIENT[l]}.Command" for l in MF_LANES)

# Pro Lane: (cmd_cda, lvars_cda, rsp_cda, cmd_def, rsp_def, req_rsp)
_LANE_CDA_SPEC: dict[str, tuple[int, int, int, int, int, int]] = {
    "rmp": (0x4D46_0021, 0x4D46_0022, 0x4D46_0023, 21, 22, 121),
    "acp": (0x4D46_0031, 0x4D46_0032, 0x4D46_0033, 31, 32, 131),
    "tcas": (0x4D46_0041, 0x4D46_0042, 0x4D46_0043, 41, 42, 141),
    "other": (0x4D46_0051, 0x4D46_0052, 0x4D46_0053, 51, 52, 151),
}

# Ein MF-Command-Slot: Mindestabstand + __CMD__ (Pulse/++/--) vor Poti-set_lvar.
# Sonst „Sim >>>“ im Log, aber Fenix sieht nur noch Volume-Spam.
# WICHTIG: jede LVar-Subscription belegt 4 Byte (float) in der
# _WASM_LVARS_BUF_SIZE grossen ClientDataArea, an Offset (sub_id-1)*4 (siehe
# _register_lvar_request). Diese Kapazitaet war bisher NICHT ueberwacht --
# eine (sub_id-1)*4 >= _WASM_LVARS_BUF_SIZE Subscription wuerde stillschweigend
# AUSSERHALB der reservierten ClientDataArea schreiben/lesen und dabei je nach
# Sim-interner Speicherbelegung fremde Werte zurueckliefern (moeglicher
# Erklaerungsansatz fuer beobachtete "zwei Panels zeigen denselben Wert"-
# Symptome) oder sogar zum Absturz fuehren. subscribe_lvar() weigert sich
# jetzt, diese Grenze zu ueberschreiten, und loggt stattdessen einen Fehler.
_MAX_LVAR_SUBSCRIPTIONS = _WASM_LVARS_BUF_SIZE // 4

_LVAR_DEF_BASE = 1000
_PERIOD_VISUAL_FRAME = 2
_CREATE_DEFAULT = 0
_SET_DEFAULT = 0
_RECV_ID_CLIENT_DATA = 16
_RECV_ID_OPEN = 2
_RECV_OBJECT_DATA_HDR_SIZE = 40


_UNSET = object()
_simconnect_dll_path_cache: object = _UNSET


def default_simconnect_dll_path() -> str | None:
    """MSFS SimConnect.dll path candidates for MSFS2020 and MSFS2024.

    Ergebnis wird gecacht (Modul-Attribut) -- diese Funktion wird sonst bei
    jedem WASM-(Re-)Connect erneut aus dem WasmInterfaceConnect-Hintergrund-
    Thread heraus aufgerufen und wuerde dann wiederholt mehrere Path.is_file()-
    Dateisystemzugriffe von diesem Thread ausloesen, waehrend der Haupt-Thread
    parallel eigene Datei-/Port-Scans macht (pcb_manager). Einmaliges Caching
    entschaerft dieses Race zusaetzlich zum Warmup in module_warmup.py."""
    global _simconnect_dll_path_cache
    if _simconnect_dll_path_cache is not _UNSET:
        return _simconnect_dll_path_cache  # type: ignore[return-value]

    candidates: list[Path] = []
    # Das python-SimConnect-Paket (pip install SimConnect) bringt seine eigene
    # SimConnect.dll direkt im Paketordner mit -- die ist IMMER vorhanden,
    # sobald "import SimConnect" oben erfolgreich war, ganz unabhaengig davon,
    # ob das separate (ca. 1 GB grosse) MSFS-SDK installiert ist. Das war
    # bisher der haeufigste Grund fuer "SimConnect.dll nicht gefunden", obwohl
    # MSFS lief: die Kandidatenliste kannte nur SDK-/Store-/Steam-Pfade.
    try:
        import SimConnect as _simconnect_pkg

        _pkg_dll = Path(_simconnect_pkg.__file__).parent / "SimConnect.dll"
        candidates.append(_pkg_dll)
    except Exception:
        pass
    candidates += [
        Path(r"C:\MSFS 2024 SDK\SimConnect SDK\lib\SimConnect.dll"),
        Path(r"C:\MSFS SDK\SimConnect SDK\lib\SimConnect.dll"),
        Path(
            os.path.expandvars(
                r"%LOCALAPPDATA%\Packages\Microsoft.FlightSimulator_8wekyb3d8bbwe\LocalState\packages\microsoft-flight-simulator\SimConnect.dll"
            )
        ),
        Path(
            os.path.expandvars(
                r"%LOCALAPPDATA%\Packages\Microsoft.Limitless_8wekyb3d8bbwe\LocalState\packages\microsoft-limitless\SimConnect.dll"
            )
        ),
        Path(r"C:\Windows\System32\SimConnect.dll"),
        Path(r"C:\Program Files (x86)\Microsoft Games\Microsoft Flight Simulator 2024\SimConnect.dll"),
        Path(r"C:\Program Files (x86)\Steam\steamapps\common\Microsoft Flight Simulator\SimConnect.dll"),
    ]
    result: str | None = None
    for path in candidates:
        if path.is_file():
            result = str(path)
            break
    if result is None:
        env_path = os.environ.get("SIMCONNECT_DLL")
        if env_path and Path(env_path).is_file():
            result = env_path
    _simconnect_dll_path_cache = result
    return result


class _RecvHdr(Structure):
    _fields_ = [("dwSize", DWORD), ("dwVersion", DWORD), ("dwID", DWORD)]


class WasmClientInterface:
    """Low-latency Mobiflight WASM client using SimConnect ClientData push callbacks.

    This class mirrors the working callback and ClientData setup from the LED monitor
    reference so the main application can receive LVAR changes on-set instead of
    relying on a polling cache.
    """

    def __init__(self, dll_path: Optional[str], client_name: bytes = b"FDC_WASM_BRIDGE"):
        self._dll_path = dll_path
        self._client_name = client_name
        self._dll = None
        self._handle = None
        self._dispatch_cb = None
        self._cached_callback = None  # Keep callback alive across reconnects.
        self._dispatch_thread: Optional[threading.Thread] = None
        self._running = False
        self._connected = False
        self._pong_seen = False
        self._open_seen = False
        self._shared_handle = False  # True if using parent's SimConnect handle
        self._lock = threading.RLock()
        self._text_handlers: list[Callable[[str], None]] = []
        self._value_handlers: list[Callable[[int, float], None]] = []
        self._subscriptions: dict[int, str] = {}
        self._subscription_ids: dict[str, int] = {}
        # Pro Panel-Familie eigene Queue — Round-Robin in _pop_next_write.
        self._lane_queues: dict[str, collections.deque] = {
            lane: collections.deque() for lane in MF_LANES
        }
        self._lane_rr_index: int = 0
        self._queued_latest: dict[str, float] = {}
        self._queued_markers: set[str] = set()
        self._next_sub_id = 1
        self._lane_last_mf_cmd_at: dict[str, float] = {
            lane: 0.0 for lane in MF_LANES
        }
        self._last_mf_cmd_at: float = 0.0  # Legacy / Tests
        self._lane_cmd_cda: dict[str, int] = {}
        self._lane_cmd_def: dict[str, int] = {}
        self._lane_rsp_cda: dict[str, int] = {}
        self._lane_rsp_req: dict[str, int] = {}
        self._lane_lvars_cda: dict[str, int] = {}
        # Aktive ClientData-IDs (nach Promote = PanelHub.*, sonst MobiFlight.*).
        self._active_cmd_cda = _CDA_CMD_ID
        self._active_lvars_cda = _CDA_LVARS_ID
        self._active_rsp_cda = _CDA_RSP_ID
        self._active_cmd_def = _DEF_CMD
        self._mf_client_ready = False
        self._mf_clients_ready: set[str] = set()
        self._mf_pending_client = ""
        self._mf_lvars_client = ""

    @property
    def connected(self) -> bool:
        return bool(self._connected)

    def _log(self, msg: str) -> None:
        _log.info("%s", msg)

    def add_text_handler(self, handler: Callable[[str], None]) -> None:
        with self._lock:
            self._text_handlers.append(handler)

    def add_value_handler(self, handler: Callable[[int, float], None]) -> None:
        with self._lock:
            self._value_handlers.append(handler)

    def connect(self, timeout_s: float = 30.0, shared_dll=None, shared_handle=None) -> bool:
        """Connect to the WASM module via SimConnect ClientData.

        If shared_dll and shared_handle are provided (from a parent SimConnect
        connection), use them instead of opening a new connection.  This works
        around MSFS2024's limitation on multiple SimConnect connections per process.
        """
        if self._connected:
            return True

        if shared_dll is not None and shared_handle is not None:
            # Use the parent's existing SimConnect connection
            if not hasattr(shared_dll, "CallDispatch"):
                _log.error("Invalid shared SimConnect DLL object")
                return False
            if not hasattr(shared_handle, "value"):
                _log.error("Invalid shared SimConnect handle object")
                return False
            if getattr(shared_handle, "value", None) in (None, 0):
                _log.error("Shared SimConnect handle is null")
                return False
            self._log("Using shared SimConnect handle (MSFS2024 compat)")
            self._dll = shared_dll
            self._handle = shared_handle
            self._shared_handle = True
            self._pong_seen = True   # Assume parent already connected
            self._open_seen = True   # Parent already received OPEN
        else:
            if not self._dll_path:
                return False

            self._dll = SimConnectDll(self._dll_path)
            self._handle = HANDLE()
            hr = self._dll.Open(byref(self._handle), self._client_name, None, 0, 0, 0)
            hr_code = hr & 0xFFFFFFFF
            if hr_code:
                raise RuntimeError(f"SimConnect_Open failed hr=0x{hr_code:08X}")

        self._setup_client_data()
        self._dispatch_cb = self._make_dispatch_cb()

        if not self._shared_handle:
            try:
                self._send_cmd("MF.Ping")
                self._send_cmd("MF.DummyCmd")
                self._wait_for_pong(timeout_s=timeout_s)
            except RuntimeError as exc:
                _log.error("WASM connect failed: %s", exc)
                try:
                    if self._dll is not None and self._handle is not None:
                        self._dll.Close(self._handle)
                except Exception:
                    pass
                self._handle = None
                self._dll = None
                self._connected = False
                raise

        # Vier MF-Clients (je eigener Command-Buffer) + LVars auf PanelHubRmp.
        if not self._promote_all_lane_clients(timeout_s=min(12.0, timeout_s)):
            _log.warning(
                "MF.Clients.Add (4× PanelHub*) fehlgeschlagen — "
                "Fallback auf einzelnes „%s“.",
                MF_WRITE_CLIENT,
            )
            if not self._promote_to_named_client(
                MF_WRITE_CLIENT, timeout_s=min(8.0, timeout_s)
            ):
                _log.warning(
                    "MF.Clients.Add.%s ohne Finished — fallback MobiFlight.* "
                    "(Writes können von MobiFlight-Desktop geschluckt werden).",
                    MF_WRITE_CLIENT,
                )
        # Erster Befehl nach Map oft ignoriert — Dummy, dann Clear.
        self._send_cmd("MF.DummyCmd", lane="other")
        time.sleep(0.03)
        self._send_cmd("MF.DummyCmd", lane="other")
        self._send_cmd("MF.SimVars.Clear", lane="rmp")
        with self._lock:
            self._subscriptions.clear()
            self._subscription_ids.clear()
            self._next_sub_id = 1

        self._running = True
        self._dispatch_thread = threading.Thread(target=self._dispatch_loop, daemon=True, name="WasmClientDispatch")
        self._dispatch_thread.start()
        self._connected = True
        if self._lane_cmd_cda:
            self._log(f"WASM write-channels: {write_channels_label()}")
        elif self._mf_client_ready:
            self._log(f"WASM write-channel: {MF_WRITE_CLIENT}.Command (single)")
        else:
            self._log("WASM write-channel: MobiFlight.Command (fallback)")
        return True

    def disconnect(self) -> None:
        self._running = False
        thread = self._dispatch_thread
        if thread and thread.is_alive():
            thread.join(timeout=1.0)
        self._dispatch_thread = None
        if not self._shared_handle:
            try:
                if self._dll is not None and self._handle is not None:
                    self._dll.Close(self._handle)
            except Exception:
                pass
        self._dispatch_cb = None
        self._cached_callback = None
        self._handle = None
        self._dll = None
        self._connected = False
        self._pong_seen = False
        self._open_seen = False
        with self._lock:
            self._subscriptions.clear()
            self._subscription_ids.clear()
            for queue in self._lane_queues.values():
                queue.clear()
            self._lane_rr_index = 0
            self._queued_latest.clear()
            self._queued_markers.clear()
            self._next_sub_id = 1
            self._lane_last_mf_cmd_at = {lane: 0.0 for lane in MF_LANES}
            self._last_mf_cmd_at = 0.0
            self._lane_cmd_cda.clear()
            self._lane_cmd_def.clear()
            self._lane_rsp_cda.clear()
            self._lane_rsp_req.clear()
            self._lane_lvars_cda.clear()
            self._mf_clients_ready.clear()
            self._mf_client_ready = False
            self._mf_pending_client = ""
            self._mf_lvars_client = ""

    def subscribe_lvar(self, lvar_name: str, *, live: bool = False) -> int:
        normalized = self._normalize_lvar_name(lvar_name)
        with self._lock:
            existing = self._subscription_ids.get(normalized)
            if existing is not None:
                if live:
                    self._register_lvar_live_request(existing)
                return existing
            sub_id = self._next_sub_id
            if sub_id > _MAX_LVAR_SUBSCRIPTIONS:
                _log.error(
                    "LVar-Subscription abgelehnt (%s): Kapazitaet der "
                    "ClientDataArea erreicht (%d/%d Slots belegt) -- "
                    "wuerde ausserhalb des reservierten Speichers schreiben. "
                    "_WASM_LVARS_BUF_SIZE muss erhoeht werden.",
                    normalized,
                    sub_id - 1,
                    _MAX_LVAR_SUBSCRIPTIONS,
                )
                return -1
            self._next_sub_id += 1
            self._subscription_ids[normalized] = sub_id
            self._subscriptions[sub_id] = normalized
        offset = (sub_id - 1) * 4
        if "PED_RMP" in normalized.upper() or "PED-RMP" in normalized.upper():
            _log.info(
                "LVar-Subscription: %s -> sub_id=%d offset=%d (RMP-Diagnose)",
                normalized,
                sub_id,
                offset,
            )
        self._register_lvar_request(sub_id)
        if live:
            self._register_lvar_live_request(sub_id)
        add_target = normalized if normalized.startswith("(") else f"({normalized})"
        self._send_cmd(f"MF.SimVars.Add.{add_target}", lane="rmp")
        return sub_id

    def subscribe_lvars(self, names: list[str], *, live_names: set[str] | None = None) -> bool:
        if not self._connected or not names:
            return False
        live = live_names or set()
        for name in names:
            key = self._normalize_lvar_name(name)
            self.subscribe_lvar(name, live=key in live)
        return True

    def lvar_name_for_sub_id(self, sub_id: int) -> str | None:
        with self._lock:
            return self._subscriptions.get(sub_id)

    def set_lvar(
        self,
        lvar_name: str,
        value: float,
        *,
        coalesce: bool = False,
        lane: str | None = None,
    ) -> None:
        self.queue_set_lvar(lvar_name, value, coalesce=coalesce, lane=lane)
        # Coalesce (ACP-Potis): NICHT jedes Mal flushen — Dispatch drain't die Lane.
        if not coalesce:
            self.flush_write()

    def clear_subscriptions(self) -> None:
        with self._lock:
            self._subscriptions.clear()
            self._subscription_ids.clear()
            self._next_sub_id = 1
            self._send_cmd("MF.SimVars.Clear", lane="rmp")

    def _enqueue_lane(self, lane: str, item: tuple) -> None:
        key = normalize_lane(lane)
        queue = self._lane_queues[key]
        limit = int(MF_LANE_MAX.get(key, 128))
        while len(queue) >= limit:
            dropped = queue.popleft()
            if (
                isinstance(dropped, tuple)
                and len(dropped) == 2
                and dropped[0] == "__LATEST__"
            ):
                marker = str(dropped[1])
                self._queued_markers.discard(marker)
        queue.append(item)

    def queue_set_lvar(
        self,
        lvar_name: str,
        value: float,
        *,
        coalesce: bool = False,
        lane: str | None = None,
    ) -> None:
        normalized = self._normalize_lvar_name(lvar_name)
        numeric_value = float(value)
        lane_key = infer_mf_lane(normalized, explicit=lane)
        with self._lock:
            if coalesce:
                self._queued_latest[normalized] = numeric_value
                if normalized not in self._queued_markers:
                    self._queued_markers.add(normalized)
                    self._enqueue_lane(lane_key, ("__LATEST__", normalized))
                return
            self._enqueue_lane(lane_key, (normalized, numeric_value))

    def queue_mf_command(self, text: str, *, lane: str | None = None) -> None:
        command = (text or "").strip()
        if not command:
            return
        lane_key = infer_mf_lane(command, explicit=lane)
        with self._lock:
            self._enqueue_lane(lane_key, ("__CMD__", command))

    def flush_write(self, *, lane: str | None = None) -> bool:
        """MF-Command senden — bei geteiltem Command-CDA max. 1 Write/Tick (RR)."""
        if lane is not None:
            return self._flush_lane_write(normalize_lane(lane))
        with self._lock:
            cdas = {
                self._lane_cmd_cda.get(lane_key, self._active_cmd_cda)
                for lane_key in MF_LANES
            }
            shared_cda = len(cdas) <= 1
        if shared_cda:
            # Ein Buffer: mehrere SetClientData hintereinander würden sich löschen.
            return self._flush_rr_one_write()
        sent = False
        for lane_key in MF_LANES:
            if self._flush_lane_write(lane_key):
                sent = True
        return sent

    def _flush_rr_one_write(self) -> bool:
        """Eine Queue-Nachricht — Tasten und Potis im Wechsel (kein Poti-Starvation)."""
        with self._lock:
            now = time.monotonic()
            if (now - self._last_mf_cmd_at) < _MF_CMD_MIN_GAP_S:
                return False
            pending = None
            lane_used = "rmp"
            lane_count = len(MF_LANES)
            start = self._lane_rr_index % max(1, lane_count)
            prefer_cmd = bool(getattr(self, "_flush_prefer_cmd", True))
            self._flush_prefer_cmd = not prefer_cmd

            def _take_cmd(lane_key: str) -> Optional[tuple[str, float | str]]:
                queue = self._lane_queues.get(lane_key)
                if not queue:
                    return None
                for idx, item in enumerate(queue):
                    if (
                        isinstance(item, tuple)
                        and len(item) == 2
                        and item[0] == "__CMD__"
                    ):
                        del queue[idx]
                        return self._materialize_queue_item(item)
                return None

            def _take_pot(lane_key: str) -> Optional[tuple[str, float | str]]:
                # Poti/__LATEST__/set_lvar — kein __CMD__
                queue = self._lane_queues.get(lane_key)
                if not queue:
                    return None
                for idx, item in enumerate(queue):
                    if not (isinstance(item, tuple) and len(item) == 2):
                        continue
                    if item[0] == "__CMD__":
                        continue
                    del queue[idx]
                    return self._materialize_queue_item(item)
                return None

            phases = (
                (_take_cmd, _take_pot) if prefer_cmd else (_take_pot, _take_cmd)
            )
            for take in phases:
                if pending is not None:
                    break
                for offset in range(lane_count):
                    lane_key = MF_LANES[(start + offset) % lane_count]
                    got = take(lane_key)
                    if got is not None:
                        pending = got
                        lane_used = lane_key
                        self._lane_rr_index = (start + offset + 1) % lane_count
                        break
            if pending is None:
                return False
            kind, payload = pending
            try:
                if kind == "__CMD__":
                    self._send_cmd(str(payload), lane=lane_used)
                else:
                    lvar_name = str(kind)
                    value = float(payload)
                    encoded_value = (
                        str(int(value))
                        if float(value).is_integer()
                        else format(float(value), ".6g")
                    )
                    self._send_cmd(
                        f"MF.SimVars.Set.1 {encoded_value} (>{lvar_name})",
                        lane=lane_used,
                    )
                ts = time.monotonic()
                self._lane_last_mf_cmd_at[lane_used] = ts
                self._last_mf_cmd_at = ts
                return True
            except Exception:
                return False

    def _flush_lane_write(self, lane_key: str) -> bool:
        with self._lock:
            now = time.monotonic()
            # Geteilter CDA: globaler Gap, nicht pro Lane-Name.
            shared = len({
                self._lane_cmd_cda.get(l, self._active_cmd_cda) for l in MF_LANES
            }) <= 1
            last_at = self._last_mf_cmd_at if shared else self._lane_last_mf_cmd_at.get(
                lane_key, 0.0
            )
            if (now - last_at) < _MF_CMD_MIN_GAP_S:
                return False
            pending = None
            queue = self._lane_queues.get(lane_key)
            if queue:
                for idx, item in enumerate(queue):
                    if (
                        isinstance(item, tuple)
                        and len(item) == 2
                        and item[0] == "__CMD__"
                    ):
                        del queue[idx]
                        pending = self._materialize_queue_item(item)
                        break
            if pending is None:
                pending = self._pop_next_write_for_lane(lane_key)
            if pending is None:
                return False
            kind, payload = pending
            try:
                if kind == "__CMD__":
                    self._send_cmd(str(payload), lane=lane_key)
                else:
                    lvar_name = str(kind)
                    value = float(payload)
                    encoded_value = (
                        str(int(value))
                        if float(value).is_integer()
                        else format(float(value), ".6g")
                    )
                    self._send_cmd(
                        f"MF.SimVars.Set.1 {encoded_value} (>{lvar_name})",
                        lane=lane_key,
                    )
                ts = time.monotonic()
                self._lane_last_mf_cmd_at[lane_key] = ts
                self._last_mf_cmd_at = ts
                return True
            except Exception:
                return False

    def _legacy_flush_write(self) -> bool:
        """Einzelner Shared-Buffer (Fallback-Tests)."""
        with self._lock:
            now = time.monotonic()
            if (now - self._last_mf_cmd_at) < _MF_CMD_MIN_GAP_S:
                return False
            pending = None
            lane_count = len(MF_LANES)
            start = self._lane_rr_index % max(1, lane_count)
            for offset in range(lane_count):
                lane = MF_LANES[(start + offset) % lane_count]
                queue = self._lane_queues.get(lane)
                if not queue:
                    continue
                for idx, item in enumerate(queue):
                    if (
                        isinstance(item, tuple)
                        and len(item) == 2
                        and item[0] == "__CMD__"
                    ):
                        del queue[idx]
                        pending = self._materialize_queue_item(item)
                        self._lane_rr_index = (start + offset + 1) % lane_count
                        break
                if pending is not None:
                    break
            if pending is None:
                pending = self._pop_next_write()
            if pending is None:
                return False
            kind, payload = pending
            try:
                if kind == "__CMD__":
                    self._send_cmd(str(payload), lane="other")
                else:
                    lvar_name = str(kind)
                    value = float(payload)
                    encoded_value = (
                        str(int(value))
                        if float(value).is_integer()
                        else format(float(value), ".6g")
                    )
                    self._send_cmd(
                        f"MF.SimVars.Set.1 {encoded_value} (>{lvar_name})",
                        lane=infer_mf_lane(lvar_name),
                    )
                self._last_mf_cmd_at = time.monotonic()
                return True
            except Exception:
                return False

    def run_command(
        self, text: str, *, settle_s: float = 0.12, lane: str | None = None
    ) -> bool:
        """Befehl senden — Gap pro Lane-Channel (kein Buffer-Overwrite).

        ``settle_s <= 0``: nie spin-warten (max. ein Sofortversuch, sonst Queue).
        """
        if not self._connected or not text:
            return False
        command = text.strip()
        if not command:
            return False
        lane_key = infer_mf_lane(command, explicit=lane)
        if float(settle_s) <= 0.0:
            with self._lock:
                now = time.monotonic()
                gap_left = _MF_CMD_MIN_GAP_S - (
                    now - self._lane_last_mf_cmd_at.get(lane_key, 0.0)
                )
                if gap_left <= 0:
                    try:
                        self._send_cmd(command, lane=lane_key)
                        ts = time.monotonic()
                        self._lane_last_mf_cmd_at[lane_key] = ts
                        self._last_mf_cmd_at = ts
                        return True
                    except Exception:
                        pass
            self.queue_mf_command(command, lane=lane_key)
            return True

        deadline = time.monotonic() + max(0.05, float(settle_s) + 0.08)
        while time.monotonic() < deadline:
            gap_left = 0.002
            send_error = False
            with self._lock:
                now = time.monotonic()
                gap_left = _MF_CMD_MIN_GAP_S - (
                    now - self._lane_last_mf_cmd_at.get(lane_key, 0.0)
                )
                if gap_left <= 0:
                    try:
                        self._send_cmd(command, lane=lane_key)
                        ts = time.monotonic()
                        self._lane_last_mf_cmd_at[lane_key] = ts
                        self._last_mf_cmd_at = ts
                        sent = True
                    except Exception:
                        sent = False
                        send_error = True
                else:
                    sent = False
            if sent:
                time.sleep(settle_s)
                return True
            if send_error:
                self.queue_mf_command(command, lane=lane_key)
                break
            time.sleep(min(0.004, max(0.001, gap_left)))
        else:
            self.queue_mf_command(command, lane=lane_key)
        for _ in range(12):
            if self.flush_write():
                if settle_s > 0:
                    time.sleep(settle_s)
                return True
            time.sleep(max(0.002, _MF_CMD_MIN_GAP_S * 0.5))
        return True

    def run_pump(self, *, settle_s: float = 0.08) -> None:
        """Legacy — nur noch kurz warten; Dispatch-Loop pumpt SimConnect."""
        if settle_s > 0:
            time.sleep(settle_s)

    def pump_once(self) -> None:
        """CallDispatch -- ebenfalls unter `self._lock` (siehe Docstring bei
        flush_write()): darf nicht parallel zu einem SetClientData-Aufruf
        (_send_cmd) aus einem anderen Thread laufen."""
        if self._dll is None or self._handle is None or self._dispatch_cb is None:
            return
        with self._lock:
            self._dll.CallDispatch(self._handle, self._dispatch_cb, None)

    def _dispatch_loop(self) -> None:
        last_ping = time.monotonic()
        while self._running:
            try:
                self.pump_once()
                sent_write = self.flush_write()
                now = time.monotonic()
                if not sent_write and (now - last_ping) >= 5.0:
                    self.run_command("MF.Ping", settle_s=0.0, lane="other")
                    last_ping = now
                time.sleep(0.001 if not sent_write else max(0.001, _MF_CMD_MIN_GAP_S * 0.5))
            except Exception:
                time.sleep(0.01)

    def _materialize_queue_item(
        self, item: tuple
    ) -> Optional[tuple[str, float | str]]:
        if not (isinstance(item, tuple) and len(item) == 2):
            return None
        kind, payload = item
        if kind == "__CMD__":
            return "__CMD__", str(payload)
        if kind == "__LATEST__":
            lvar_name = str(payload)
            self._queued_markers.discard(lvar_name)
            value = self._queued_latest.pop(lvar_name, None)
            if value is None:
                return None
            return str(lvar_name), float(value)
        return str(kind), float(payload)

    def _pop_next_write_for_lane(
        self, lane: str
    ) -> Optional[tuple[str, float | str]]:
        """Innerhalb einer Lane: __CMD__ vor Poti-set_lvar / __LATEST__."""
        key = normalize_lane(lane)
        queue = self._lane_queues.get(key)
        if not queue:
            return None
        for idx, item in enumerate(queue):
            if isinstance(item, tuple) and len(item) == 2 and item[0] == "__CMD__":
                del queue[idx]
                return self._materialize_queue_item(item)
        return self._materialize_queue_item(queue.popleft())

    def _pop_next_write(self) -> Optional[tuple[str, float | str]]:
        """Legacy RR-Pop (Tests); Production nutzt flush_write pro Lane."""
        lane_count = len(MF_LANES)
        if lane_count <= 0:
            return None
        start = self._lane_rr_index % lane_count
        for offset in range(lane_count):
            lane = MF_LANES[(start + offset) % lane_count]
            got = self._pop_next_write_for_lane(lane)
            if got is not None:
                self._lane_rr_index = (start + offset + 1) % lane_count
                return got
        return None

    def _setup_client_data(self) -> None:
        assert self._dll is not None and self._handle is not None
        try:
            self._dll.MapClientDataNameToID(self._handle, _WASM_CMD_NAME, _CDA_CMD_ID)
            self._dll.MapClientDataNameToID(self._handle, _WASM_LVARS_NAME, _CDA_LVARS_ID)
            self._dll.MapClientDataNameToID(self._handle, _WASM_RSP_NAME, _CDA_RSP_ID)
            self._dll.CreateClientData(self._handle, _CDA_CMD_ID, _WASM_BUF_SIZE, _CREATE_DEFAULT)
            self._dll.CreateClientData(self._handle, _CDA_LVARS_ID, _WASM_LVARS_BUF_SIZE, _CREATE_DEFAULT)
            self._dll.CreateClientData(self._handle, _CDA_RSP_ID, _WASM_BUF_SIZE, _CREATE_DEFAULT)
            self._dll.AddToClientDataDefinition(self._handle, _DEF_CMD, 0, _WASM_BUF_SIZE, 0.0, 0xFFFFFFFF)
            self._dll.AddToClientDataDefinition(self._handle, _DEF_RSP, 0, _WASM_BUF_SIZE, 0.0, 0xFFFFFFFF)
            self._active_cmd_cda = _CDA_CMD_ID
            self._active_lvars_cda = _CDA_LVARS_ID
            self._active_rsp_cda = _CDA_RSP_ID
            self._active_cmd_def = _DEF_CMD
            self._dll.RequestClientData(
                self._handle,
                _CDA_RSP_ID,
                _REQ_RSP,
                _DEF_RSP,
                _PERIOD_VISUAL_FRAME,
                0,
                0,
                0,
                0,
            )
        except Exception as exc:
            _log.error("ClientData setup failed: %s", exc)
            raise RuntimeError(f"Failed to setup SimConnect ClientData: {exc}") from exc

    def _promote_all_lane_clients(self, *, timeout_s: float = 8.0) -> bool:
        """MF.Clients.Add für PanelHubRmp/Acp/Tcas/Other — je eigener Command-Buffer."""
        assert self._dll is not None and self._handle is not None
        names = list(all_write_client_names())
        if not names:
            return False
        self._mf_client_ready = False
        self._mf_clients_ready.clear()
        self._lane_cmd_cda.clear()
        self._lane_cmd_def.clear()
        self._lane_rsp_cda.clear()
        self._lane_rsp_req.clear()
        self._lane_lvars_cda.clear()
        self._send_cmd("MF.DummyCmd", lane="other")
        time.sleep(0.03)
        for name in names:
            self._mf_pending_client = name
            self._send_cmd(f"MF.Clients.Add.{name}", lane="other")
            time.sleep(0.02)
        deadline = time.monotonic() + max(2.0, float(timeout_s))
        while time.monotonic() < deadline:
            self.pump_once()
            if all(name in self._mf_clients_ready for name in names):
                break
            time.sleep(0.01)
        self._mf_pending_client = ""
        if not all(name in self._mf_clients_ready for name in names):
            missing = [n for n in names if n not in self._mf_clients_ready]
            _log.warning("MF lane clients missing: %s", ", ".join(missing))
            return False
        try:
            # Pro Client-Name genau einmal mappen — gleicher Name → mehrere CDA-IDs
            # würde den Namen umhängen und RMP-Writes auf einen toten Buffer legen.
            client_map: dict[str, tuple[int, int, int, int, int, int]] = {}
            for lane_key in MF_LANES:
                client_name = MF_LANE_CLIENT[lane_key]
                if client_name in client_map:
                    continue
                spec_lane = lane_key if lane_key in _LANE_CDA_SPEC else "rmp"
                if "rmp" in MF_LANES and client_name == MF_LANE_CLIENT.get("rmp"):
                    spec_lane = "rmp"
                client_map[client_name] = _LANE_CDA_SPEC[spec_lane]
                cmd_cda, lvars_cda, rsp_cda, cmd_def, rsp_def, req_rsp = client_map[
                    client_name
                ]
                self._dll.MapClientDataNameToID(
                    self._handle,
                    f"{client_name}.Command".encode("ascii"),
                    cmd_cda,
                )
                self._dll.MapClientDataNameToID(
                    self._handle,
                    f"{client_name}.LVars".encode("ascii"),
                    lvars_cda,
                )
                self._dll.MapClientDataNameToID(
                    self._handle,
                    f"{client_name}.Response".encode("ascii"),
                    rsp_cda,
                )
                self._dll.AddToClientDataDefinition(
                    self._handle, cmd_def, 0, _WASM_BUF_SIZE, 0.0, 0xFFFFFFFF
                )
                self._dll.AddToClientDataDefinition(
                    self._handle, rsp_def, 0, _WASM_BUF_SIZE, 0.0, 0xFFFFFFFF
                )
                self._dll.RequestClientData(
                    self._handle,
                    rsp_cda,
                    req_rsp,
                    rsp_def,
                    _PERIOD_VISUAL_FRAME,
                    0,
                    0,
                    0,
                    0,
                )
            for lane_key in MF_LANES:
                client_name = MF_LANE_CLIENT[lane_key]
                cmd_cda, lvars_cda, rsp_cda, cmd_def, rsp_def, req_rsp = client_map[
                    client_name
                ]
                self._lane_cmd_cda[lane_key] = cmd_cda
                self._lane_cmd_def[lane_key] = cmd_def
                self._lane_rsp_cda[lane_key] = rsp_cda
                self._lane_rsp_req[lane_key] = req_rsp
                self._lane_lvars_cda[lane_key] = lvars_cda
            lvars_lane = "rmp" if "rmp" in self._lane_lvars_cda else MF_LANES[0]
            self._active_lvars_cda = self._lane_lvars_cda[lvars_lane]
            self._active_cmd_cda = self._lane_cmd_cda.get("rmp", _CDA_CLIENT_CMD_ID)
            self._active_cmd_def = self._lane_cmd_def.get("rmp", _DEF_CLIENT_CMD)
            self._active_rsp_cda = self._lane_rsp_cda.get("rmp", _CDA_CLIENT_RSP_ID)
            self._mf_lvars_client = MF_LVARS_CLIENT
            self._mf_client_ready = True
            _log.info(
                "MobiFlight-WASM: Writes → %s",
                write_channels_label(),
            )
            return True
        except Exception as exc:
            _log.error("MF multi-client map failed: %s", exc)
            self._lane_cmd_cda.clear()
            self._lane_cmd_def.clear()
            self._lane_rsp_cda.clear()
            self._lane_rsp_req.clear()
            self._lane_lvars_cda.clear()
            self._mf_client_ready = False
            return False

    def _promote_to_named_client(self, client_name: str, *, timeout_s: float = 5.0) -> bool:
        """MF.Clients.Add → PanelHub.Command / .LVars / .Response."""
        assert self._dll is not None and self._handle is not None
        name = (client_name or "").strip()
        if not name:
            return False
        self._mf_client_ready = False
        self._mf_clients_ready.clear()
        self._mf_pending_client = name
        self._active_cmd_cda = _CDA_CMD_ID
        self._active_cmd_def = _DEF_CMD
        self._send_cmd("MF.DummyCmd")
        time.sleep(0.03)
        self._send_cmd(f"MF.Clients.Add.{name}")
        deadline = time.monotonic() + max(1.0, float(timeout_s))
        while time.monotonic() < deadline:
            self.pump_once()
            if name in self._mf_clients_ready:
                break
            time.sleep(0.01)
        self._mf_pending_client = ""
        if name not in self._mf_clients_ready:
            return False
        try:
            self._dll.MapClientDataNameToID(
                self._handle, f"{name}.Command".encode("ascii"), _CDA_CLIENT_CMD_ID
            )
            self._dll.MapClientDataNameToID(
                self._handle, f"{name}.LVars".encode("ascii"), _CDA_CLIENT_LVARS_ID
            )
            self._dll.MapClientDataNameToID(
                self._handle, f"{name}.Response".encode("ascii"), _CDA_CLIENT_RSP_ID
            )
            self._dll.AddToClientDataDefinition(
                self._handle, _DEF_CLIENT_CMD, 0, _WASM_BUF_SIZE, 0.0, 0xFFFFFFFF
            )
            self._dll.AddToClientDataDefinition(
                self._handle, _DEF_CLIENT_RSP, 0, _WASM_BUF_SIZE, 0.0, 0xFFFFFFFF
            )
            self._dll.RequestClientData(
                self._handle,
                _CDA_CLIENT_RSP_ID,
                _REQ_CLIENT_RSP,
                _DEF_CLIENT_RSP,
                _PERIOD_VISUAL_FRAME,
                0,
                0,
                0,
                0,
            )
            self._active_cmd_cda = _CDA_CLIENT_CMD_ID
            self._active_lvars_cda = _CDA_CLIENT_LVARS_ID
            self._active_rsp_cda = _CDA_CLIENT_RSP_ID
            self._active_cmd_def = _DEF_CLIENT_CMD
            self._lane_cmd_cda = {lane: _CDA_CLIENT_CMD_ID for lane in MF_LANES}
            self._lane_cmd_def = {lane: _DEF_CLIENT_CMD for lane in MF_LANES}
            self._lane_lvars_cda = {lane: _CDA_CLIENT_LVARS_ID for lane in MF_LANES}
            self._mf_lvars_client = name
            self._mf_client_ready = True
            _log.info(
                "MobiFlight-WASM: Client „%s“ aktiv — Sets/Add auf %s.Command",
                name,
                name,
            )
            return True
        except Exception as exc:
            _log.error("MF named client map failed: %s", exc)
            self._mf_client_ready = False
            self._active_cmd_cda = _CDA_CMD_ID
            self._active_lvars_cda = _CDA_LVARS_ID
            self._active_rsp_cda = _CDA_RSP_ID
            self._active_cmd_def = _DEF_CMD
            return False

    def _register_lvar_request(self, sub_id: int) -> None:
        assert self._dll is not None and self._handle is not None
        definition_id = _LVAR_DEF_BASE + sub_id
        offset = (sub_id - 1) * 4
        try:
            self._dll.AddToClientDataDefinition(
                self._handle, definition_id, offset, 4, 0.0, SIMCONNECT_UNUSED
            )
            self._dll.RequestClientData(
                self._handle,
                self._active_lvars_cda,
                definition_id,
                definition_id,
                SIMCONNECT_CLIENT_DATA_PERIOD.SIMCONNECT_CLIENT_DATA_PERIOD_ONCE,
                0,
                0,
                0,
                0,
            )
            self._dll.RequestClientData(
                self._handle,
                self._active_lvars_cda,
                definition_id,
                definition_id,
                SIMCONNECT_CLIENT_DATA_PERIOD.SIMCONNECT_CLIENT_DATA_PERIOD_ON_SET,
                SIMCONNECT_CLIENT_DATA_REQUEST_FLAG.SIMCONNECT_CLIENT_DATA_REQUEST_FLAG_CHANGED,
                0,
                0,
                0,
            )
        except Exception as exc:
            _log.error("Failed to register LVAR request for sub_id %s: %s", sub_id, exc)
            raise

    def _register_lvar_live_request(self, sub_id: int) -> None:
        assert self._dll is not None and self._handle is not None
        definition_id = _LVAR_DEF_BASE + sub_id
        live_request_id = definition_id + 5000
        try:
            self._dll.RequestClientData(
                self._handle,
                self._active_lvars_cda,
                live_request_id,
                definition_id,
                SIMCONNECT_CLIENT_DATA_PERIOD.SIMCONNECT_CLIENT_DATA_PERIOD_VISUAL_FRAME,
                0,
                0,
                0,
                0,
            )
        except Exception as exc:
            _log.error("Failed to register live LVAR request for sub_id %s: %s", sub_id, exc)
            raise

    def _send_cmd(self, text: str, *, lane: str | None = "other") -> None:
        lane_key = normalize_lane(lane)
        cmd_cda = self._lane_cmd_cda.get(lane_key, self._active_cmd_cda)
        cmd_def = self._lane_cmd_def.get(lane_key, self._active_cmd_def)
        assert self._dll is not None and self._handle is not None
        buf = (c_byte * _WASM_BUF_SIZE)()
        encoded = text.encode("utf-8")
        if len(encoded) >= _WASM_BUF_SIZE:
            _log.warning("WASM command truncated: %s...", text[:80])
            encoded = encoded[: _WASM_BUF_SIZE - 1]
        for idx, value in enumerate(encoded):
            buf[idx] = value
        self._dll.SetClientData(
            self._handle,
            cmd_cda,
            cmd_def,
            _SET_DEFAULT,
            0,
            _WASM_BUF_SIZE,
            cast(buf, c_void_p),
        )

    def _wait_for_pong(self, timeout_s: float) -> None:
        deadline = time.monotonic() + timeout_s
        next_ping = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            self.pump_once()
            if self._pong_seen:
                return
            if time.monotonic() >= next_ping:
                self._send_cmd("MF.Ping")
                self._send_cmd("MF.DummyCmd")
                next_ping = time.monotonic() + 2.0
            time.sleep(0.01)
        _log.error("No MF.Pong received after %.1f seconds", timeout_s)
        raise RuntimeError(f"No MF.Pong received from WASM bridge (timeout: {timeout_s}s)")

    def _make_dispatch_cb(self):
        assert self._dll is not None
        if self._cached_callback is not None:
            return self._cached_callback

        @self._dll.DispatchProc
        def _callback(p_data, cb_data, _ctx):
            if p_data is None or cb_data < sizeof(_RecvHdr):
                return
            addr = cast(p_data, c_void_p).value
            if addr is None:
                return
            header = cast(p_data, POINTER(_RecvHdr)).contents
            recv_id = int(header.dwID)

            if recv_id == _RECV_ID_OPEN:
                self._open_seen = True
                return

            if recv_id != _RECV_ID_CLIENT_DATA:
                return

            client_data = cast(p_data, POINTER(SIMCONNECT_RECV_CLIENT_DATA)).contents
            request_id = int(client_data.dwRequestID)
            value = struct.unpack("<f", struct.pack("I", int(client_data.dwData[0])))[0]
            emit_sub_id = None
            with self._lock:
                sub_id = request_id - _LVAR_DEF_BASE
                if sub_id in self._subscriptions:
                    emit_sub_id = sub_id
                else:
                    live_sub_id = request_id - 5000 - _LVAR_DEF_BASE
                    if live_sub_id in self._subscriptions:
                        emit_sub_id = live_sub_id
            if emit_sub_id is not None:
                self._emit_value(emit_sub_id, value)
                return

            if request_id not in tuple(self._lane_rsp_req.values()) + (
                _REQ_RSP,
                _REQ_CLIENT_RSP,
            ) or cb_data < (_RECV_OBJECT_DATA_HDR_SIZE + 1):
                return

            payload_addr = addr + _RECV_OBJECT_DATA_HDR_SIZE
            data = bytes((c_byte * _WASM_BUF_SIZE).from_address(payload_addr))
            nul = data.find(b"\x00")
            raw = data[:nul] if nul >= 0 else data
            if not any(raw):
                return
            text = raw.decode("utf-8", errors="ignore").strip()
            for line in text.splitlines():
                self._handle_text(line.strip())

        self._cached_callback = _callback
        return _callback

    def _handle_text(self, text: str) -> None:
        if not text:
            return
        if text == "MF.Pong":
            self._pong_seen = True
            return
        if text.startswith("MF.Clients.Add.") and text.endswith(".Finished"):
            # MF.Clients.Add.PanelHubRmp.Finished → PanelHubRmp
            mid = text[len("MF.Clients.Add.") : -len(".Finished")]
            if mid:
                self._mf_clients_ready.add(mid)
            elif self._mf_pending_client:
                self._mf_clients_ready.add(self._mf_pending_client)
            return
        handlers = []
        with self._lock:
            handlers = list(self._text_handlers)
        for handler in handlers:
            try:
                handler(text)
            except Exception:
                pass

    def _emit_value(self, sub_id: int, value: float) -> None:
        handlers = []
        with self._lock:
            handlers = list(self._value_handlers)
        for handler in handlers:
            try:
                handler(sub_id, value)
            except Exception as exc:
                _log.error("Value handler error: %s", exc)

    @staticmethod
    def _normalize_lvar_name(lvar_name: str) -> str:
        s = str(lvar_name).strip()
        if s.startswith("(A:") or s.startswith("(H:"):
            return s
        if s.startswith("(L:"):
            inner = s[3:]
            end = inner.find(",")
            if end == -1:
                end = inner.find(")")
            token = inner[:end].strip() if end != -1 else inner.strip()
            return token if token.upper().startswith("L:") else f"L:{token}"
        if s.upper().startswith("L:"):
            comma = s.find(",")
            return s[:comma].strip() if comma != -1 else s
        return f"L:{s}"