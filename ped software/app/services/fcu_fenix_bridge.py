"""Bridge WinWing FCU / EFIS ↔ Fenix A320 (H: Events + Display)."""

from __future__ import annotations

import logging
import queue
import threading
import time
from dataclasses import dataclass, replace

_log = logging.getLogger(__name__)

from PySide6.QtCore import QObject, QThread, QTimer, Signal, Slot

from app.services.backend_hevent_client import BackendHeventClient
from app.services.backend_lvar_client import BackendLvarClient
from app.services.fcu_display_sync import (
    FcuDisplayCache,
    FcuDisplayValues,
    FcuLampValues,
    _is_display_placeholder,
    display_values_from_cache,
    efis_lcd_flags,
    fcu_wasm_live_lvar_names,
    fcu_wasm_lvar_names,
    merge_display_values,
    read_display_values,
    read_lamp_values,
    refresh_fcu_field_from_sim,
    refmt_efis_baro,
    set_efis_baro_mode,
    set_efis_std,
    set_fcu_managed,
    sync_baro_from_sim,
    sync_std_from_sim,
)
from app.services.fcu_key_map import FcuActionMode, FcuBinding, binding_for_button
from app.services.fcu_graphql_send import try_send_graphql
from app.services.fcu_key_parser import FCU_KEY_BINDINGS as _FCU_KEY_BINDINGS

_ALL_FCU_BUTTON_NAMES: frozenset[str] = frozenset(b.name for b in _FCU_KEY_BINDINGS)
_SETTLE_DURATION_S = 1.0
_ENCODER_MIN_INTERVAL_S = 0.045
_ENCODER_BUTTONS: frozenset[str] = frozenset(
    name for name in _ALL_FCU_BUTTON_NAMES if "Inc" in name or "Dec" in name
)
_DISPLAY_REFRESH_BUTTONS: frozenset[str] = _ENCODER_BUTTONS | frozenset(
    {
        "LeftBaroInc",
        "LeftBaroDec",
        "LeftBaroPush",
        "LeftBaroPull",
        "RightBaroInc",
        "RightBaroDec",
        "RightBaroPush",
        "RightBaroPull",
        "LeftInHg",
        "LeftHPa",
        "RightInHg",
        "RightHPa",
        "FcuAltPush",
        "FcuAltPull",
        "FcuSpdPush",
        "FcuSpdPull",
        "FcuHdgPush",
        "FcuHdgPull",
        "FcuVsPush",
        "FcuVsPull",
    }
)
_BARO_STEP_BUTTONS: dict[str, tuple[str, int]] = {
    "LeftBaroInc": ("1", 1),
    "LeftBaroDec": ("1", -1),
    "RightBaroInc": ("2", 1),
    "RightBaroDec": ("2", -1),
}
_BARO_STD_ON_BUTTONS = frozenset({"LeftBaroPull", "RightBaroPull"})
_BARO_STD_OFF_BUTTONS = frozenset({"LeftBaroPush", "RightBaroPush"})
_BARO_MODE_BUTTONS: dict[str, str] = {
    "LeftInHg": "1",
    "LeftHPa": "1",
    "RightInHg": "2",
    "RightHPa": "2",
}
_FCU_STEP_BUTTONS: dict[str, tuple[str, int]] = {
    "FcuSpdInc": ("speed", 1),
    "FcuSpdDec": ("speed", -1),
    "FcuHdgInc": ("heading", 1),
    "FcuHdgDec": ("heading", -1),
    "FcuAltInc": ("altitude", 1),
    "FcuAltDec": ("altitude", -1),
    "FcuVsInc": ("vertical_speed", 1),
    "FcuVsDec": ("vertical_speed", -1),
}
_FCU_PULL_BUTTONS: dict[str, str] = {
    "FcuSpdPull": "speed",
    "FcuHdgPull": "heading",
    "FcuAltPull": "altitude",
    "FcuVsPull": "vertical_speed",
}
_FCU_PUSH_BUTTONS: dict[str, str] = {
    "FcuSpdPush": "speed",
    "FcuHdgPush": "heading",
    "FcuAltPush": "altitude",
    "FcuVsPush": "vertical_speed",
}

from app.services.fenix_efb_graphql import get_fenix_efb_client
from app.services.fenix_fcu_display import FenixFcuDisplayClient
from app.services.settings_manager import SettingsManager
from app.services.sim_backend.shared import (
    acquire_shared_sim_backend,
    release_shared_sim_backend,
    try_upgrade_shared_backend_to_wasm,
)
from app.services.winwing_fcu_constants import EFIS_LED_OFFSETS
from app.services.winwing_fcu_device import WinwingFcuDevice
from app.utils.qthread_utils import safe_release_qthread, stop_qthread_worker


@dataclass
class FcuBridgeState:
    running: bool = False
    msfs_connected: bool = False
    display_connected: bool = False
    graphql_connected: bool = False
    message: str = "Gestoppt"


class FcuFenixBridgeWorker(QThread):
    state_changed = Signal(object)
    log_message = Signal(str, str)

    def __init__(
        self,
        *,
        device: WinwingFcuDevice,
        settings: SettingsManager | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._device = device
        self._settings = settings or SettingsManager()
        self._stop_event = threading.Event()
        self._key_queue: queue.SimpleQueue[tuple[str, bool]] = queue.SimpleQueue()
        self._graphql = get_fenix_efb_client()
        self._display_client = FenixFcuDisplayClient()
        self._sim_backend = None
        self._lvar: BackendLvarClient | None = None
        self._hevent: BackendHeventClient | None = None
        self._msfs_connected = False
        self._display_connected = False
        self._display_lock = threading.Lock()
        self._pending_display: FcuDisplayValues | None = None
        self._graphql_display: FcuDisplayValues | None = None
        self._display_cache = FcuDisplayCache()
        self._pending_lamps: FcuLampValues | None = None
        self._graphql_lamps: FcuLampValues | None = None
        self._last_display: FcuDisplayValues | None = None
        self._last_lamps: FcuLampValues | None = None
        self._logged_display = False
        self._logged_keys = False
        self._logged_button = False
        self._logged_gql_fail = False
        self._logged_gql_ok = False
        self._graphql_connected = False
        self._last_msfs_retry = 0.0
        # State-Change-Erkennung: WinWing sendet beim Start kontinuierlich
        # alle Schalterstellungen als Statusdump. _settle_until definiert die
        # Settling-Phase (2.5s) — in dieser Zeit werden nur Zustände gesammelt,
        # aber keine H:Events gefeuert. Danach reagiert die Bridge nur auf echte
        # Zustandswechsel (False→True, True→False).
        self._button_states: dict[str, bool] = {}
        self._baseline_established = False
        self._settle_until: float = 0.0
        self._last_encoder_at: dict[str, float] = {}
        self._last_display_push = 0.0
        self._last_fcu_warn_at = 0.0
        self._wasm_subscribed = False

    def _setup_fcu_wasm_subscription(self) -> None:
        from app.services.wasm_interface_service import WasmInterfaceService

        names = fcu_wasm_lvar_names()
        live = fcu_wasm_live_lvar_names()
        iface = WasmInterfaceService.instance()
        if iface.is_connected:
            iface.subscribe_lvars(names, live_names=live)
        backend = self._sim_backend
        if backend is not None and hasattr(backend, "subscribe_lvars"):
            try:
                backend.subscribe_lvars(names, live_names=live)
            except TypeError:
                backend.subscribe_lvars(names)
        self._wasm_subscribed = True
        _log.info("FCU WASM: %d LVars abonniert (%d live)", len(names), len(live))

    def submit_key(self, button_name: str, is_pressed: bool) -> None:
        self._key_queue.put((button_name, is_pressed))

    def request_display_refresh(self) -> None:
        """Nach Splash/Reconnect: Anzeige erneut an Hardware senden."""
        if self._lvar is not None:
            self._seed_display_cache()
            return
        with self._display_lock:
            gql = self._graphql_display
            if gql is not None:
                self._pending_display = gql
        self._last_display = None
        self._last_display_push = 0.0
        self._flush_display()

    def stop(self) -> None:
        self._stop_event.set()

    def run(self) -> None:
        self._stop_event.clear()
        self._msfs_connected = False
        self._display_connected = False
        self._logged_display = False
        self._logged_keys = False
        self._logged_button = False
        self._logged_gql_fail = False
        self._logged_gql_ok = False
        self._graphql_connected = False
        self._last_msfs_retry = 0.0
        self._button_states = {}
        self._baseline_established = False
        self._settle_until = time.monotonic() + _SETTLE_DURATION_S
        self._last_encoder_at = {}
        self._last_lamp_poll = 0.0
        self._last_display = None
        self._last_display_push = 0.0
        self._display_cache = FcuDisplayCache()
        self._wasm_subscribed = False
        self._graphql.ensure_running()

        self.state_changed.emit(
            FcuBridgeState(
                running=True,
                message="Fenix Connect FCU — verbinde MSFS + Fenix EFB…",
            )
        )

        display_thread = threading.Thread(
            target=self._display_client.listen,
            kwargs={
                "on_display": self._on_graphql_display,
                "stop_event": self._stop_event,
                "on_lamps": self._on_graphql_lamps,
                "on_status": self._on_display_status,
            },
            daemon=True,
        )
        display_thread.start()

        self._try_connect_msfs()

        try:
            while not self._stop_event.is_set():
                self._sync_graphql_status()
                if self._lvar is None:
                    self._retry_msfs()
                else:
                    self._ensure_fcu_wasm_subscription()
                self._process_keys()
                if self._lvar is not None:
                    self._poll_lvar_display()
                self._flush_display()
                self._flush_lamps()
                self.msleep(50)
        finally:
            self._stop_event.set()
            display_thread.join(timeout=3.0)
            self._hevent = None
            self._lvar = None
            if self._sim_backend is not None:
                try:
                    release_shared_sim_backend()
                except Exception:
                    pass
                self._sim_backend = None
            self.state_changed.emit(FcuBridgeState(running=False, message="Gestoppt"))

    def _try_connect_msfs(self) -> None:
        try:
            try_upgrade_shared_backend_to_wasm(self._settings)
            self._sim_backend = acquire_shared_sim_backend(self._settings)
            self._lvar = BackendLvarClient(self._sim_backend)
            self._hevent = BackendHeventClient(self._sim_backend)
            self._msfs_connected = True
            backend_name = getattr(self._sim_backend, "name", "unknown")
            lvar_route = getattr(
                self._sim_backend,
                "lvar_route",
                getattr(self._sim_backend, "name", "MSFS"),
            )
            self.log_message.emit(
                f"FCU MSFS verbunden ({backend_name}) — LVars via {lvar_route}",
                "ok",
            )
            self._setup_fcu_wasm_subscription()
            self.state_changed.emit(
                FcuBridgeState(
                    running=True,
                    msfs_connected=True,
                    display_connected=self._display_connected,
                    message=f"MSFS ({backend_name}) + Fenix EFB verbunden",
                )
            )
            self._seed_display_cache()
        except Exception as exc:
            self._sim_backend = None
            self._lvar = None
            self._hevent = None
            self._msfs_connected = False
            self._wasm_subscribed = False
            self.log_message.emit(
                f"FCU MSFS nicht verbunden: {exc} — MSFS mit Fenix A320 laden",
                "warn",
            )

    def _ensure_fcu_wasm_subscription(self) -> None:
        from app.services.wasm_interface_service import WasmInterfaceService

        if not WasmInterfaceService.instance().is_connected:
            self._wasm_subscribed = False
            return
        if not self._wasm_subscribed:
            self._setup_fcu_wasm_subscription()

    def _retry_msfs(self) -> None:
        now = time.monotonic()
        if now - self._last_msfs_retry < 8.0:
            return
        self._last_msfs_retry = now
        self._try_connect_msfs()

    def _sync_graphql_status(self) -> None:
        connected = self._graphql.is_connected
        if connected == self._graphql_connected:
            return
        self._graphql_connected = connected
        if connected:
            self._logged_gql_fail = False
            if not getattr(self, "_logged_gql_ok", False):
                self._logged_gql_ok = True
                self.log_message.emit("Fenix EFB GraphQL verbunden (FCU-Tasten aktiv)", "ok")
        message = (
            "Fenix FCU aktiv"
            if connected and self._display_connected
            else (
                "Fenix EFB verbunden — warte auf Display…"
                if connected
                else "Fenix EFB nicht erreichbar — Fenix A320 in MSFS laden"
            )
        )
        self.state_changed.emit(
            FcuBridgeState(
                running=True,
                msfs_connected=self._msfs_connected,
                display_connected=self._display_connected,
                graphql_connected=connected,
                message=message,
            )
        )

    def _process_keys(self) -> None:
        # WinWing FCU sendet beim Start einen "Statusdump" aller Schalterstellungen.
        # Settling-Phase (2.5s): Zustände sammeln, KEINE H:Events feuern.
        # Danach: nur echter Zustandswechsel (False→True, True→False) als Event.
        events: list[tuple[str, bool]] = []
        while True:
            try:
                events.append(self._key_queue.get_nowait())
            except queue.Empty:
                break

        if not events:
            return

        settling = time.monotonic() < self._settle_until

        if settling:
            # Settling-Phase: nur Zustände aktualisieren, kein Event feuern
            for button_name, is_pressed in events:
                self._button_states[button_name] = is_pressed
            return

        # Erste Iteration nach Settling: fehlende Buttons auf False vorbelegen
        if not self._baseline_established:
            for name in _ALL_FCU_BUTTON_NAMES - set(self._button_states):
                self._button_states[name] = False
            self._baseline_established = True
            _log.info("FCU Tasten bereit (Settling abgeschlossen, %d Zustände bekannt)", len(self._button_states))

        for button_name, is_pressed in events:
            if button_name in _ENCODER_BUTTONS and is_pressed:
                now = time.monotonic()
                last = self._last_encoder_at.get(button_name, 0.0)
                if now - last < _ENCODER_MIN_INTERVAL_S:
                    continue
                self._last_encoder_at[button_name] = now

            binding = binding_for_button(button_name)
            uses_gql = (
                binding is not None
                and bool(binding.graphql_switch)
                and self._graphql_connected
            )
            momentary = binding is not None and binding.mode == FcuActionMode.CALC

            if momentary:
                self._button_states[button_name] = is_pressed
                # GraphQL-Schalter brauchen Release (0) wie MCDU — sonst nur Druck
                if not is_pressed and not uses_gql:
                    continue
            else:
                last_state = self._button_states.get(button_name)
                self._button_states[button_name] = is_pressed
                if last_state == is_pressed:
                    continue

            # Echter Zustandswechsel → Event feuern
            if not self._logged_button:
                self._logged_button = True
                _log.info("FCU Taste erkannt (erste echte Änderung): %s pressed=%s", button_name, is_pressed)
                self.log_message.emit(f"FCU Tasten aktiv: {button_name}", "info")

            if binding is None:
                _log.warning("FCU Taste KEIN MAPPING: %s", button_name)
                self.log_message.emit(f"FCU Taste nicht gemappt: {button_name}", "warn")
                continue

            sent, path = self._send_key(binding, is_pressed)

            if sent:
                if is_pressed and button_name not in _ENCODER_BUTTONS:
                    _log.info(
                        "FCU Taste OK: %s -> %s [%s]",
                        button_name,
                        binding.action[:40],
                        path or "?",
                    )
                    self.log_message.emit(
                        f"FCU → Fenix: {binding.action[:48]} [{path}]",
                        "ok",
                    )
                elif is_pressed:
                    _log.debug(
                        "FCU Encoder: %s -> %s [%s]",
                        button_name,
                        binding.action[:40],
                        path or "?",
                    )
                self._handle_display_key(button_name, is_pressed)
            elif not sent and is_pressed:
                now = time.monotonic()
                if now - getattr(self, "_last_fcu_warn_at", 0.0) >= 2.0:
                    self._last_fcu_warn_at = now
                    err = self._graphql.last_error or path
                    _log.warning("FCU Taste FEHLGESCHLAGEN: %s [%s] %s", button_name, path, err)
                    self.log_message.emit(
                        f"FCU Taste fehlgeschlagen ({button_name}): {err[:48]}",
                        "warn",
                    )

    def _send_calc(self, code: str) -> bool:
        if self._sim_backend is None:
            return False
        send_calc = getattr(self._sim_backend, "send_calc_code", None)
        if send_calc is None:
            return False
        return bool(send_calc(code))

    def _send_fsuipc_event(self, event_name: str) -> bool:
        if not event_name:
            return False
        return self._send_calc(f"1 (>K:{event_name})")

    def _dispatch_calc(self, code: str, event_name: str = "") -> tuple[bool, str]:
        """Fenix CalcCode zuerst (SimConnect), FSUIPC-Event nur als letzter Fallback."""
        if code and self._send_calc(code):
            return True, "calc"
        if event_name and self._send_fsuipc_event(event_name):
            return True, "fsuipc-event"
        return False, "failed"

    def _send_key(self, binding: FcuBinding, is_pressed: bool) -> tuple[bool, str]:
        """FCU: GraphQL (Zuweisungen) → CalcCode → FSUIPC-Event."""
        if binding.mode == FcuActionMode.CALC_HOLD:
            code = binding.action if is_pressed else binding.release_action
            event = binding.fsuipc_event if is_pressed else binding.fsuipc_release_event
            gql = try_send_graphql(self._graphql, code, is_pressed=is_pressed)
            if gql is True:
                return True, "graphql"
            ok, path = self._dispatch_calc(code, event)
            if ok:
                return ok, path
            if gql is False:
                return False, "graphql-fail"
            return (not code), "none"

        if binding.mode == FcuActionMode.CALC:
            if not is_pressed:
                gql = try_send_graphql(self._graphql, binding.action, is_pressed=False)
                if gql is True:
                    return True, "graphql"
                return True, "release"
            gql = try_send_graphql(self._graphql, binding.action, is_pressed=True)
            if gql is True:
                return True, "graphql"
            if binding.graphql_switch and self._graphql.write_switch(binding.graphql_switch, 1):
                return True, "graphql"
            ok, path = self._dispatch_calc(binding.action, binding.fsuipc_event)
            if ok:
                return ok, path
            if gql is False:
                return False, "graphql-fail"
            return False, "failed"

        if binding.mode == FcuActionMode.GRAPHQL:
            if not is_pressed:
                return True, "release"
            ok = self._graphql.write_switch(binding.action, 1)
            return ok, "graphql" if ok else "failed"

        if binding.mode == FcuActionMode.HEVENT:
            if not is_pressed:
                return True, "release"
            if self._hevent is not None:
                ok = self._hevent.send(binding.action)
                return ok, "hevent" if ok else "failed"
            return False, "failed"

        if binding.mode == FcuActionMode.HOLD:
            if self._lvar is None:
                return False, "failed"
            ok = self._lvar.set(binding.action, 1.0 if is_pressed else 0.0)
            return ok, "lvar-hold" if ok else "failed"

        if binding.mode == FcuActionMode.PULSE:
            if not is_pressed:
                return True, "release"
            if self._lvar is None:
                return False, "failed"
            ok = self._lvar.set(binding.action, 1.0)
            self._lvar.set(binding.action, 0.0)
            return ok, "lvar-pulse" if ok else "failed"

        return False, "failed"

    def _on_graphql_display(self, values: FcuDisplayValues) -> None:
        with self._display_lock:
            self._graphql_display = values
        if self._lvar is None and values != self._last_display:
            with self._display_lock:
                self._pending_display = values

    def _merge_lamp_values(
        self,
        lvar_lamps: FcuLampValues,
        gql_lamps: FcuLampValues | None = None,
    ) -> FcuLampValues:
        gql = gql_lamps or self._graphql_lamps
        if gql is None:
            return lvar_lamps
        merged: dict[str, bool] = {}
        for key in vars(lvar_lamps):
            merged[key] = getattr(lvar_lamps, key) or getattr(gql, key)
        return FcuLampValues(**merged)

    def _on_graphql_lamps(self, lamps: FcuLampValues) -> None:
        self._graphql_lamps = lamps
        if self._lvar is not None:
            lamps = self._merge_lamp_values(read_lamp_values(self._lvar), lamps)
        self._pending_lamps = lamps

    def _on_display_status(self, message: str) -> None:
        lowered = message.lower()
        connected = "display verbunden" in lowered or (
            "verbunden" in lowered and "nicht erreichbar" not in lowered
        )
        self._display_connected = connected
        if connected:
            self.request_display_refresh()
        self.state_changed.emit(
            FcuBridgeState(
                running=True,
                msfs_connected=self._msfs_connected,
                display_connected=connected,
                graphql_connected=self._graphql_connected,
                message=message,
            )
        )

    def _poll_lvar_display(self) -> None:
        if self._lvar is None:
            return

        # Lampen seltener pollen — entlastet SimConnect (MCDU teilt Verbindung)
        now = time.monotonic()
        if now - self._last_lamp_poll >= 0.2:
            self._last_lamp_poll = now
            lamps = read_lamp_values(self._lvar)
            lamps = self._merge_lamp_values(lamps)
            if lamps != self._last_lamps:
                if not getattr(self, "_logged_lamps", False):
                    setattr(self, "_logged_lamps", True)
                    on_lamps = [k for k, v in vars(lamps).items() if v]
                    _log.info(
                        "FCU Lampen (LVar): %s",
                        ", ".join(on_lamps) if on_lamps else "alle AUS",
                    )
                self._pending_lamps = lamps

        values = read_display_values(
            self._lvar,
            sim_backend=self._sim_backend,
            max_age=0.15,
            cache=self._display_cache,
        )
        with self._display_lock:
            gql = self._graphql_display
            merged = merge_display_values(values, gql)
        if not _is_display_placeholder(merged.efis_l):
            self._display_cache.efis_l = merged.efis_l
        if not _is_display_placeholder(merged.efis_r):
            self._display_cache.efis_r = merged.efis_r
        if merged != self._last_display:
            with self._display_lock:
                self._pending_display = merged

    def _handle_display_key(self, button_name: str, is_pressed: bool) -> None:
        """Display nach Tastendruck aus Sim lesen (KOHLSMAN / SimVar), nicht lokal schätzen."""
        if button_name in _BARO_STEP_BUTTONS and is_pressed:
            side, _delta = _BARO_STEP_BUTTONS[button_name]
            sync_baro_from_sim(
                self._display_cache,
                self._sim_backend,
                self._lvar,
                side=side,
                max_age=0.0,
            )
            text = refmt_efis_baro(self._display_cache, side, self._lvar)
            _log.info("EFIS %s → %r (Sim-Sync)", "L" if side == "1" else "R", text)
            self._push_efis_lcd(side, text)
            return

        if button_name in _BARO_STD_ON_BUTTONS and is_pressed:
            side = "1" if button_name.startswith("Left") else "2"
            self._push_efis_lcd(side, set_efis_std(self._display_cache, side, True))
            return

        if button_name in _BARO_STD_OFF_BUTTONS and is_pressed:
            side = "1" if button_name.startswith("Left") else "2"
            sync_baro_from_sim(
                self._display_cache,
                self._sim_backend,
                self._lvar,
                side=side,
            )
            text = refmt_efis_baro(self._display_cache, side, self._lvar)
            self._push_efis_lcd(side, text)
            return

        if button_name in _BARO_MODE_BUTTONS and is_pressed:
            side = _BARO_MODE_BUTTONS[button_name]
            sync_baro_from_sim(
                self._display_cache,
                self._sim_backend,
                self._lvar,
                side=side,
                max_age=0.0,
            )
            text = refmt_efis_baro(self._display_cache, side, self._lvar)
            _log.info(
                "EFIS %s Modus → %r (hpa=%s)",
                "L" if side == "1" else "R",
                text,
                efis_lcd_flags(self._display_cache, side)[1],
            )
            self._push_efis_lcd(side, text)
            return

        if button_name in _FCU_STEP_BUTTONS and is_pressed:
            field, _delta = _FCU_STEP_BUTTONS[button_name]
            if self._lvar is not None:
                refresh_fcu_field_from_sim(
                    self._display_cache,
                    field,
                    self._lvar,
                    sim_backend=self._sim_backend,
                )
            self._push_fcu_lcd()
            return

        if button_name in _FCU_PULL_BUTTONS and is_pressed:
            field = _FCU_PULL_BUTTONS[button_name]
            set_fcu_managed(
                self._display_cache,
                field,
                False,
                sim_backend=self._sim_backend,
                lvars=self._lvar,
            )
            self._push_fcu_lcd()
            return

        if button_name in _FCU_PUSH_BUTTONS and is_pressed:
            field = _FCU_PUSH_BUTTONS[button_name]
            set_fcu_managed(
                self._display_cache,
                field,
                True,
                sim_backend=self._sim_backend,
                lvars=self._lvar,
            )
            self._push_fcu_lcd()

    def _seed_display_cache(self) -> None:
        """Baro + FCU-Werte aus Sim laden und sofort an Hardware senden."""
        if self._lvar is None:
            return
        for side in ("1", "2"):
            mode_var = f"S_FCU_EFIS{side}_BARO_MODE"
            raw = self._lvar.get_fast(mode_var, max_age=0.0)
            if raw is not None:
                set_efis_baro_mode(self._display_cache, side, hpa=int(round(raw)) == 1)
        sync_baro_from_sim(
            self._display_cache,
            self._sim_backend,
            self._lvar,
        )
        values = read_display_values(
            self._lvar,
            sim_backend=self._sim_backend,
            max_age=0.0,
            cache=self._display_cache,
            force_fcu=True,
        )
        with self._display_lock:
            gql = self._graphql_display
            values = merge_display_values(values, gql)
        if not _is_display_placeholder(values.efis_l):
            self._display_cache.efis_l = values.efis_l
        if not _is_display_placeholder(values.efis_r):
            self._display_cache.efis_r = values.efis_r
        with self._display_lock:
            self._pending_display = values
        self._last_display = None
        self._last_display_push = 0.0
        self._flush_display()

    def _push_fcu_lcd(self) -> None:
        if self._device.splash_active:
            return
        controller = self._device.controller
        if controller is None:
            return
        values = display_values_from_cache(self._display_cache)
        last = self._last_display or FcuDisplayValues()
        if (
            values.speed == last.speed
            and values.heading == last.heading
            and values.altitude == last.altitude
            and values.vertical_speed == last.vertical_speed
        ):
            return
        try:
            controller.set_fcu_lcd(
                values.speed,
                values.heading,
                values.altitude,
                values.vertical_speed,
            )
            self._last_display = replace(
                last,
                speed=values.speed,
                heading=values.heading,
                altitude=values.altitude,
                vertical_speed=values.vertical_speed,
            )
            with self._display_lock:
                base = self._pending_display or last
                self._pending_display = replace(
                    base,
                    speed=values.speed,
                    heading=values.heading,
                    altitude=values.altitude,
                    vertical_speed=values.vertical_speed,
                )
        except OSError as exc:
            self.log_message.emit(f"FCU Display: {exc}", "error")

    def _push_efis_lcd(self, side: str, text: str) -> None:
        if self._device.splash_active:
            return
        controller = self._device.controller
        if controller is None:
            return
        hw_side = "L" if side == "1" else "R"
        field = "efis_l" if side == "1" else "efis_r"
        last = self._last_display or FcuDisplayValues()
        if getattr(last, field) == text:
            return
        try:
            std, hpa = efis_lcd_flags(self._display_cache, side)
            if hw_side == "L" and controller.profile.has_efis_l:
                controller.set_efis_led("L", 1, 180)
                reports = controller.set_efis_lcd("L", text, std=std, hpa=hpa)
            elif hw_side == "R" and controller.profile.has_efis_r:
                controller.set_efis_led("R", 1, 180)
                reports = controller.set_efis_lcd("R", text, std=std, hpa=hpa)
            else:
                reports = 0
            if reports and not getattr(self, "_logged_efis_push", False):
                self._logged_efis_push = True
                from app.services.winwing_fcu_protocol import build_efis_lcd_packet
                _log.info(
                    "EFIS %s Paket [%s]",
                    hw_side,
                    build_efis_lcd_packet(hw_side, text, std=std, hpa=hpa).hex(),
                )
            self._last_display = replace(last, **{field: text})
            with self._display_lock:
                base = self._pending_display or last
                self._pending_display = replace(base, **{field: text})
        except OSError as exc:
            self.log_message.emit(f"EFIS Display: {exc}", "error")

    def _flush_display(self) -> None:
        if self._device.splash_active:
            return

        controller = self._device.controller
        if controller is None:
            return

        with self._display_lock:
            values = self._pending_display
            self._pending_display = None
        if values is None:
            return

        now = time.monotonic()
        force = now - self._last_display_push >= 2.0
        last = self._last_display or FcuDisplayValues()
        fcu_changed = (
            values.speed != last.speed
            or values.heading != last.heading
            or values.altitude != last.altitude
            or values.vertical_speed != last.vertical_speed
        )
        efis_l_changed = values.efis_l != last.efis_l
        efis_r_changed = values.efis_r != last.efis_r
        if not (fcu_changed or efis_l_changed or efis_r_changed or force):
            return
        self._last_display_push = now

        try:
            reports = 0
            controller.set_fcu_led(1, 180)
            controller.set_fcu_led(0, 180)
            profile = controller.profile
            if profile.has_efis_l:
                controller.set_efis_led("L", 0, 180)
                controller.set_efis_led("L", 1, 180)
            if profile.has_efis_r:
                controller.set_efis_led("R", 0, 180)
                controller.set_efis_led("R", 1, 180)
            if fcu_changed or force:
                reports += controller.set_fcu_lcd(
                    values.speed,
                    values.heading,
                    values.altitude,
                    values.vertical_speed,
                )
            profile = controller.profile
            if profile.has_efis_l and (efis_l_changed or force):
                std_l, hpa_l = efis_lcd_flags(self._display_cache, "1")
                controller.set_efis_led("L", 1, 180)
                reports += controller.set_efis_lcd(
                    "L",
                    values.efis_l,
                    std=std_l,
                    hpa=hpa_l,
                )
            if profile.has_efis_r and (efis_r_changed or force):
                std_r, hpa_r = efis_lcd_flags(self._display_cache, "2")
                controller.set_efis_led("R", 1, 180)
                reports += controller.set_efis_lcd(
                    "R",
                    values.efis_r,
                    std=std_r,
                    hpa=hpa_r,
                )
            self._last_display = values
            if reports and not self._logged_display:
                self._logged_display = True
                _log.info(
                    "FCU Display: erste Werte SPD=%r HDG=%r ALT=%r VS=%r EFIS_L=%r EFIS_R=%r",
                    values.speed,
                    values.heading,
                    values.altitude,
                    values.vertical_speed,
                    values.efis_l,
                    values.efis_r,
                )
                from app.services.winwing_fcu_protocol import build_fcu_lcd_packets
                dp, cp = build_fcu_lcd_packets(values.speed, values.heading, values.altitude, values.vertical_speed)
                _log.info("FCU LCD DataPkt  [%s]", dp.hex())
                _log.info("FCU LCD CommitPkt[%s]", cp.hex())
                self.log_message.emit(
                    f"Fenix → FCU Display aktiv ({reports} Pakete)",
                    "ok",
                )
        except OSError as exc:
            self.log_message.emit(f"FCU Display: {exc}", "error")

    def _flush_lamps(self) -> None:
        controller = self._device.controller
        if controller is None:
            return

        lamps = self._pending_lamps
        if lamps is None or lamps == self._last_lamps:
            return

        try:
            controller.set_fcu_led(3, 1 if lamps.loc else 0)
            controller.set_fcu_led(5, 1 if lamps.ap1 else 0)
            controller.set_fcu_led(7, 1 if lamps.ap2 else 0)
            controller.set_fcu_led(9, 1 if lamps.athr else 0)
            controller.set_fcu_led(11, 1 if lamps.exped else 0)
            controller.set_fcu_led(13, 1 if lamps.appr else 0)
            controller.set_fcu_led(0, 180)
            controller.set_fcu_led(1, 180)
            if controller.profile.has_efis_l:
                controller.set_efis_led("L", 0, 180)
                controller.set_efis_led("L", 1, 180)
                self._set_efis_lamps("L", lamps)
            if controller.profile.has_efis_r:
                controller.set_efis_led("R", 0, 180)
                controller.set_efis_led("R", 1, 180)
                self._set_efis_lamps("R", lamps)
            self._last_lamps = lamps
        except OSError as exc:
            self.log_message.emit(f"FCU LEDs: {exc}", "error")

    def _set_efis_lamps(self, side: str, lamps: FcuLampValues) -> None:
        controller = self._device.controller
        if controller is None:
            return
        state_map = {
            3: lamps.efis_l_fd if side == "L" else lamps.efis_r_fd,
            4: lamps.efis_l_ls if side == "L" else lamps.efis_r_ls,
            5: lamps.efis_l_cstr if side == "L" else lamps.efis_r_cstr,
            6: lamps.efis_l_wpt if side == "L" else lamps.efis_r_wpt,
            7: lamps.efis_l_vord if side == "L" else lamps.efis_r_vord,
            8: lamps.efis_l_ndb if side == "L" else lamps.efis_r_ndb,
            9: lamps.efis_l_arpt if side == "L" else lamps.efis_r_arpt,
        }
        for led_id in EFIS_LED_OFFSETS[side]:
            if led_id < 3:
                continue
            controller.set_efis_led(side, led_id, 1 if state_map.get(led_id) else 0)


class FcuFenixBridge(QObject):
    state_changed = Signal(object)
    log_message = Signal(str, str)

    def __init__(
        self,
        device: WinwingFcuDevice,
        settings: SettingsManager | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._settings = settings or SettingsManager()
        self._device = device
        self._worker: FcuFenixBridgeWorker | None = None
        self._state = FcuBridgeState()

        device.connected_changed.connect(self._on_device_connected)
        device.splash_finished.connect(self._try_start)
        device.splash_finished.connect(self._on_splash_finished)
        device.button_pressed.connect(self._on_button_pressed)

        self._retry_timer = QTimer(self)
        self._retry_timer.setInterval(5000)
        self._retry_timer.timeout.connect(self._try_start)

    @property
    def state(self) -> FcuBridgeState:
        return self._state

    @property
    def is_running(self) -> bool:
        return self._state.running

    def start(self) -> None:
        self._try_start()
        if self._device.is_connected and not self.is_running:
            self._retry_timer.start()

    def stop(self) -> None:
        self._retry_timer.stop()
        worker = self._worker
        if worker is None:
            self._state = FcuBridgeState(running=False, message="Gestoppt")
            self.state_changed.emit(self._state)
            return
        stop_qthread_worker(worker)
        if self._worker is worker:
            self._worker = None
        self._state = FcuBridgeState(running=False, message="Gestoppt")
        self.state_changed.emit(self._state)

    @Slot(bool, str)
    def _on_device_connected(self, connected: bool, _label: str) -> None:
        if connected:
            _log.info("WinWing FCU Hardware verbunden: %s", _label)
            self.start()
        else:
            _log.info("WinWing FCU Hardware GETRENNT")
            self.stop()
            self._state = FcuBridgeState(running=False, message="FCU getrennt")
            self.state_changed.emit(self._state)

    @Slot()
    def _on_splash_finished(self) -> None:
        worker = self._worker
        if worker and worker.isRunning():
            worker.request_display_refresh()

    @Slot(str, bool)
    def _on_button_pressed(self, button_name: str, is_pressed: bool) -> None:
        worker = self._worker
        if worker and worker.isRunning():
            worker.submit_key(button_name, is_pressed)

    def _try_start(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        if self._worker is not None:
            safe_release_qthread(self._worker)
            self._worker = None
        if not self._device.is_connected:
            return
        if self._device.controller is None:
            return

        self._worker = FcuFenixBridgeWorker(
            device=self._device,
            settings=self._settings,
            parent=self,
        )
        from PySide6.QtCore import Qt
        self._worker.state_changed.connect(self._on_worker_state, Qt.ConnectionType.QueuedConnection)
        self._worker.log_message.connect(self.log_message, Qt.ConnectionType.QueuedConnection)
        self._worker.finished.connect(self._on_worker_finished, Qt.ConnectionType.QueuedConnection)
        self._worker.start()
        self._retry_timer.stop()

    def _on_worker_state(self, state: FcuBridgeState) -> None:
        self._state = state
        self.state_changed.emit(state)

    def _on_worker_finished(self) -> None:
        sender = self.sender()
        if sender is self._worker:
            self._worker = None
        self._state = FcuBridgeState(
            running=False,
            message=self._state.message if self._state.message else "Gestoppt",
        )
        self.state_changed.emit(self._state)
        if self._device.is_connected:
            self._retry_timer.start()
