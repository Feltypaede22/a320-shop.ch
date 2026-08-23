"""Bridge Winwing MCDU ↔ Fenix (display via EFB GraphQL, keys via SimConnect LVars)."""

from __future__ import annotations

import logging
import queue
import threading
import time
from dataclasses import dataclass

_log = logging.getLogger(__name__)



from PySide6.QtCore import QObject, QThread, QTimer, Signal, Slot



from app.models.mcdu import MCDUFrame

from app.models.mcdu_lamps import McduLampState

from app.services.fenix_efb_graphql import get_mcdu_efb_client
from app.services.fenix_mcdu_display import FenixMcduDisplayClient, fetch_mcdu_snapshot

from app.services.settings_manager import SettingsManager

from app.services.sim_backend.shared import release_shared_sim_backend
from app.services.pedestal_power import (
    pedestal_ac_bus_confirmed_off,
    pedestal_ac_bus_powered,
)

from app.services.mcdu_brightness import (
    compose_mcdu_backlight_targets,
    display_brightness_lvar,
    nudge_cdu_display_pwm,
    read_cdu_display_pwm,
)

from app.services.mcdu_key_map import cdu_index_for_mode, lvar_for_button
from app.services.mcdu_key_parser import KEY_SETTLE_DURATION_S

_KEY_PULSE_REFRACTORY_S: dict[str, float] = {
    "CLR": 0.18,
}
_DEFAULT_PULSE_REFRACTORY_S = 0.085

from app.services.winwing_hid_device import WinwingHidDevice
from app.utils.qthread_utils import safe_release_qthread, stop_qthread_worker

from app.services.winwing_mcdu import WinwingMcduController


class McduCacheLvarClient:
    """Nur WASM-Push-Cache — MCDU unabhängig von Serial-Bridge."""

    def get_fast(self, name: str, max_age: float = 0.04) -> float | None:
        from app.services.sim_backend.wasm_push import lvar_cache_get

        return lvar_cache_get(name, max_age=max_age if max_age > 0 else 999.0)


MCDU_WASM_LVARS: tuple[str, ...] = (
    "L:A_PED_LIGHTING_PEDESTAL",
    "N_BRIGHTNESS_ANNUNCIATORS",
    "L:A32NX_ELEC_AC_1_BUS_IS_POWERED",
    "L:A32NX_ELEC_AC_ESS_BUS_IS_POWERED",
    "L:A32NX_ELEC_AC_2_BUS_IS_POWERED",
    "L:B_ELEC_BUS_POWER_AC_1",
    "L:B_ELEC_BUS_POWER_AC_2",
    "L:B_ELEC_BUS_POWER_AC_ESS",
)

@dataclass

class McduBridgeState:

    running: bool = False

    display_connected: bool = False

    graphql_connected: bool = False

    msfs_connected: bool = False

    message: str = "Gestoppt"





class McduFenixBridgeWorker(QThread):

    state_changed = Signal(object)
    log_message = Signal(str, str)
    _end_splash = Signal()  # thread-safe: Signal löst end_splash_early() im Main-Thread aus



    def __init__(

        self,

        *,

        device: WinwingHidDevice,

        cdu_index: int = 1,

        settings: SettingsManager | None = None,

        parent=None,

    ) -> None:

        super().__init__(parent)

        self._device = device

        self._cdu_index = cdu_index

        self._settings = settings or SettingsManager()

        self._stop_event = threading.Event()

        self._key_queue: queue.SimpleQueue[tuple[str, bool]] = queue.SimpleQueue()

        self._display_client = FenixMcduDisplayClient(cdu_index=cdu_index)

        self._sim_backend = None

        self._lvar: McduCacheLvarClient | None = None
        self._sim_backend_acquired = False
        self._graphql = get_mcdu_efb_client()

        self._msfs_connected = False

        self._frame_lock = threading.Lock()
        self._display_send_lock = threading.Lock()
        self._display_stop = threading.Event()
        self._display_thread: threading.Thread | None = None

        self._pending_frame: MCDUFrame | None = None

        self._pending_lamps: McduLampState | None = None

        self._last_brightness_sync = 0.0

        self._brightness_interval_s = 0.35
        self._brightness_disabled = False
        self._ped_light_listener = None
        self._ped_bl_dirty = False
        self._display_bl_dirty = False

        self._logged_display_update = False
        self._logged_key_ok = False
        self._logged_gql_fail = False
        self._logged_gql_ok = False
        self._graphql_connected = False
        self._display_connected = False
        self._force_display_redraw = False
        self._last_good_frame: MCDUFrame | None = None
        self._splash_end_emitted = False
        self._last_key_warn_at = 0.0
        self._settle_until = 0.0
        self._display_quiet_until = 0.0
        self._last_display_send_at = 0.0
        self._last_frame_at = 0.0
        self._ac_power_state: bool | None = None
        self._display_hold_blank = False
        self._local_display_pwm = 255
        self._display_bl_manual_until = 0.0
        self._last_backlight: tuple[int, int, int] | None = None
        self._last_pulse_at: dict[str, float] = {}

        # Signal thread-sicher mit QTimer-Zugriff im Main-Thread verbinden
        self._end_splash.connect(self._device.end_splash_early)

    def request_display_redraw(self) -> None:
        self._force_display_redraw = True
        if self._last_good_frame is not None:
            with self._frame_lock:
                self._pending_frame = WinwingMcduController._clone_frame(
                    self._last_good_frame
                )

    def cold_resync(self, *, fetch_snapshot: bool = True) -> None:
        """Voller MCDU-Neustart nach main.py schließen/öffnen oder Splash-Ende."""
        controller = self._controller()
        if controller is not None and not self._device.splash_active:
            try:
                controller.prepare_display(force_reinit=True)
            except OSError:
                pass

        with self._frame_lock:
            self._pending_frame = None
        self._display_hold_blank = False
        self._logged_display_update = False
        self._last_backlight = None
        self._pending_lamps = None
        self._setup_mcdu_wasm_subscription()
        self._sync_brightness(force=True)

        if fetch_snapshot and self._last_good_frame is None:
            frame, lamps = fetch_mcdu_snapshot(self._cdu_index)
            if frame is not None:
                self._last_good_frame = WinwingMcduController._clone_frame(frame)
                with self._frame_lock:
                    self._pending_frame = frame
            if any(vars(lamps).values()):
                self._pending_lamps = lamps

        self.request_display_redraw()
        self._display_bl_dirty = True

    def extend_input_settle(self, seconds: float = 3.0) -> None:
        """Tasten nach Splash/Display-Init ignorieren (Geister-Eingaben)."""
        self._settle_until = max(self._settle_until, time.monotonic() + seconds)
        while True:
            try:
                self._key_queue.get_nowait()
            except queue.Empty:
                break



    def submit_key(self, button_name: str, is_pressed: bool) -> None:

        self._key_queue.put((button_name, is_pressed))



    def stop(self) -> None:

        self._stop_event.set()
        self._display_stop.set()



    def run(self) -> None:

        self._stop_event.clear()

        self._msfs_connected = False

        self._logged_display_update = False
        self._logged_key_ok = False
        self._logged_gql_fail = False
        self._logged_gql_ok = False
        self._graphql_connected = False
        self._display_connected = False
        self._splash_end_emitted = False
        self._last_good_frame = None
        self._last_key_warn_at = 0.0
        self._settle_until = time.monotonic() + KEY_SETTLE_DURATION_S
        self._last_pulse_at = {}
        self._last_any_pulse_at = 0.0
        self._graphql.ensure_running()

        self.state_changed.emit(
            McduBridgeState(
                running=True,
                message="Fenix Connect MCDU — verbinde Fenix EFB (Port 8083)…",
            )
        )



        display_thread = threading.Thread(

            target=self._display_client.listen,

            kwargs={

                "on_update": self._on_display_update,

                "stop_event": self._stop_event,

                "on_status": self._on_display_status,

                "on_lamps": self._on_lamps_update,

                "on_raw_xml": self._on_raw_xml,

            },

            daemon=True,

        )

        display_thread.start()

        self._display_stop.clear()
        self._display_thread = threading.Thread(
            target=self._display_sender_loop,
            daemon=True,
        )
        self._display_thread.start()

        if not self._device.splash_active:
            self.cold_resync(fetch_snapshot=True)

        try:

            self._setup_mcdu_wasm_subscription()
            from app.services.wasm_interface_service import WasmInterfaceService

            self._sim_backend = None
            self._sim_backend_acquired = False
            self._lvar = McduCacheLvarClient()
            self._msfs_connected = WasmInterfaceService.instance().is_connected
            self._setup_ped_light_listener()
            self._sync_brightness(force=True)

            backend_name = "wasm-cache (MCDU eigenständig)"

            self.state_changed.emit(

                McduBridgeState(

                    running=True,

                    msfs_connected=self._msfs_connected,

                    message=f"MCDU WASM ({backend_name}) — warte auf Fenix EFB…",

                )

            )

        except Exception as exc:

            self.log_message.emit(
                f"MSFS-Helligkeit nicht verfügbar: {exc}",
                "warn",
            )
            self.state_changed.emit(
                McduBridgeState(
                    running=True,
                    msfs_connected=False,
                    graphql_connected=self._graphql.is_connected,
                    display_connected=self._display_connected,
                    message="MCDU Tasten via Fenix EFB — MSFS optional für Helligkeit",
                )
            )



        try:

            while not self._stop_event.is_set():
                self._sync_graphql_status()
                self._poll_wasm_connection()
                self._process_keys()
                self._flush_lamps()

                now = time.monotonic()
                self._poll_ac_power(now)
                if self._ped_bl_dirty or self._display_bl_dirty:
                    self._ped_bl_dirty = False
                    self._display_bl_dirty = False
                    self._sync_brightness(force=True)
                    self._last_brightness_sync = now
                elif now - self._last_brightness_sync >= self._brightness_interval_s:
                    self._sync_brightness()
                    self._last_brightness_sync = now

                self.msleep(1)

        finally:
            self._stop_event.set()
            self._display_stop.set()
            if self._display_thread is not None:
                self._display_thread.join(timeout=3.0)
                self._display_thread = None

            display_thread.join(timeout=3.0)

            try:
                self._teardown_ped_light_listener()
            except Exception:
                pass
            if self._sim_backend_acquired:
                try:
                    release_shared_sim_backend()
                except Exception:
                    pass
            self._sim_backend = None
            self._lvar = None
            self._sim_backend_acquired = False

            self.state_changed.emit(

                McduBridgeState(running=False, message="Gestoppt")

            )



    def _sync_graphql_status(self) -> None:
        connected = self._graphql.is_connected
        if connected == self._graphql_connected:
            return
        self._graphql_connected = connected
        if connected:
            self._logged_gql_fail = False
            if not getattr(self, "_logged_gql_ok", False):
                self._logged_gql_ok = True
                self.log_message.emit("Fenix EFB GraphQL verbunden (Tasten aktiv)", "ok")
        message = (
            "Fenix EFB verbunden — warte auf Display…"
            if connected and not self._display_connected
            else (
                "Fenix EFB nicht erreichbar — Fenix A320 in MSFS laden"
                if not connected
                else "Fenix MCDU aktiv"
            )
        )
        self.state_changed.emit(
            McduBridgeState(
                running=True,
                display_connected=self._display_connected,
                graphql_connected=connected,
                msfs_connected=self._msfs_connected,
                message=message,
            )
        )

    def _process_keys(self) -> None:
        if self._device.splash_active or not getattr(self._device, "_keys_enabled", True):
            while True:
                try:
                    self._key_queue.get_nowait()
                except queue.Empty:
                    break
            return
        if time.monotonic() < self._settle_until:
            while True:
                try:
                    self._key_queue.get_nowait()
                except queue.Empty:
                    break
            return

        while True:
            try:
                button_name, is_pressed = self._key_queue.get_nowait()
            except queue.Empty:
                break

            switch = lvar_for_button(button_name, cdu_index=self._cdu_index)
            if switch is None:
                _log.info("MCDU Taste KEIN MAPPING: %s", button_name)
                continue

            if not is_pressed:
                continue

            now = time.monotonic()
            key_upper = button_name.strip().upper()
            refractory = _KEY_PULSE_REFRACTORY_S.get(
                key_upper, _DEFAULT_PULSE_REFRACTORY_S
            )
            last_same = self._last_pulse_at.get(button_name, 0.0)
            if now - last_same < refractory:
                continue

            if key_upper in ("BRT", "DIM"):
                self._nudge_display_brightness(brighter=key_upper == "BRT")

            self._last_pulse_at[button_name] = now
            self._graphql.pulse_switch_async(switch)
            self._display_quiet_until = max(
                self._display_quiet_until, now + 0.03
            )
            if not self._logged_key_ok:
                self._logged_key_ok = True
                _log.info(
                    "MCDU Taste → Fenix: %s -> %s",
                    button_name,
                    switch,
                )



    def _nudge_display_brightness(self, *, brighter: bool) -> None:
        controller = self._controller()
        if controller is None:
            return
        now = time.monotonic()
        current = self._local_display_pwm
        if now >= self._display_bl_manual_until and self._lvar is not None:
            current = read_cdu_display_pwm(
                self._lvar, cdu_index=self._cdu_index, max_age=0.0
            )
        new_display = nudge_cdu_display_pwm(current, brighter=brighter)
        self._local_display_pwm = new_display
        self._display_bl_manual_until = now + 4.0
        keyboard = 255
        annun = 255
        if self._last_backlight is not None:
            keyboard = self._last_backlight[1]
            annun = self._last_backlight[2]
        elif self._lvar is not None:
            targets = compose_mcdu_backlight_targets(
                self._lvar, cdu_index=self._cdu_index, max_age=0.25
            )
            if targets is not None:
                keyboard, _, annun = targets
        try:
            controller.apply_backlight_state(
                keyboard=keyboard,
                display=new_display,
                leds=annun,
                force=True,
            )
            self._last_backlight = (new_display, keyboard, annun)
        except (OSError, RuntimeError):
            pass

    def _controller(self) -> WinwingMcduController | None:

        return self._device.controller



    def _display_sender_loop(self) -> None:
        while not self._display_stop.is_set():
            if self._device.shutting_down:
                self._display_stop.wait(0.02)
                continue
            pending_frame = None
            with self._frame_lock:
                if self._pending_frame is not None:
                    pending_frame = self._pending_frame

            if self._device.splash_active:
                if pending_frame is not None and not self._splash_end_emitted:
                    self._splash_end_emitted = True
                    self._end_splash.emit()
                self._display_stop.wait(0.02)
                continue

            if self._display_hold_blank and not self._fenix_display_live():
                self._display_stop.wait(0.05)
                continue

            with self._frame_lock:
                frame = self._pending_frame
                self._pending_frame = None

            if frame is None:
                self._display_stop.wait(0.003)
                continue

            controller = self._controller()
            if controller is None:
                continue

            now = time.monotonic()
            min_gap = 0.003 if now < self._display_quiet_until else 0.002
            if now - self._last_display_send_at < min_gap:
                with self._frame_lock:
                    self._pending_frame = frame
                self._display_stop.wait(0.002)
                continue

            force = self._force_display_redraw
            if force:
                self._force_display_redraw = False

            with self._display_send_lock:
                try:
                    reports = controller.update_screen(frame, force=force)
                    self._last_display_send_at = now
                    if reports and not self._logged_display_update:
                        self._logged_display_update = True
                        _log.info("MCDU Display: ersten %d F2-Pakete an Hardware gesendet", reports)
                        self.log_message.emit(
                            f"Fenix Display → MCDU aktiv ({reports} F2-Pakete)",
                            "ok",
                        )
                except (OSError, RuntimeError) as exc:
                    _log.error("MCDU Display FEHLER: %s", exc)
                    self.log_message.emit(f"Display-Update: {exc}", "error")
                    self._display_connected = False
                    if "HID write failed" in str(exc):
                        try:
                            self._device.end_splash_early()
                        except Exception:
                            pass
                        self._force_display_redraw = True
                    self._display_stop.wait(0.25)



    def _flush_lamps(self) -> None:

        controller = self._controller()

        if controller is None or self._pending_lamps is None:

            return



        lamps = self._pending_lamps

        self._pending_lamps = None

        try:

            controller.apply_lamps(lamps)

        except (OSError, RuntimeError) as exc:

            self.log_message.emit(f"LED-Update: {exc}", "error")



    def _fenix_display_live(self) -> bool:
        if self._display_connected:
            return True
        return time.monotonic() - self._last_frame_at < 3.0

    def _mcdu_ac_powered(self) -> bool:
        if self._lvar is None:
            return True
        if pedestal_ac_bus_powered(self._lvar):
            return True
        return not pedestal_ac_bus_confirmed_off(self._lvar)

    def _blank_mcdu_for_ac_off(self) -> None:
        controller = self._controller()
        if controller is None:
            return
        self._display_hold_blank = True
        with self._frame_lock:
            self._pending_frame = None
        self._pending_lamps = None
        try:
            controller.apply_backlight_state(
                keyboard=0, display=0, leds=0, force=True
            )
            controller.update_screen(MCDUFrame.blank(), force=True)
            controller.apply_lamps(McduLampState(), force=True)
        except (OSError, RuntimeError):
            pass
        self._last_backlight = (0, 0, 0)

    def _poll_ac_power(self, now: float) -> None:
        if self._lvar is None:
            return
        powered = self._mcdu_ac_powered()
        previous = self._ac_power_state
        if previous is not None and previous != powered:
            quiet_until = now + 2.5
            self._settle_until = max(self._settle_until, quiet_until)
            self._display_quiet_until = quiet_until
            if not powered and not self._fenix_display_live():
                self._blank_mcdu_for_ac_off()
            elif powered or self._fenix_display_live():
                self._display_hold_blank = False
                self._local_display_pwm = max(self._local_display_pwm, 255)
                self._last_backlight = None
                self._force_display_redraw = True
            self._sync_brightness(force=True)
        self._ac_power_state = powered

    def _resolve_display_pwm(self, sim_pwm: int) -> int:
        if sim_pwm > 0:
            return sim_pwm
        if self._local_display_pwm > 0:
            return self._local_display_pwm
        return 255

    def _setup_mcdu_wasm_subscription(self) -> None:
        from app.services.wasm_interface_service import WasmInterfaceService

        names = list(MCDU_WASM_LVARS)
        names.append(f"N_CDU{self._cdu_index}_BRIGHTNESS")
        iface = WasmInterfaceService.instance()
        if iface.is_connected:
            iface.subscribe_lvars(names, live_names=set(names))

    def _setup_ped_light_listener(self) -> None:
        from app.services.sim_backend.wasm_push import add_lvar_listener

        if self._ped_light_listener is not None:
            return

        def _on_ped_light(name: str, _value: float) -> None:
            upper = name.upper()
            if "A_PED_LIGHTING_PEDESTAL" in upper:
                self._ped_bl_dirty = True
            if f"N_CDU{self._cdu_index}_BRIGHTNESS" in upper:
                self._display_bl_dirty = True

        add_lvar_listener(_on_ped_light)
        self._ped_light_listener = _on_ped_light

    def _teardown_ped_light_listener(self) -> None:
        from app.services.sim_backend.wasm_push import remove_lvar_listener

        if self._ped_light_listener is not None:
            remove_lvar_listener(self._ped_light_listener)
            self._ped_light_listener = None

    def _sync_brightness(self, *, force: bool = False) -> None:
        controller = self._controller()
        if controller is None:
            return

        display_live = self._fenix_display_live()
        ac_powered = self._mcdu_ac_powered()

        if not ac_powered and not display_live:
            target = (0, 0, 0)
        elif self._lvar is None:
            display_pwm = self._resolve_display_pwm(255 if display_live else 0)
            keyboard = 255 if ac_powered else 0
            annun = 255 if ac_powered else 0
            target = (display_pwm, keyboard, annun)
        else:
            display, keyboard, annun = compose_mcdu_backlight_targets(
                self._lvar, cdu_index=self._cdu_index, max_age=0.25
            )
            manual_display = time.monotonic() < self._display_bl_manual_until
            if display > 0 and not manual_display:
                self._local_display_pwm = int(display)
            if display_live:
                if manual_display:
                    display_pwm = self._local_display_pwm
                elif display > 0:
                    display_pwm = int(display)
                else:
                    display_pwm = max(self._local_display_pwm, 255)
            else:
                display_pwm = 0
            if not ac_powered:
                keyboard = 0
                annun = 0
            target = (display_pwm, keyboard, annun)

        if not force and self._last_backlight == target:
            return

        self._last_backlight = target

        try:
            controller.apply_backlight_state(
                keyboard=target[1],
                display=target[0],
                leds=target[2],
                force=force,
            )
        except (OSError, RuntimeError):
            pass

    def _on_raw_xml(self, xml_snippet: str) -> None:
        if not getattr(self, "_logged_xml_gui", False):
            self._logged_xml_gui = True
            safe = xml_snippet.replace("\n", " ").replace("\r", "")[:120]
            self.log_message.emit(f"MCDU Display-Daten empfangen ({safe}…)", "ok")

    def _poll_wasm_connection(self) -> None:
        from app.services.wasm_interface_service import WasmInterfaceService

        connected = WasmInterfaceService.instance().is_connected
        if connected == self._msfs_connected:
            return
        self._msfs_connected = connected
        if connected:
            self._msfs_connected = True
            self._setup_mcdu_wasm_subscription()
            self._sync_brightness(force=True)
            self.cold_resync(fetch_snapshot=False)

    def _on_display_update(self, frame: MCDUFrame) -> None:
        self._last_frame_at = time.monotonic()
        self._display_hold_blank = False
        self._local_display_pwm = max(self._local_display_pwm, 255)
        self._last_good_frame = WinwingMcduController._clone_frame(frame)
        if self._device.splash_active and not self._splash_end_emitted:
            self._splash_end_emitted = True
            self._end_splash.emit()
            self.extend_input_settle(0.15)
        with self._frame_lock:
            self._pending_frame = frame
        self._display_bl_dirty = True



    def _on_lamps_update(self, lamps: McduLampState) -> None:
        if not self._mcdu_ac_powered():
            return

        self._pending_lamps = lamps



    def _on_display_status(self, message: str) -> None:
        lowered = message.lower()
        connected = "display verbunden" in lowered or (
            "verbunden" in lowered and "nicht erreichbar" not in lowered
        )
        self._display_connected = connected
        if connected:
            self.cold_resync(fetch_snapshot=self._last_good_frame is None)
        self.state_changed.emit(
            McduBridgeState(
                running=True,
                display_connected=connected,
                graphql_connected=self._graphql_connected,
                msfs_connected=self._msfs_connected,
                message=message,
            )
        )





class McduFenixBridge(QObject):

    state_changed = Signal(object)

    log_message = Signal(str, str)



    def __init__(

        self,

        device: WinwingHidDevice,

        settings: SettingsManager | None = None,

        parent=None,

    ) -> None:

        super().__init__(parent)

        self._settings = settings or SettingsManager()

        self._device = device

        self._worker: McduFenixBridgeWorker | None = None

        self._state = McduBridgeState()

        self._cdu_index = 1



        device.connected_changed.connect(self._on_device_connected)

        device.splash_finished.connect(self._on_device_splash_finished)

        device.key_pressed.connect(self._on_key_pressed)



        self._retry_timer = QTimer(self)

        self._retry_timer.setInterval(5000)

        self._retry_timer.timeout.connect(self._try_start)



    @property

    def state(self) -> McduBridgeState:

        return self._state



    @property

    def is_running(self) -> bool:

        return self._state.running



    def start(self) -> None:

        self._try_start()
        worker = self._worker
        if worker and worker.isRunning() and not self._device.splash_active:
            worker.cold_resync(fetch_snapshot=True)

        if self._device.is_connected and not self.is_running:

            self._retry_timer.start()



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

        self._cdu_index = self._detect_cdu_index()

        self._worker = McduFenixBridgeWorker(

            device=self._device,

            cdu_index=self._cdu_index,

            settings=self._settings,

            parent=self,

        )

        from PySide6.QtCore import Qt
        self._worker.state_changed.connect(self._on_worker_state, Qt.ConnectionType.QueuedConnection)
        self._worker.log_message.connect(self.log_message, Qt.ConnectionType.QueuedConnection)
        self._worker.finished.connect(self._on_worker_finished, Qt.ConnectionType.QueuedConnection)

        self._worker.start()

        self._retry_timer.stop()



    def stop(self) -> None:

        self._retry_timer.stop()

        worker = self._worker

        if worker is None:
            self._state = McduBridgeState(running=False, message="Gestoppt")
            self.state_changed.emit(self._state)
            return

        stop_qthread_worker(worker)

        if self._worker is worker:
            self._worker = None

        self._state = McduBridgeState(running=False, message="Gestoppt")

        self.state_changed.emit(self._state)



    @Slot(bool, str)

    def _on_device_connected(self, connected: bool, _label: str) -> None:

        if connected:
            _log.info("WinWing MCDU Hardware verbunden: %s", _label)
            self.start()

        else:
            _log.info("WinWing MCDU Hardware GETRENNT")
            self.stop()

            self._state = McduBridgeState(running=False, message="MCDU getrennt")

            self.state_changed.emit(self._state)



    @Slot()
    def _on_device_splash_finished(self) -> None:
        worker = self._worker
        if worker and worker.isRunning():
            worker.extend_input_settle(KEY_SETTLE_DURATION_S)
            worker.cold_resync(fetch_snapshot=True)

    @Slot(str, bool)

    def _on_key_pressed(self, button_name: str, is_pressed: bool) -> None:

        if self._device.splash_active or not getattr(self._device, "_keys_enabled", True):
            return

        worker = self._worker

        if worker and worker.isRunning():

            worker.submit_key(button_name, is_pressed)



    def _on_worker_state(self, state: McduBridgeState) -> None:

        self._state = state

        self.state_changed.emit(state)



    def _on_worker_finished(self) -> None:

        sender = self.sender()

        if sender is self._worker:

            self._worker = None

        self._state = McduBridgeState(

            running=False,

            message=self._state.message if self._state.message else "Gestoppt",

        )

        self.state_changed.emit(self._state)

        if self._device.is_connected:

            self._retry_timer.start()



    def _detect_cdu_index(self) -> int:

        return cdu_index_for_mode(self._device.device_mode)


