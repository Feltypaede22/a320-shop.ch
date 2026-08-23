"""Winwing MCDU input — cduhub key map (packet bytes 1–10)."""

from __future__ import annotations

import time
from dataclasses import dataclass

# cduhub: report byte 0 = report id 0x01, keys in bytes 1..10
KEY_BYTES = tuple(range(1, 11))
KEY_PRESS_CONFIRM_READS = 2
KEY_CLR_CONFIRM_READS = 3
KEY_OVFY_CONFIRM_READS = 5
KEY_RELEASE_CONFIRM_READS = 3
KEY_CLR_RELEASE_CONFIRM_READS = 4
KEY_WARMUP_REPORTS = 10
KEY_SETTLE_DURATION_S = 2.5
KEY_MIN_HOLD_S = 0.035
KEY_COOLDOWN_S = 0.100
KEY_CLR_MIN_HOLD_S = 0.055
KEY_CLR_COOLDOWN_S = 0.180
# Viele gleichzeitige Press-Events = Matrix-Rauschen (Display/F2), nicht echte Eingabe.
KEY_BATCH_GHOST_PRESS_THRESHOLD = 6

# (byte_index, bit_mask) -> button label (WinWing Mcdu README / cduhub KeyboardMap)
KEY_BIT_MAP: dict[tuple[int, int], str] = {
    (1, 0x01): "L1",
    (1, 0x02): "L2",
    (1, 0x04): "L3",
    (1, 0x08): "L4",
    (1, 0x10): "L5",
    (1, 0x20): "L6",
    (1, 0x40): "R1",
    (1, 0x80): "R2",
    (2, 0x01): "R3",
    (2, 0x02): "R4",
    (2, 0x04): "R5",
    (2, 0x08): "R6",
    (2, 0x10): "DIR",
    (2, 0x20): "PROG",
    (2, 0x40): "PERF",
    (2, 0x80): "INIT",
    (3, 0x01): "DATA",
    (3, 0x04): "BRT",
    (3, 0x08): "F-PLN",
    (3, 0x10): "RAD_NAV",
    (3, 0x20): "FUEL_PRED",
    (3, 0x40): "SEC_F-PLN",
    (3, 0x80): "ATC_COMM",
    (4, 0x01): "MCDU_MENU",
    (4, 0x02): "DIM",
    (4, 0x04): "AIRPORT",
    (4, 0x10): "LEFT",
    (4, 0x20): "UP",
    (4, 0x40): "RIGHT",
    (4, 0x80): "DOWN",
    (5, 0x01): "1",
    (5, 0x02): "2",
    (5, 0x04): "3",
    (5, 0x08): "4",
    (5, 0x10): "5",
    (5, 0x20): "6",
    (5, 0x40): "7",
    (5, 0x80): "8",
    (6, 0x01): "9",
    (6, 0x02): "DOT",
    (6, 0x04): "0",
    (6, 0x08): "PLUSMINUS",
    (6, 0x10): "A",
    (6, 0x20): "B",
    (6, 0x40): "C",
    (6, 0x80): "D",
    (7, 0x01): "E",
    (7, 0x02): "F",
    (7, 0x04): "G",
    (7, 0x08): "H",
    (7, 0x10): "I",
    (7, 0x20): "J",
    (7, 0x40): "K",
    (7, 0x80): "L",
    (8, 0x01): "M",
    (8, 0x02): "N",
    (8, 0x04): "O",
    (8, 0x08): "P",
    (8, 0x10): "Q",
    (8, 0x20): "R",
    (8, 0x40): "S",
    (8, 0x80): "T",
    (9, 0x01): "U",
    (9, 0x02): "V",
    (9, 0x04): "W",
    (9, 0x08): "X",
    (9, 0x10): "Y",
    (9, 0x20): "Z",
    (9, 0x40): "SLASH",
    (9, 0x80): "SP",
    (10, 0x01): "OVFY",
    (10, 0x02): "CLR",
}


@dataclass(frozen=True)
class KeyTransition:
    byte_index: int
    bit_mask: int
    button_name: str
    is_pressed: bool

    @property
    def label(self) -> str:
        return self.button_name


class McduKeyParser:
    """Track key bit changes on WinWing MCDU input reports."""

    def __init__(self) -> None:
        self._pressed: dict[tuple[int, int], bool] = {}
        self._press_confirm: dict[tuple[int, int], int] = {}
        self._release_confirm: dict[tuple[int, int], int] = {}
        self._active_keys: set[tuple[int, int]] = set()
        self._last_down_at: dict[tuple[int, int], float] = {}
        self._cooldown_until: dict[tuple[int, int], float] = {}
        self._warmup_left = KEY_WARMUP_REPORTS
        self._blocked_until = 0.0
        self._settling_until = 0.0

    def reset(self) -> None:
        self._pressed.clear()
        self._press_confirm.clear()
        self._release_confirm.clear()
        self._active_keys.clear()
        self._last_down_at.clear()
        self._cooldown_until.clear()
        self._warmup_left = KEY_WARMUP_REPORTS
        self._blocked_until = 0.0
        self._settling_until = 0.0

    def block_until(self, monotonic_deadline: float) -> None:
        self._blocked_until = max(self._blocked_until, monotonic_deadline)
        self._press_confirm.clear()
        self._release_confirm.clear()
        self._active_keys.clear()
        self._last_down_at.clear()
        self._cooldown_until.clear()

    def begin_settling(self, duration: float = KEY_SETTLE_DURATION_S) -> None:
        """Nach Splash/Connect: Matrix-Zustand sammeln, keine Events (wie FCU-Settling)."""
        self._settling_until = time.monotonic() + max(0.0, duration)
        self._press_confirm.clear()
        self._release_confirm.clear()
        self._active_keys.clear()
        self._last_down_at.clear()
        self._cooldown_until.clear()

    @property
    def is_settling(self) -> bool:
        return time.monotonic() < self._settling_until

    def _release_reads_for(self, byte_index: int, mask: int) -> int:
        if byte_index == 10 and mask == 0x02:
            return KEY_CLR_RELEASE_CONFIRM_READS
        return KEY_RELEASE_CONFIRM_READS

    def _min_hold_for(self, byte_index: int, mask: int) -> float:
        if byte_index == 10 and mask == 0x02:
            return KEY_CLR_MIN_HOLD_S
        return KEY_MIN_HOLD_S

    def _cooldown_for(self, byte_index: int, mask: int) -> float:
        if byte_index == 10 and mask == 0x02:
            return KEY_CLR_COOLDOWN_S
        return KEY_COOLDOWN_S

    def _absorb_key_bits(self, data: bytes) -> None:
        for byte_index in KEY_BYTES:
            value = data[byte_index]
            for bit in range(8):
                mask = 1 << bit
                self._pressed[(byte_index, mask)] = bool(value & mask)

    def parse(self, report: bytes | bytearray) -> list[KeyTransition]:
        events: list[KeyTransition] = []
        now = time.monotonic()
        if now < self._blocked_until:
            return events

        data = bytes(report)
        if len(data) <= max(KEY_BYTES, default=0):
            return events

        if self._warmup_left > 0:
            self._warmup_left -= 1
            self._absorb_key_bits(data)
            return events

        if now < self._settling_until:
            self._absorb_key_bits(data)
            return events

        for byte_index in KEY_BYTES:
            value = data[byte_index]
            for bit in range(8):
                mask = 1 << bit
                is_pressed = bool(value & mask)
                key = (byte_index, mask)
                previous = self._pressed.get(key)
                if previous is None:
                    self._pressed[key] = is_pressed
                    continue
                if previous is is_pressed:
                    if not is_pressed:
                        self._press_confirm.pop(key, None)
                    continue
                if is_pressed:
                    if byte_index == 10 and mask == 0x01:
                        need = KEY_OVFY_CONFIRM_READS
                    elif byte_index == 10:
                        need = KEY_CLR_CONFIRM_READS
                    else:
                        need = KEY_PRESS_CONFIRM_READS
                    count = self._press_confirm.get(key, 0) + 1
                    self._press_confirm[key] = count
                    self._release_confirm.pop(key, None)
                    if count < need:
                        continue
                    self._press_confirm.pop(key, None)
                else:
                    self._press_confirm.pop(key, None)
                    count = self._release_confirm.get(key, 0) + 1
                    self._release_confirm[key] = count
                    if count < self._release_reads_for(byte_index, mask):
                        continue
                    self._release_confirm.pop(key, None)
                    last_down = self._last_down_at.get(key, 0.0)
                    if now - last_down < self._min_hold_for(byte_index, mask):
                        continue

                if is_pressed:
                    if now < self._cooldown_until.get(key, 0.0):
                        self._pressed[key] = True
                        continue
                    if key in self._active_keys:
                        self._pressed[key] = True
                        continue
                    self._active_keys.add(key)
                    self._last_down_at[key] = now
                elif key not in self._active_keys:
                    self._pressed[key] = False
                    continue
                else:
                    self._active_keys.discard(key)
                    self._last_down_at.pop(key, None)
                    self._cooldown_until[key] = now + self._cooldown_for(
                        byte_index, mask
                    )

                self._pressed[key] = is_pressed
                events.append(self._make_transition(byte_index, mask, is_pressed))

        if not events:
            return events

        filtered = filter_mcdu_key_events(events)
        survivors = set(filtered)
        for event in events:
            if event in survivors:
                continue
            key = (event.byte_index, event.bit_mask)
            self._pressed[key] = not event.is_pressed
            if event.is_pressed:
                self._active_keys.discard(key)
                self._last_down_at.pop(key, None)
            else:
                self._active_keys.add(key)
        return filtered

    @staticmethod
    def button_name(byte_index: int, bit_mask: int) -> str:
        return KEY_BIT_MAP.get((byte_index, bit_mask), f"B{byte_index}:0x{bit_mask:02X}")

    @classmethod
    def _make_transition(
        cls,
        byte_index: int,
        bit_mask: int,
        is_pressed: bool,
    ) -> KeyTransition:
        return KeyTransition(
            byte_index=byte_index,
            bit_mask=bit_mask,
            button_name=cls.button_name(byte_index, bit_mask),
            is_pressed=is_pressed,
        )


def filter_mcdu_key_events(events: list[KeyTransition]) -> list[KeyTransition]:
    """OVFY-Nebenbit bei CLR unterdrücken; Byte-10-Geister / Matrix-Dumps filtern."""
    if not events:
        return events

    if len(events) >= KEY_BATCH_GHOST_PRESS_THRESHOLD:
        return []

    pressed = [e for e in events if e.is_pressed]
    if not pressed:
        return events

    if "CLR" in {e.button_name for e in pressed}:
        events = [
            e
            for e in events
            if not (e.is_pressed and e.button_name == "OVFY")
        ]
        pressed = [e for e in events if e.is_pressed]

    non_byte10 = [e for e in pressed if e.byte_index != 10]
    if non_byte10 and len(pressed) > len(non_byte10):
        ghost_keys = {
            (e.byte_index, e.bit_mask)
            for e in pressed
            if e.byte_index == 10
        }
        events = [
            e
            for e in events
            if not (e.is_pressed and (e.byte_index, e.bit_mask) in ghost_keys)
        ]
        pressed = [e for e in events if e.is_pressed]

    if len(pressed) >= 2:
        events = _filter_same_byte_multi_press(events, pressed)

    return events


def _filter_same_byte_multi_press(
    events: list[KeyTransition],
    pressed: list[KeyTransition],
) -> list[KeyTransition]:
    """Gleiches HID-Byte mit mehreren Press-Events → typisch Matrix-Crosstalk (z. B. N+R)."""
    by_byte: dict[int, list[KeyTransition]] = {}
    for event in pressed:
        by_byte.setdefault(event.byte_index, []).append(event)

    allowed: set[tuple[int, int]] = set()
    for byte_index, group in by_byte.items():
        if len(group) == 1:
            event = group[0]
            allowed.add((event.byte_index, event.bit_mask))
            continue
        primary = min(group, key=lambda item: item.bit_mask)
        allowed.add((primary.byte_index, primary.bit_mask))

    return [
        event
        for event in events
        if not event.is_pressed or (event.byte_index, event.bit_mask) in allowed
    ]
