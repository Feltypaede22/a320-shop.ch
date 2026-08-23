import sys
import time
import traceback

sys.path.insert(0, r"c:\Users\skytycoon\Neuer Ordner")

from app.services.serial_devices import (
    _parse_panel_line,
    _reset_pro_micro,
    probe_panel_name,
)

import serial

PORT = "COM20"


def manual_probe(soft_reset: bool) -> None:
    handle = None
    try:
        handle = serial.Serial(PORT, 115200, timeout=0.12, dsrdtr=False, rtscts=False)
        handle.rts = False
        if soft_reset:
            _reset_pro_micro(handle)
            time.sleep(1.35)
        else:
            handle.dtr = False
            time.sleep(0.15)

        deadline = time.monotonic() + 0.8
        lines: list[str] = []
        while time.monotonic() < deadline:
            raw = handle.readline()
            if raw:
                lines.append(raw.decode("utf-8", errors="ignore").strip())
        print(f"phase1 soft_reset={soft_reset}: {lines}")

        handle.write(b'{"probe":1}\n')
        handle.flush()
        time.sleep(0.4)
        deadline = time.monotonic() + 2.0
        lines2: list[str] = []
        while time.monotonic() < deadline:
            raw = handle.readline()
            if raw:
                lines2.append(raw.decode("utf-8", errors="ignore").strip())
        print(f"phase2 soft_reset={soft_reset}: {lines2}")
        for line in lines2:
            print(" parsed:", _parse_panel_line(line))
    except Exception:
        traceback.print_exc()
    finally:
        if handle and handle.is_open:
            handle.close()


def main() -> None:
    for flag in (False, True):
        manual_probe(flag)
        try:
            result = probe_panel_name(PORT, 2.5, soft_reset=flag)
            print(f"probe_panel_name({flag}) -> {result!r}")
        except Exception:
            traceback.print_exc()
        time.sleep(0.5)


if __name__ == "__main__":
    main()
