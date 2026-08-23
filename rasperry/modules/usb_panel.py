"""
USB Overhead Panel Listener (RP2040 / Pico).

Unterstützte Backends:
- serial: Zeilenweise Events über pyserial (empfohlen)
- evdev:  Linux HID-Tasten (optional, nur auf Raspberry Pi OS)
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Callable, Optional

import config

logger = logging.getLogger(__name__)

LightCallback = Callable[[bool], None]
ConnectionCallback = Callable[[bool], None]


class UsbPanelListener:
    """Hintergrund-Listener für Schalter-Events vom Overhead Panel."""

    def __init__(
        self,
        on_light_change: Optional[LightCallback] = None,
        on_connection_change: Optional[ConnectionCallback] = None,
        backend: str = config.USB_BACKEND,
    ) -> None:
        self.on_light_change = on_light_change
        self.on_connection_change = on_connection_change
        self.backend = backend.lower().strip()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._connected = False

    @property
    def connected(self) -> bool:
        return self._connected

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="UsbPanelListener", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2.0)
            self._thread = None
        self._set_connected(False)

    def _set_connected(self, connected: bool) -> None:
        if connected == self._connected:
            return
        self._connected = connected
        self._safe_callback(self.on_connection_change, connected)

    def _emit_light(self, on: bool) -> None:
        logger.info("USB Panel Licht -> %s", "ON" if on else "OFF")
        self._safe_callback(self.on_light_change, on)

    @staticmethod
    def _safe_callback(callback: Optional[Callable], *args) -> None:
        if callback is None:
            return
        try:
            callback(*args)
        except Exception:  # noqa: BLE001 - Listener-Thread darf nie crashen
            logger.exception("USB-Callback fehlgeschlagen")

    def _run(self) -> None:
        try:
            if self.backend == "evdev":
                self._run_evdev()
            else:
                self._run_serial()
        except Exception:  # noqa: BLE001
            logger.exception("USB-Listener abgebrochen – GUI läuft weiter")
            self._set_connected(False)

    def _run_serial(self) -> None:
        try:
            import serial
            from serial import SerialException
        except ImportError:
            logger.error("pyserial ist nicht installiert.")
            self._set_connected(False)
            return

        while not self._stop.is_set():
            ser = None
            try:
                ser = serial.Serial(
                    port=config.USB_SERIAL_PORT,
                    baudrate=config.USB_BAUDRATE,
                    timeout=0.2,
                )
                self._set_connected(True)
                logger.info("USB Serial verbunden: %s", config.USB_SERIAL_PORT)

                while not self._stop.is_set():
                    try:
                        raw = ser.readline()
                    except SerialException:
                        break
                    if not raw:
                        continue
                    line = raw.decode("utf-8", errors="ignore").strip().upper()
                    if not line:
                        continue
                    if line == config.USB_LIGHT_ON_TOKEN.upper():
                        self._emit_light(True)
                    elif line == config.USB_LIGHT_OFF_TOKEN.upper():
                        self._emit_light(False)
                    elif line in {"LIGHT:1", "LIGHT ON", "ON"}:
                        self._emit_light(True)
                    elif line in {"LIGHT:0", "LIGHT OFF", "OFF"}:
                        self._emit_light(False)

            except (SerialException, OSError) as exc:
                self._set_connected(False)
                logger.debug("USB Serial nicht verfügbar: %s", exc)
                # Kurz warten, dann erneut verbinden
                self._stop.wait(1.0)
            finally:
                if ser is not None:
                    try:
                        ser.close()
                    except Exception:  # noqa: BLE001
                        pass
                self._set_connected(False)

    def _run_evdev(self) -> None:
        try:
            from evdev import InputDevice, categorize, ecodes, list_devices
        except ImportError:
            logger.error("evdev ist nicht installiert (nur Linux/Raspberry Pi).")
            self._set_connected(False)
            return

        while not self._stop.is_set():
            device = self._find_evdev_device(list_devices, InputDevice)
            if device is None:
                self._set_connected(False)
                self._stop.wait(1.5)
                continue

            self._set_connected(True)
            logger.info("USB HID verbunden: %s", device.path)
            try:
                for event in device.read_loop():
                    if self._stop.is_set():
                        break
                    if event.type != ecodes.EV_KEY:
                        continue
                    key_event = categorize(event)
                    if key_event.keystate != key_event.key_down:
                        continue
                    code = event.code
                    if code == config.EVDEV_LIGHT_ON_KEY:
                        self._emit_light(True)
                    elif code == config.EVDEV_LIGHT_OFF_KEY:
                        self._emit_light(False)
            except OSError as exc:
                logger.debug("evdev getrennt: %s", exc)
            finally:
                try:
                    device.close()
                except Exception:  # noqa: BLE001
                    pass
                self._set_connected(False)
                time.sleep(0.5)

    def _find_evdev_device(self, list_devices, InputDevice):
        match = config.EVDEV_DEVICE_MATCH.lower()
        if match.startswith("/dev/"):
            try:
                return InputDevice(match)
            except OSError:
                return None

        for path in list_devices():
            try:
                dev = InputDevice(path)
            except OSError:
                continue
            name = (dev.name or "").lower()
            if match in name or match in path.lower():
                return dev
            try:
                dev.close()
            except Exception:  # noqa: BLE001
                pass
        return None
