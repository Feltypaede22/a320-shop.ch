"""Direct MCDU display test — F0 init + F2 text (no GUI)."""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import hid

from app.models.mcdu import COLOR_GREEN, MCDUFrame
from app.services.winwing_mcdu_protocol import (
    DISPLAY_INIT_F0_PACKETS,
    build_control_packet,
    frame_to_f2_packets,
)


def main() -> int:
    path = None
    for entry in hid.enumerate(0x4098, 0):
        if entry.get("product_id") == 0xBB36:
            path = entry["path"]
            break

    if not path:
        print("Kein Winwing MCDU CAPTAIN gefunden.")
        return 1

    device = hid.device()
    device.open_path(path)
    print("Verbunden:", path.decode(errors="replace"))

    def write_packet(packet: bytes) -> None:
        written = device.write(packet)
        if written < 0:
            raise OSError(f"write failed ({written})")

    write_packet(build_control_packet(0x00, 255))
    write_packet(build_control_packet(0x01, 255))

    print("Sende F0-Init…")
    for packet in DISPLAY_INIT_F0_PACKETS:
        write_packet(packet)
    time.sleep(0.15)

    frame = MCDUFrame.blank()
    text = "FENIX MCDU TEST OK"
    for index, char in enumerate(text):
        frame.set_char(0, index, char, color=COLOR_GREEN)

    packets = frame_to_f2_packets(frame)
    print(f"Sende {len(packets)} F2-Pakete…")
    for packet in packets:
        write_packet(packet)
        time.sleep(0.002)

    print("Fertig — Display sollte oben grünen Text zeigen.")
    device.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
