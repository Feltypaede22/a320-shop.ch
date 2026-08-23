"""Debug-Hilfe für Winwing MCDU Input Bytes 4/5/6."""

from __future__ import annotations

from collections.abc import Callable

from app.services.mcdu_key_parser import KEY_BYTES, McduKeyParser


class McduInputDebugger:
    """Gibt eingehende HID-Reports nur bei Änderungen aus."""

    def __init__(self, on_line: Callable[[str], None] | None = None) -> None:
        self._on_line = on_line
        self._previous: tuple[int, ...] | None = None

    def reset(self) -> None:
        self._previous = None

    def debug_input_report(self, report: bytes | bytearray) -> None:
        current = tuple(int(b) for b in report)
        if not current:
            return

        key_signature = tuple(
            current[index] if index < len(current) else 0 for index in KEY_BYTES
        )

        if self._previous is None:
            self._previous = key_signature
            self._emit("MCDU Input-Debug bereit — Taste drücken (Byte 1–10).")
            return

        if key_signature == self._previous:
            return

        report_text = ", ".join(
            f"Byte {index}: 0x{value:02X}"
            for index, value in enumerate(current)
            if index in KEY_BYTES
        )

        self._emit("--- MCDU Input Report ---")
        self._emit(report_text)

        for byte_index in KEY_BYTES:
            if byte_index >= len(current) or byte_index >= len(self._previous):
                continue
            old_value = self._previous[byte_index]
            new_value = current[byte_index]
            if old_value == new_value:
                continue
            self._emit(
                f"  geändert: Byte {byte_index}: 0x{old_value:02X} -> 0x{new_value:02X}"
            )
            for bit in range(8):
                mask = 1 << bit
                old_bit = bool(old_value & mask)
                new_bit = bool(new_value & mask)
                if old_bit == new_bit:
                    continue
                name = McduKeyParser.button_name(byte_index, mask)
                if new_bit:
                    self._emit(f"  PRESS: {name} (Byte {byte_index}, Bit {bit})")
                else:
                    self._emit(f"  RELEASE: {name} (Byte {byte_index}, Bit {bit})")

        self._previous = key_signature

    def _emit(self, message: str) -> None:
        print(message)
        if self._on_line:
            self._on_line(message)
