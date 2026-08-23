import time

import serial

PORT = "COM20"


def read_for(seconds: float, *, reset: bool) -> list[str]:
    lines: list[str] = []
    handle = serial.Serial(PORT, 115200, timeout=0.2, dsrdtr=False, rtscts=False)
    try:
        if reset:
            handle.dtr = False
            time.sleep(0.05)
            handle.dtr = True
            time.sleep(0.05)
            handle.dtr = False
            time.sleep(1.35)
        handle.write(b'{"probe":1}\n')
        handle.flush()
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            raw = handle.readline()
            if raw:
                lines.append(raw.decode("utf-8", errors="ignore").strip())
    finally:
        handle.close()
    return lines


def main() -> None:
    for reset in (False, True):
        lines = read_for(3.0, reset=reset)
        print(f"reset={reset}: {lines}")


if __name__ == "__main__":
    main()
