"""USB-HID für WinWing FCU / EFIS (Autopilot)."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from threading import Lock

_log = logging.getLogger(__name__)

from PySide6.QtCore import QObject, QThread, QTimer, Signal

try:
    import hid
except ImportError:
    hid = None

from app.services.fcu_key_parser import FcuKeyParser
from app.services.winwing_fcu_constants import (
    FCU_DEVICE_PROFILES,
    FCU_PRODUCT_IDS,
    FCU_ROLE_BY_PID,
    FcuDeviceProfile,
    SPLASH_DURATION_S,
    WINWING_FCU_PID_EFIS_BOTH,
    WINWING_VID,
)
from app.services.winwing_fcu_controller import WinwingFcuController
from app.services.winwing_hid_device import HidDeviceInfo, WinwingHidReader
from app.services.winwing_hid_transport import WinwingHidTransport, safe_hid_enumerate


@dataclass(frozen=True)
class FcuSplashText:
    speed: str = "888"
    heading: str = "888"
    altitude: str = "88888"
    vertical_speed: str = "8888"


class WinwingFcuDevice(QObject):
    debug_message = Signal(str)
    button_pressed = Signal(str, bool)
    connected_changed = Signal(bool, str)
    splash_finished = Signal()
    error_occurred = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._transport = WinwingHidTransport()
        self._reader: WinwingHidReader | None = None
        self._controller: WinwingFcuController | None = None
        self._connected = False
        self._splash_active = False
        self._label = ""
        self._device_mode = ""
        self._device_path: bytes | None = None
        self._pid = 0
        self._write_lock = Lock()
        self._logged_write = False
        self._power_off_done = False
        self._key_parser = FcuKeyParser()
        self._splash_text = FcuSplashText()
        self._splash_timer = QTimer(self)
        self._splash_timer.setSingleShot(True)
        self._splash_timer.timeout.connect(self._finish_splash)

    @property
    def is_connected(self) -> bool:
        return self._connected

    @property
    def controller(self) -> WinwingFcuController | None:
        return self._controller

    @property
    def device_path(self) -> bytes | None:
        return self._device_path

    @property
    def pid(self) -> int:
        return self._pid

    @property
    def device_mode(self) -> str:
        return self._device_mode

    @property
    def splash_active(self) -> bool:
        return self._splash_active

    def set_splash_text(self, splash: FcuSplashText) -> None:
        self._splash_text = splash

    @staticmethod
    def hid_available() -> bool:
        return hid is not None

    @staticmethod
    def list_devices(vid: int = WINWING_VID) -> list[HidDeviceInfo]:
        if hid is None:
            return []

        candidates: list[HidDeviceInfo] = []
        seen_paths: set[bytes] = set()
        for entry in safe_hid_enumerate(vid, 0):
            path = entry.get("path")
            if not path or path in seen_paths:
                continue
            pid = entry.get("product_id", 0)
            if pid not in FCU_PRODUCT_IDS:
                continue
            seen_paths.add(path)
            product = entry.get("product_string") or ""
            candidates.append(
                HidDeviceInfo(
                    path=path,
                    manufacturer=entry.get("manufacturer_string") or "",
                    product=product or FCU_PRODUCT_IDS[pid],
                    vid=entry.get("vendor_id", 0),
                    pid=pid,
                    mode=FCU_ROLE_BY_PID.get(pid, FCU_PRODUCT_IDS.get(pid, "FCU")),
                    interface_number=entry.get("interface_number", -1),
                    usage_page=entry.get("usage_page", 0),
                    usage=entry.get("usage", 0),
                )
            )

        def sort_key(item: HidDeviceInfo) -> tuple:
            priority = {
                WINWING_FCU_PID_EFIS_BOTH: 0,
            }
            return (priority.get(item.pid, 1), item.product)

        return sorted(candidates, key=sort_key)

    def open_device(self, device_path: bytes | None = None) -> None:
        if hid is None:
            raise RuntimeError("hidapi fehlt. Installiere mit: pip install hidapi")

        self.close_device()
        devices = self.list_devices()
        if device_path is not None:
            candidates = [item for item in devices if item.path == device_path]
            if not candidates:
                candidates = [
                    HidDeviceInfo(
                        path=device_path,
                        manufacturer="",
                        product="WinWing FCU",
                        vid=WINWING_VID,
                        pid=0,
                    )
                ]
        else:
            candidates = devices

        if not candidates:
            raise RuntimeError("Kein WinWing FCU/EFIS gefunden")

        last_error: Exception | None = None
        for candidate in candidates:
            try:
                self._open_candidate(candidate)
                return
            except OSError as exc:
                last_error = exc
                self._emit_debug(f"Verbindung fehlgeschlagen: {exc}")

        if last_error:
            raise last_error
        raise RuntimeError("FCU-Verbindung fehlgeschlagen")

    def _open_candidate(self, candidate: HidDeviceInfo) -> None:
        reader: WinwingHidReader | None = None
        try:
            transport_state = self._transport.open(candidate.path)
            profile = FCU_DEVICE_PROFILES.get(
                candidate.pid,
                FcuDeviceProfile(candidate.pid, "FCU"),
            )
            self._device_path = candidate.path
            self._pid = candidate.pid
            self._power_off_done = False
            self._controller = WinwingFcuController(
                write_report=self._write_report,
                profile=profile,
            )

            self._emit_debug(
                "HID geöffnet: "
                f"Backend={transport_state.backend}, "
                f"PID={candidate.pid:04X}, "
                f"Profil={profile.label}, "
                f"InRpt={transport_state.input_report_length}, "
                f"OutRpt={transport_state.output_report_length}"
            )
            _log.info(
                "FCU HID Caps: Backend=%s InRpt=%d OutRpt=%d",
                transport_state.backend,
                transport_state.input_report_length,
                transport_state.output_report_length,
            )

            reader = WinwingHidReader(self._transport, parent=self)
            reader.report_received.connect(self._on_report)
            reader.error_occurred.connect(self._on_reader_error)
            reader.start()
            self._reader = reader

            controller = self._controller
            controller.prepare_displays()
            time.sleep(0.05)
            controller.set_default_brightness(180)
            time.sleep(0.05)
            self._splash_active = True
            splash = self._splash_text
            reports = controller.show_fcu_splash(
                splash.speed,
                splash.heading,
                splash.altitude,
                splash.vertical_speed,
            )
            self._emit_debug(
                f"Start-Splash aktiv ({reports} Pakete, {int(SPLASH_DURATION_S)}s)"
            )
            self._splash_timer.start(int(SPLASH_DURATION_S * 1000))

            self._label = candidate.product or candidate.manufacturer or "WinWing FCU"
            if candidate.mode:
                self._label = f"{self._label} [{candidate.mode}]"
            self._connected = True
            self.connected_changed.emit(True, self._label)
        except OSError as exc:
            if reader is not None:
                reader.stop()
            self._reader = None
            self._controller = None
            self._transport.close()
            self._connected = False
            self._device_path = None
            self._pid = 0
            self._device_mode = ""
            raise OSError(f"{candidate.label}: {exc}") from exc

    def _finish_splash(self) -> None:
        controller = self._controller
        if controller is None:
            self._splash_active = False
            return
        # Kein clear_displays() — sonst werden echte Fenix-Werte sofort wieder gelöscht
        self._splash_active = False
        self.splash_finished.emit()

    def close_device(self) -> None:
        self._splash_timer.stop()
        self._splash_active = False
        self._key_parser = FcuKeyParser()
        if self._reader:
            self._reader.stop()
            self._reader = None
        self._transport.close()
        self._controller = None
        self._device_path = None
        self._pid = 0
        self._device_mode = ""
        if self._connected:
            self._connected = False
            self.connected_changed.emit(False, "")
            self._label = ""

    def power_off(self) -> None:
        """Displays/LEDs ausschalten, dann HID trennen."""
        if getattr(self, "_power_off_done", False):
            return
        self._power_off_done = True
        self._splash_timer.stop()
        self._splash_active = False

        controller = self._controller
        if controller is not None:
            try:
                controller.clear_displays()
                time.sleep(0.05)
                controller.set_fcu_led(0, 0)
                controller.set_fcu_led(1, 0)
                for led_id in (3, 5, 7, 9, 11, 13, 17, 30):
                    controller.set_fcu_led(led_id, 0)
                profile = controller.profile
                if profile.has_efis_l:
                    controller.set_efis_led("L", 0, 0)
                    controller.set_efis_led("L", 1, 0)
                    for led_id in range(3, 10):
                        controller.set_efis_led("L", led_id, 0)
                if profile.has_efis_r:
                    controller.set_efis_led("R", 0, 0)
                    controller.set_efis_led("R", 1, 0)
                    for led_id in range(3, 10):
                        controller.set_efis_led("R", led_id, 0)
                time.sleep(0.15)
            except OSError as exc:
                _log.debug("FCU power_off: %s", exc)

        if self._reader:
            self._reader.stop()
            self._reader = None
        self._transport.close()
        self._controller = None
        self._device_path = None
        self._pid = 0
        self._device_mode = ""
        if self._connected:
            self._connected = False
            self.connected_changed.emit(False, "")
            self._label = ""

    def shutdown(self) -> None:
        self.power_off()

    def _write_report(self, payload: bytes) -> None:
        if not self._transport.is_open:
            raise RuntimeError("FCU HID nicht verbunden")
        with self._write_lock:
            padded = bytearray(payload)
            if len(padded) < 64:
                padded.extend(b"\x00" * (64 - len(padded)))
            to_write = bytes(padded[:64])
            written = self._transport.write_packet(to_write)
        if written < 0:
            raise OSError(f"HID write failed (code {written})")
        if written == 0:
            _log.warning(
                "FCU HID: 0 Bytes geschrieben! [%s]",
                to_write[:8].hex(),
            )
        elif not self._logged_write:
            self._logged_write = True
            _log.debug("FCU HID erstes Write: %d Bytes [%s]", written, to_write[:12].hex())

    def _on_report(self, report: bytes) -> None:
        for button_name, is_pressed in self._key_parser.diff(report):
            self.button_pressed.emit(button_name, is_pressed)

    def _emit_debug(self, message: str) -> None:
        self.debug_message.emit(message)

    def _on_reader_error(self, message: str) -> None:
        self.error_occurred.emit(message)
        self.close_device()
