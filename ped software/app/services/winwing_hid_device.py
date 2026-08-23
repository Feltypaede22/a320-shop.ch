"""USB-HID transport for Winwing MCDU (VID 0x4098 / PID 0xBB36 CAPTAIN)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import threading
import time
from threading import Lock

from PySide6.QtCore import QObject, QThread, QTimer, Signal, Slot

try:
    import hid
except ImportError:
    hid = None

from app.models.mcdu import MCDUFrame
from app.services.mcdu_input_debug import McduInputDebugger
from app.services.mcdu_key_parser import McduKeyParser, KEY_SETTLE_DURATION_S
from app.services.mcdu_splash import DEFAULT_SPLASH_LINES, SPLASH_COLOR
from app.services.winwing_hid_transport import (
    MAX_HID_READ_ERRORS,
    WinwingHidTransport,
    safe_hid_enumerate,
)
from app.services.winwing_mcdu import (
    HID_REPORT_SIZE,
    SPLASH_DURATION_S,
    WINWING_MCDU_PID_CAPTAIN,
    WINWING_MCDU_PRODUCT_IDS,
    WINWING_MCDU_USAGE,
    WINWING_MCDU_USAGE_PAGE,
    WINWING_MCDU_VID,
    WinwingMcduController,
)


@dataclass(frozen=True)
class HidDeviceInfo:
    path: bytes
    manufacturer: str
    product: str
    vid: int
    pid: int
    mode: str = ""
    interface_number: int = -1
    usage_page: int = 0
    usage: int = 0

    @property
    def label(self) -> str:
        name = self.product or self.manufacturer or "Winwing MCDU"
        if self.mode:
            return f"{name} [{self.mode}, IF {self.interface_number}, PID {self.pid:04X}]"
        return f"{name} [IF {self.interface_number}, PID {self.pid:04X}]"


class WinwingHidReader(QThread):
    report_received = Signal(bytes)
    error_occurred = Signal(str)

    def __init__(self, transport: WinwingHidTransport, parent=None) -> None:
        super().__init__(parent)
        self._transport = transport
        self._running = False

    def run(self) -> None:
        self._running = True
        consecutive_errors = 0
        while self._running:
            try:
                data = self._transport.read(timeout_ms=1)
                consecutive_errors = 0
            except OSError as exc:
                consecutive_errors += 1
                if consecutive_errors >= MAX_HID_READ_ERRORS:
                    self.error_occurred.emit(
                        f"HID-Verbindung verloren ({exc}) — USB-Kabel/Hub prüfen"
                    )
                    break
                self.msleep(200)
                continue
            if not data:
                continue
            self.report_received.emit(bytes(data))

    def stop(self) -> None:
        self._running = False
        if not self.wait(3000):
            self.terminate()
            self.wait(1000)


class WinwingHidDevice(QObject):
    debug_message = Signal(str)
    key_pressed = Signal(str, bool)
    connected_changed = Signal(bool, str)
    splash_finished = Signal()
    display_init_finished = Signal()
    error_occurred = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._splash_provider: Callable[[], tuple[list[str], int]] | None = None
        self._transport = WinwingHidTransport()
        self._reader: WinwingHidReader | None = None
        self._controller: WinwingMcduController | None = None
        self._connected = False
        self._splash_active = False
        self._label = ""
        self._device_path: bytes | None = None
        self._device_mode = ""
        self._write_lock = Lock()
        self._input_debug = McduInputDebugger(on_line=self._emit_debug)
        self._key_parser = McduKeyParser()
        self._input_mute_until = 0.0
        self._keys_enabled = False
        self._debug_input = False
        self._shutting_down = False
        self._power_off_done = False
        self._had_session = False
        self._quick_splash = False
        self._splash_timer = QTimer(self)
        self._splash_timer.setSingleShot(True)
        self._splash_timer.timeout.connect(self._finish_swiss_splash)
        from PySide6.QtCore import Qt
        self.display_init_finished.connect(
            self._on_display_init_finished, Qt.ConnectionType.QueuedConnection
        )

    @property
    def is_connected(self) -> bool:
        return self._connected

    @property
    def has_live_session(self) -> bool:
        return bool(
            self._connected
            or self._controller is not None
            or self._transport.is_open
        )

    @property
    def controller(self) -> WinwingMcduController | None:
        return self._controller

    @property
    def device_path(self) -> bytes | None:
        return self._device_path

    @property
    def device_mode(self) -> str:
        return self._device_mode

    @property
    def splash_active(self) -> bool:
        return self._splash_active

    @property
    def shutting_down(self) -> bool:
        return self._shutting_down

    @property
    def keys_settling(self) -> bool:
        return self._key_parser.is_settling

    @Slot()
    def end_splash_early(self) -> None:
        """Splash sofort beenden wenn Live-Daten bereit sind (thread-safe via Signal)."""
        if not self._splash_active:
            return
        self._splash_timer.stop()
        # Fenix-Frame folgt direkt — Display nicht leeren (sonst schwarzer Screen).
        self._finish_swiss_splash(clear_display=False)

    def set_splash_provider(
        self,
        provider: Callable[[], tuple[list[str], int]] | None,
    ) -> None:
        self._splash_provider = provider

    @staticmethod
    def hid_available() -> bool:
        return hid is not None

    @staticmethod
    def list_devices(vid: int = WINWING_MCDU_VID) -> list[HidDeviceInfo]:
        if hid is None:
            return []

        candidates: list[HidDeviceInfo] = []
        seen_paths: set[bytes] = set()

        for entry in safe_hid_enumerate(vid, 0):
            path = entry.get("path")
            if not path or path in seen_paths:
                continue

            pid = entry.get("product_id", 0)
            product = entry.get("product_string") or ""
            mode = WINWING_MCDU_PRODUCT_IDS.get(pid, "")
            is_mcdu = bool(mode) or "MCDU" in product.upper()
            if not is_mcdu:
                continue

            usage_page = entry.get("usage_page", 0)
            usage = entry.get("usage", 0)
            interface_number = entry.get("interface_number", -1)

            seen_paths.add(path)
            candidates.append(
                HidDeviceInfo(
                    path=path,
                    manufacturer=entry.get("manufacturer_string") or "",
                    product=product,
                    vid=entry.get("vendor_id", 0),
                    pid=pid,
                    mode=mode,
                    interface_number=interface_number,
                    usage_page=usage_page,
                    usage=usage,
                )
            )

        def sort_key(item: HidDeviceInfo) -> tuple:
            preferred_usage = item.usage_page == WINWING_MCDU_USAGE_PAGE and (
                item.usage == WINWING_MCDU_USAGE
            )
            return (
                0 if item.pid == WINWING_MCDU_PID_CAPTAIN else 1,
                0 if preferred_usage else 1,
                item.interface_number,
                item.product,
            )

        return sorted(candidates, key=sort_key)

    def open_device(
        self,
        device_path: bytes | None = None,
        *,
        vid: int = WINWING_MCDU_VID,
        pid: int = 0,
    ) -> None:
        if hid is None:
            raise RuntimeError(
                "hidapi fehlt. Installiere mit: pip install hidapi"
            )

        self._power_off_done = False
        self._shutting_down = False
        self.close_device()

        candidates = self._resolve_connect_candidates(device_path, vid, pid)
        if not candidates:
            raise RuntimeError("Kein Winwing MCDU HID-Interface gefunden")

        last_error: Exception | None = None
        for candidate in candidates:
            try:
                self._open_candidate(candidate)
                return
            except OSError as exc:
                last_error = exc
                self._emit_debug(f"Interface fehlgeschlagen: {exc}")

        if last_error:
            raise last_error
        raise RuntimeError("MCDU-Verbindung fehlgeschlagen")

    def _open_candidate(self, candidate: HidDeviceInfo) -> None:
        reader: WinwingHidReader | None = None
        try:
            transport_state = self._transport.open(candidate.path)

            self._device_path = candidate.path
            self._device_mode = candidate.mode
            self._input_debug.reset()
            self._key_parser.reset()
            self._input_mute_until = time.monotonic() + 2.0
            self._keys_enabled = False
            self._controller = WinwingMcduController(write_report=self._write_report)

            self._emit_debug(
                "HID geöffnet: "
                f"Backend={transport_state.backend}, "
                f"Write={transport_state.write_encoding.value}, "
                f"In={transport_state.input_report_length}B, "
                f"Out={transport_state.output_report_length}B, "
                f"IF={candidate.interface_number}"
            )

            reader = WinwingHidReader(self._transport, parent=self)
            from PySide6.QtCore import Qt
            reader.report_received.connect(self._on_report, Qt.ConnectionType.QueuedConnection)
            reader.error_occurred.connect(self._on_reader_error, Qt.ConnectionType.QueuedConnection)
            reader.start()
            self._reader = reader

            self._label = candidate.product or candidate.manufacturer or "Winwing MCDU"
            if candidate.mode:
                self._label = f"{self._label} [{candidate.mode}]"
            self._connected = True
            self._quick_splash = bool(self._had_session)
            self._had_session = True
            self.connected_changed.emit(True, self._label)

            splash_lines, splash_color = self._resolve_splash_config()
            threading.Thread(
                target=self._run_display_init,
                args=(splash_lines, splash_color),
                daemon=True,
                name="mcdu-hid-init",
            ).start()
        except OSError as exc:
            if reader is not None:
                reader.stop()
            self._reader = None
            self._controller = None
            self._transport.close()
            self._connected = False
            self._device_path = None
            self._device_mode = ""
            raise OSError(f"{candidate.label}: {exc}") from exc

    def _finish_swiss_splash(self, *, clear_display: bool = True) -> None:
        controller = self._controller
        if controller is None:
            self._splash_active = False
            return
        try:
            if clear_display:
                reports = controller.end_swiss_splash()
            else:
                reports = 0
            self._emit_debug(
                f"SWISS-Splash beendet ({reports} F2-Pakete"
                f"{', leer' if clear_display else ', Fenix übernimmt'})"
            )
        except OSError as exc:
            self.error_occurred.emit(f"SWISS-Splash beenden: {exc}")
        self._splash_active = False
        self._key_parser.reset()
        self._key_parser.begin_settling(KEY_SETTLE_DURATION_S)
        self._input_mute_until = time.monotonic() + KEY_SETTLE_DURATION_S
        self._keys_enabled = True
        self.splash_finished.emit()

    def _resolve_splash_config(self) -> tuple[list[str], int]:
        if self._splash_provider is not None:
            lines, color = self._splash_provider()
            if lines:
                return list(lines), int(color) if color is not None else SPLASH_COLOR
        return list(DEFAULT_SPLASH_LINES), SPLASH_COLOR

    def _run_display_init(
        self,
        splash_lines: list[str] | None,
        splash_color: int | None,
    ) -> None:
        if self._shutting_down:
            return
        controller = self._controller
        if controller is None:
            return
        try:
            controller.prepare_display()
            controller.update_screen(MCDUFrame.blank(), force=True)
            controller.send_splash(
                splash_lines or list(DEFAULT_SPLASH_LINES),
                color=splash_color if splash_color is not None else SPLASH_COLOR,
            )
            self._pending_splash = (splash_lines, splash_color)
            self.display_init_finished.emit()
        except OSError as exc:
            self.error_occurred.emit(f"MCDU Display-Init: {exc}")

    @Slot()
    def _on_display_init_finished(self) -> None:
        if self._shutting_down:
            return
        controller = self._controller
        if controller is None or not self._connected:
            return
        self._splash_active = True
        try:
            if self._quick_splash:
                self._quick_splash = False
                self._emit_debug("Start-Splash übersprungen (Reconnect → Fenix)")
                QTimer.singleShot(80, lambda: self._finish_swiss_splash(clear_display=False))
                return
            self._emit_debug(
                f"Start-Splash aktiv ({int(SPLASH_DURATION_S)}s)"
            )
            self._splash_timer.start(int(SPLASH_DURATION_S * 1000))
        except OSError as exc:
            self.error_occurred.emit(f"MCDU Splash: {exc}")

    def close_device(self) -> None:
        self._splash_timer.stop()
        self._splash_active = False
        self._keys_enabled = False
        controller = self._controller
        if controller is not None:
            try:
                controller.update_screen(MCDUFrame.blank(), force=True)
            except OSError:
                pass
        if self._reader:
            self._reader.stop()
            self._reader = None

        self._transport.close()
        self._controller = None
        self._device_path = None
        self._device_mode = ""
        if self._connected:
            self._connected = False
            self.connected_changed.emit(False, "")
            self._label = ""

    def power_off(self) -> None:
        if getattr(self, "_power_off_done", False):
            return
        self._shutting_down = True
        self._power_off_done = True
        self._splash_timer.stop()
        self._splash_active = False
        self._keys_enabled = False
        if self._reader:
            self._reader.stop()
            self._reader = None
        controller = self._controller
        if controller:
            try:
                controller.power_off()
            except OSError:
                pass
        self.close_device()

    def shutdown(self, *, force: bool = False) -> None:
        if force:
            self._power_off_done = False
        self.power_off()

    @staticmethod
    def _resolve_connect_candidates(
        device_path: bytes | None,
        vid: int,
        pid: int,
    ) -> list[HidDeviceInfo]:
        devices = WinwingHidDevice.list_devices(vid)
        if device_path is not None:
            selected = [item for item in devices if item.path == device_path]
            return selected or [
                HidDeviceInfo(
                    path=device_path,
                    manufacturer="",
                    product="Winwing MCDU",
                    vid=vid,
                    pid=pid,
                    mode=WINWING_MCDU_PRODUCT_IDS.get(pid, ""),
                )
            ]

        if pid:
            devices = [item for item in devices if item.pid == pid] or devices

        preferred = next(
            (item for item in devices if item.pid == WINWING_MCDU_PID_CAPTAIN),
            None,
        )
        if preferred:
            return [preferred] + [item for item in devices if item is not preferred]
        return devices

    def _write_report(self, payload: bytes) -> None:
        if not self._transport.is_open:
            return

        if payload and payload[0] in (0xF0, 0xF2):
            # Display-Pakete erzeugen oft Matrix-Rauschen auf der Tastatur-Matrix.
            self._input_mute_until = max(
                self._input_mute_until,
                time.monotonic() + 0.06,
            )

        with self._write_lock:
            last_exc: Exception | None = None
            for attempt in range(4):
                try:
                    written = self._transport.write_packet(payload)
                except RuntimeError as exc:
                    last_exc = exc
                    written = -1
                except OSError as exc:
                    last_exc = exc
                    written = -1
                if written >= 0:
                    return
                if attempt < 3:
                    time.sleep(0.025 * (attempt + 1))
            if last_exc is not None:
                self.error_occurred.emit(f"HID write failed: {last_exc}")
                raise OSError(str(last_exc)) from last_exc
            raise OSError(f"HID write failed (return code {written})")

    def _on_report(self, report: bytes) -> None:
        if self._debug_input:
            self._input_debug.debug_input_report(report)

        if (
            not self._keys_enabled
            or self._splash_active
            or time.monotonic() < self._input_mute_until
        ):
            return

        for event in self._key_parser.parse(report):
            self.key_pressed.emit(event.label, event.is_pressed)

    def _emit_debug(self, message: str) -> None:
        self.debug_message.emit(message)

    def _on_reader_error(self, message: str) -> None:
        self.error_occurred.emit(message)
        self.close_device()
