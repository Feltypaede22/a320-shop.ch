import time

import serial

from app.services.serial_devices import probe_panel_name


def main() -> None:
    port = "COM20"
    print(f"Probe with reset: {port}")
    panel = probe_panel_name(port, timeout=3.0, soft_reset=True)
    print("RESULT:", panel)


if __name__ == "__main__":
    main()
