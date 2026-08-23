"""Winwing MCDU HID protocol — LEDs, brightness, display matrix."""

from __future__ import annotations

import threading
import time
from typing import Protocol

from app.models.mcdu import (
    MCDU_COLS,
    MCDU_ROWS,
    MCDUCell,
    MCDUFrame,
)
from app.models.mcdu_lamps import McduLampState
from app.services.mcdu_splash import build_splash_frame
from app.services.winwing_mcdu_protocol import (
    DISPLAY_INIT_F0_PACKETS,
    build_control_packet,
    frame_to_f2_packets,
    percent_to_byte,
)

WINWING_MCDU_VID = 0x4098
WINWING_MCDU_PID_CAPTAIN = 0xBB36
WINWING_MCDU_PID_COPILOT = 0xBB3E
WINWING_MCDU_PID_OBSERVER = 0xBB3A

WINWING_MCDU_PRODUCT_IDS: dict[int, str] = {
    WINWING_MCDU_PID_CAPTAIN: "CAPTAIN",
    WINWING_MCDU_PID_COPILOT: "CO-PILOT",
    WINWING_MCDU_PID_OBSERVER: "OBSERVER",
}

WINWING_MCDU_USAGE_PAGE = 0x01
WINWING_MCDU_USAGE = 0x04

HID_REPORT_ID = 0x01
HID_REPORT_SIZE = 64

CTRL_BACKLIGHT = 0x00
CTRL_DISPLAY_BRIGHTNESS = 0x01
CTRL_LED_BRIGHTNESS = 0x02
POST_INIT_DELAY_S = 0.10
F2_PACKET_DELAY_S = 0.0
POST_SCREEN_DELAY_S = 0.001
SPLASH_DURATION_S = 5.0
DEFAULT_BACKLIGHT = 255
DEFAULT_DISPLAY_BRIGHTNESS = 255

LED_ADDRESSES = {
    "FAIL": 0x08,
    "FM": 0x09,
    "MCDU": 0x0A,
    "BRT": 0x0B,
    "MENU": 0x0B,
    "FM1": 0x0C,
    "IND": 0x0D,
    "RDY": 0x0E,
    "FM2": 0x10,
}

SHUTDOWN_FLUSH_DELAY_S = 0.15


class HidWriter(Protocol):
    def __call__(self, payload: bytes) -> None: ...


class WinwingMcduController:
    """Outbound system control + display updates for the Winwing MCDU."""

    def __init__(self, write_report: HidWriter) -> None:
        self._write_report = write_report
        self._screen_lock = threading.Lock()
        self._last_frame: MCDUFrame | None = None
        self._last_lamps: McduLampState | None = None
        self._last_backlight = -1
        self._last_display_brightness = -1
        self._last_led_brightness = -1
        self._display_ready = False

    def set_backlight(self, intensity: int) -> None:
        self._write_report(build_control_packet(CTRL_BACKLIGHT, intensity))

    def set_display_brightness(self, intensity: int) -> None:
        self._write_report(build_control_packet(CTRL_DISPLAY_BRIGHTNESS, intensity))

    def set_led_brightness(self, intensity: int) -> None:
        self._write_report(build_control_packet(CTRL_LED_BRIGHTNESS, intensity))

    def set_led(self, led_name: str, state: bool) -> None:
        key = led_name.strip().upper()
        address = LED_ADDRESSES.get(key)
        if address is None:
            raise ValueError(f"Unknown MCDU LED: {led_name}")
        self._write_report(build_control_packet(address, 0x01 if state else 0x00))

    def init_display(self) -> None:
        """F0-Farbinit (17 Pakete) — Pflicht vor dem ersten F2-Text."""
        for packet in DISPLAY_INIT_F0_PACKETS:
            self._write_report(packet)
        self._display_ready = True
        self._last_frame = None
        time.sleep(POST_INIT_DELAY_S)

    def prepare_display(
        self,
        *,
        backlight: int = DEFAULT_BACKLIGHT,
        display_brightness: int = DEFAULT_DISPLAY_BRIGHTNESS,
        led_brightness: int = DEFAULT_DISPLAY_BRIGHTNESS,
        force_reinit: bool = False,
    ) -> None:
        if force_reinit:
            self.reset_display_session()
        self.init_display()
        self.apply_backlight_state(
            keyboard=backlight,
            display=display_brightness,
            leds=led_brightness,
            force=True,
        )

    def reset_display_session(self) -> None:
        """HID/Bridge-Neustart — interne Dedup-Caches leeren."""
        self._last_frame = None
        self._last_lamps = None
        self._last_backlight = -1
        self._last_display_brightness = -1
        self._last_led_brightness = -1
        self._display_ready = False

    def apply_backlight_state(
        self,
        *,
        keyboard: int,
        display: int,
        leds: int,
        force: bool = False,
    ) -> None:
        keyboard = max(0, min(255, keyboard))
        display = max(0, min(255, display))
        leds = max(0, min(255, leds))

        if force or keyboard != self._last_backlight:
            self.set_backlight(keyboard)
            self._last_backlight = keyboard
        if force or display != self._last_display_brightness:
            self.set_display_brightness(display)
            self._last_display_brightness = display
        if force or leds != self._last_led_brightness:
            self.set_led_brightness(leds)
            self._last_led_brightness = leds

    @staticmethod
    def brightness_from_percent(display_percent: float, led_percent: float) -> tuple[int, int, int]:
        display_byte = percent_to_byte(display_percent)
        led_byte = percent_to_byte(led_percent)
        return display_byte, display_byte, led_byte

    def apply_lamps(self, lamps: McduLampState, *, force: bool = False) -> None:
        if not force and self._last_lamps == lamps:
            return

        self.set_led("FAIL", lamps.fail)
        self.set_led("FM", lamps.fm)
        self.set_led("FM1", lamps.fm1)
        self.set_led("FM2", lamps.fm2)
        self.set_led("IND", lamps.ind)
        self.set_led("MCDU", lamps.mcdu)
        self.set_led("MENU", lamps.menu)
        self.set_led("RDY", lamps.rdy)
        self._last_lamps = McduLampState(
            fail=lamps.fail,
            fm=lamps.fm,
            fm1=lamps.fm1,
            fm2=lamps.fm2,
            ind=lamps.ind,
            mcdu=lamps.mcdu,
            menu=lamps.menu,
            rdy=lamps.rdy,
        )

    @staticmethod
    def build_swiss_splash_frame(
        lines: list[str] | None = None,
        *,
        color: int | None = None,
    ) -> MCDUFrame:
        if color is None:
            return build_splash_frame(lines)
        return build_splash_frame(lines, color=color)

    def send_splash(
        self,
        lines: list[str] | None = None,
        *,
        color: int | None = None,
    ) -> int:
        """Starttext auf dem MCDU anzeigen."""
        return self.update_screen(
            self.build_swiss_splash_frame(lines, color=color),
            force=True,
        )

    def send_swiss_splash(self) -> int:
        """Kompatibilität: Starttext auf dem MCDU anzeigen."""
        return self.send_splash()

    def end_swiss_splash(self) -> int:
        """Splash beenden und Display leeren."""
        return self.update_screen(MCDUFrame.blank(), force=True)

    def show_swiss_splash_screen(self) -> int:
        """SWISS-Logo mit 3s Wartezeit (für Skripte)."""
        reports = self.send_swiss_splash()
        time.sleep(SPLASH_DURATION_S)
        reports += self.end_swiss_splash()
        return reports

    def clear_screen(self) -> int:
        return self.update_screen(MCDUFrame.blank(), force=True)

    def power_off(self) -> None:
        for led_name in LED_ADDRESSES:
            try:
                self.set_led(led_name, False)
            except (OSError, ValueError):
                pass
        self.apply_backlight_state(keyboard=0, display=0, leds=0, force=True)
        if self._display_ready:
            try:
                self._send_frame(MCDUFrame.blank())
                time.sleep(POST_SCREEN_DELAY_S)
            except OSError:
                pass
        time.sleep(SHUTDOWN_FLUSH_DELAY_S)
        self._last_frame = None
        self._last_lamps = None
        self._last_backlight = -1
        self._last_display_brightness = -1
        self._last_led_brightness = -1
        self._display_ready = False

    def update_screen(self, frame: MCDUFrame, *, force: bool = False) -> int:
        with self._screen_lock:
            if not self._display_ready:
                self.init_display()

            if (
                not force
                and self._last_frame is not None
                and self._frames_equal(frame, self._last_frame)
            ):
                return 0

            reports = self._send_frame(frame)
            self._last_frame = self._clone_frame(frame)
            if reports:
                time.sleep(POST_SCREEN_DELAY_S)
            return reports

    def _send_frame(self, frame: MCDUFrame) -> int:
        reports = 0
        packets = frame_to_f2_packets(frame)
        for index, packet in enumerate(packets):
            self._write_report(packet)
            reports += 1
            if index + 1 < len(packets) and F2_PACKET_DELAY_S > 0:
                time.sleep(F2_PACKET_DELAY_S)
        return reports

    @staticmethod
    def _frames_equal(left: MCDUFrame, right: MCDUFrame) -> bool:
        for row in range(MCDU_ROWS):
            for col in range(MCDU_COLS):
                a = left.cell(row, col)
                b = right.cell(row, col)
                if a.char != b.char or a.color != b.color or a.attribute != b.attribute:
                    return False
        return True

    @staticmethod
    def _clone_frame(frame: MCDUFrame) -> MCDUFrame:
        cloned = MCDUFrame.blank()
        for row in range(MCDU_ROWS):
            for col in range(MCDU_COLS):
                source = frame.cell(row, col)
                cloned.cells[row][col] = MCDUCell(
                    char=source.char,
                    color=source.color,
                    attribute=source.attribute,
                )
        return cloned
