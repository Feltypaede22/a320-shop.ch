"""WinWing FCU / EFIS Steuerung."""

from __future__ import annotations

import time
from typing import Protocol

from app.services.winwing_fcu_constants import (
    DEFAULT_FCU_SPLASH,
    FCU_DEVICE_PROFILES,
    FcuDeviceProfile,
)
from app.services.winwing_fcu_protocol import (
    LCD_INIT_PACKET,
    build_led_packet,
    send_efis_lcd,
    send_fcu_lcd,
)


class HidWriter(Protocol):
    def __call__(self, payload: bytes) -> None: ...


class WinwingFcuController:
    def __init__(self, write_report: HidWriter, profile: FcuDeviceProfile) -> None:
        self._write_report = write_report
        self._profile = profile

    @property
    def profile(self) -> FcuDeviceProfile:
        return self._profile

    def prepare_displays(self) -> None:
        self._write_report(LCD_INIT_PACKET)
        time.sleep(0.05)

    def set_fcu_led(self, led_id: int, brightness: int) -> None:
        packet = build_led_packet(0xBB, 0x10, led_id, brightness)
        self._write_report(packet)

    def set_efis_led(self, side: str, led_id: int, brightness: int) -> None:
        component_lo = 0x0D if side.upper() == "L" else 0x0E
        packet = build_led_packet(0xBF, component_lo, led_id, brightness)
        self._write_report(packet)

    def set_fcu_lcd(
        self,
        speed: str,
        heading: str,
        altitude: str,
        vertical_speed: str,
    ) -> int:
        return send_fcu_lcd(
            self._write_report,
            speed,
            heading,
            altitude,
            vertical_speed,
        )

    def set_efis_lcd(
        self,
        side: str,
        text: str,
        *,
        std: bool = False,
        hpa: bool = True,
    ) -> int:
        return send_efis_lcd(
            self._write_report,
            side,
            text,
            std=std,
            hpa=hpa,
        )

    def show_fcu_splash(
        self,
        speed: str = DEFAULT_FCU_SPLASH[0],
        heading: str = DEFAULT_FCU_SPLASH[1],
        altitude: str = DEFAULT_FCU_SPLASH[2],
        vertical_speed: str = DEFAULT_FCU_SPLASH[3],
    ) -> int:
        reports = self.set_fcu_lcd(speed, heading, altitude, vertical_speed)
        if self._profile.has_efis_r:
            reports += self.set_efis_lcd("R", "----")
        if self._profile.has_efis_l:
            reports += self.set_efis_lcd("L", "----")
        return reports

    def clear_displays(self) -> int:
        return self.show_fcu_splash("   ", "   ", "     ", "    ")

    def set_default_brightness(self, value: int = 180) -> None:
        self.set_fcu_led(0, value)
        self.set_fcu_led(1, value)
        if self._profile.has_efis_r:
            self.set_efis_led("R", 0, value)
            self.set_efis_led("R", 1, value)
        if self._profile.has_efis_l:
            self.set_efis_led("L", 0, value)
            self.set_efis_led("L", 1, value)

    @staticmethod
    def profile_for_pid(pid: int) -> FcuDeviceProfile:
        return FCU_DEVICE_PROFILES.get(pid, FcuDeviceProfile(pid, "FCU"))
