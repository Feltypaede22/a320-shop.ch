"""Auto-connect Winwing MCDU when Fenix Control Panel starts."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QObject, QTimer

from app.services.app_runtime import debug_event
from app.services.winwing_hid_device import WinwingHidDevice
from app.services.winwing_mcdu import WINWING_MCDU_PID_CAPTAIN


class McduAutoConnect(QObject):
    def __init__(self, device: WinwingHidDevice, parent=None) -> None:
        super().__init__(parent)
        self._device = device
        self._enabled = True
        self._retry_ms = 12000

        self._timer = QTimer(self)
        self._timer.setInterval(self._retry_ms)
        self._timer.timeout.connect(self._try_connect)

        self._device.connected_changed.connect(self._on_connected_changed)

    def start(self) -> None:
        if not self._enabled:
            return
        QTimer.singleShot(1500, self._try_connect)
        self._timer.start()

    def stop(self) -> None:
        self._enabled = False
        self._timer.stop()

    def pause(self) -> None:
        self._enabled = False
        self._timer.stop()

    def resume(self) -> None:
        self._enabled = True
        if not self._device.is_connected:
            self._timer.start()
            QTimer.singleShot(1000, self._try_connect)

    def try_connect_now(
        self,
        log: Callable[[str, str], None] | None = None,
    ) -> bool:
        return self._connect_once(log=log, force=True)

    def _on_connected_changed(self, connected: bool, _label: str) -> None:
        if connected:
            self._timer.stop()
        elif self._enabled:
            self._timer.start()

    def _try_connect(self) -> None:
        #region debug-point B:mcdu-autoconnect-try-connect
        debug_event(
            "mcdu.autoconnect.try_connect.enter",
            enabled=bool(self._enabled),
            connected=bool(self._device.is_connected),
        )
        try:
            self._connect_once(log=None, force=False)
        finally:
            debug_event(
                "mcdu.autoconnect.try_connect.exit",
                enabled=bool(self._enabled),
                connected=bool(self._device.is_connected),
            )
        #endregion

    def _connect_once(
        self,
        *,
        log: Callable[[str, str], None] | None,
        force: bool,
    ) -> bool:
        if not force and (not self._enabled or self._device.is_connected):
            return self._device.is_connected
        if self._device.is_connected:
            return True
        if not WinwingHidDevice.hid_available():
            if log:
                log("MCDU: hidapi fehlt — pip install hidapi", "warn")
            return False

        devices = WinwingHidDevice.list_devices()
        if not devices:
            if log:
                log(
                    "MCDU: kein WinWing gefunden — USB-Data-Port, SimApp Pro schließen",
                    "warn",
                )
            return False

        preferred = next(
            (item for item in devices if item.pid == WINWING_MCDU_PID_CAPTAIN),
            None,
        )
        target = preferred or devices[0]

        try:
            self._device.open_device(device_path=target.path)
        except Exception as exc:
            if log:
                log(f"MCDU HID-Verbindung fehlgeschlagen: {exc}", "warn")
            return False

        if log:
            log(f"MCDU HID verbunden: {target.label}", "ok")
        return True
