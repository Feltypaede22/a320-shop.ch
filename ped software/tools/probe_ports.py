from serial.tools import list_ports

from app.services.serial_devices import list_serial_ports, probe_panel_name


def main() -> None:
    print("=== Alle COM-Ports (roh) ===")
    for entry in list_ports.comports():
        vid = getattr(entry, "vid", None)
        pid = getattr(entry, "pid", None)
        vid_s = f"{vid:04X}" if vid is not None else "----"
        pid_s = f"{pid:04X}" if pid is not None else "----"
        serial_no = getattr(entry, "serial_number", None) or ""
        print(f"{entry.device} | VID={vid_s} PID={pid_s} | {entry.description} | SN={serial_no}")

    print()
    print("=== Gefiltert (list_serial_ports) ===")
    ports = list_serial_ports()
    for port in ports:
        print(f"{port.port} | controller={port.controller} | {port.description}")

    print()
    print("=== Probe (2.5s) ===")
    for port in ports:
        panel = probe_panel_name(port.port, timeout=2.5)
        print(f"{port.port} -> {panel!r}")


if __name__ == "__main__":
    main()
