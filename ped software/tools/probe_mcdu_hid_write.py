"""Try multiple HID write strategies for Winwing MCDU display."""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import hid

from app.models.mcdu import COLOR_GREEN, MCDUFrame
from app.services.winwing_mcdu_protocol import (
    DISPLAY_INIT_F0_PACKETS,
    build_control_packet,
    frame_to_f2_packets,
)


def open_device() -> hid.device:
    path = None
    for entry in hid.enumerate(0x4098, 0):
        if entry.get("product_id") == 0xBB36:
            path = entry["path"]
            break
    if not path:
        raise RuntimeError("MCDU not found")
    device = hid.device()
    device.open_path(path)
    return device


def write_variants(device: hid.device, packet: bytes, label: str) -> None:
    variants: list[tuple[str, list[int] | bytes]] = [
        ("exact-list", list(packet)),
        ("exact-bytes", packet),
        ("trim-trailing-zeros", bytes([value for value in packet if True])),  # noqa: C416
    ]
    trimmed = bytearray(packet)
    while len(trimmed) > 1 and trimmed[-1] == 0:
        trimmed.pop()
    variants.append(("trimmed", bytes(trimmed)))
    variants.append(("65-leading-zero", bytes([0x00]) + packet[:63]))

    for name, payload in variants:
        try:
            written = device.write(payload)
            print(f"  {label} [{name}] -> {written}")
        except OSError as exc:
            print(f"  {label} [{name}] ERROR {exc}")


def main() -> int:
    device = open_device()
    print("Opened MCDU")

    write_variants(device, build_control_packet(0x01, 255), "brightness")
    for index, packet in enumerate(DISPLAY_INIT_F0_PACKETS[:2]):
        write_variants(device, packet, f"f0-{index + 1}")

    time.sleep(0.1)
    frame = MCDUFrame.blank()
    for index, char in enumerate("HID WRITE TEST 01"):
        frame.set_char(0, index, char, color=COLOR_GREEN)

    for index, packet in enumerate(frame_to_f2_packets(frame)[:2]):
        write_variants(device, packet, f"f2-{index + 1}")

    device.close()
    print("Done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
