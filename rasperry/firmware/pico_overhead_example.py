"""
Beispiel-Firmware-Logik für den RP2040 (Raspberry Pi Pico).

Dieses Skript ist für MicroPython auf dem Pico gedacht.
Es liest einen Schalter an GPIO und sendet Zeilen über USB-Serial:

    LIGHT:ON
    LIGHT:OFF

Die Desktop/Pi-App (modules/usb_panel.py) erwartet genau dieses Format.
"""

from machine import Pin  # type: ignore
import time

# Schalter zwischen GPIO 15 und GND (interner Pull-Up)
SWITCH_PIN = 15
DEBOUNCE_MS = 40

switch = Pin(SWITCH_PIN, Pin.IN, Pin.PULL_UP)
last_state = None
last_change = time.ticks_ms()


def emit(on: bool) -> None:
    print("LIGHT:ON" if on else "LIGHT:OFF")


while True:
    # Pull-Up: geschlossen gegen GND => 0 => Licht AN
    raw = switch.value() == 0
    now = time.ticks_ms()
    if raw != last_state and time.ticks_diff(now, last_change) > DEBOUNCE_MS:
        last_state = raw
        last_change = now
        emit(raw)
    time.sleep_ms(10)
