#!/usr/bin/env python3
"""ACP COM-Diagnose: Ports listen, IDENT prüfen, optional flashen."""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def probe_port(port: str, *, settle_s: float = 0.15, listen_s: float = 2.0) -> tuple[bool, str]:
    from app.services.serial_devices import _open_serial_handle_dtr_safe, safe_close_serial

    ser = _open_serial_handle_dtr_safe(port, timeout=0.12)
    try:
        time.sleep(settle_s)
        try:
            ser.reset_input_buffer()
        except Exception:
            pass
        ser.write(b"VER;\nREQ;\nSTATE:01;\n")
        ser.flush()
        time.sleep(0.12)
        lines: list[str] = []
        deadline = time.monotonic() + listen_s
        while time.monotonic() < deadline:
            raw = ser.readline()
            if raw:
                line = raw.decode("utf-8", errors="ignore").strip()
                if line:
                    lines.append(line)
                    upper = line.upper()
                    if (
                        upper.startswith("IDENT:")
                        or "MUX" in upper
                        or "IN1:" in upper
                    ):
                        return True, "\n".join(lines)[:400]
            else:
                ser.write(b"REQ;\n")
                ser.flush()
                time.sleep(0.06)
        return False, "\n".join(lines)[:400]
    finally:
        safe_close_serial(ser)


def list_acp_ports() -> None:
    from CrewAnsagen.core.acp_sidecar import _match_port_by_usb_serial, resolve_acp_com_port
    from app.services.serial_devices import pro_micro_port_mode

    for module, usb in (("ACP", "7&C1E2003&0&3"), ("ACP-FO", "7&19554147&0&4")):
        live = _match_port_by_usb_serial(usb)
        resolved = resolve_acp_com_port(module_name=module)
        port = live or resolved or "—"
        mode = pro_micro_port_mode(port, fast=True) if port != "—" else "missing"
        print(f"{module}: usb={usb} live={live!r} resolved={resolved!r} mode={mode}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", action="append", default=[])
    parser.add_argument("--flash-fo", action="store_true")
    parser.add_argument("--flash-cpt", action="store_true")
    parser.add_argument("--list", action="store_true")
    args = parser.parse_args()

    if args.list:
        list_acp_ports()
        return 0

    ports = args.port
    if not ports:
        from CrewAnsagen.core.acp_sidecar import resolve_acp_com_port

        for module in ("ACP", "ACP-FO"):
            p = resolve_acp_com_port(module_name=module)
            if p:
                ports.append(p)

    if not ports:
        print("Keine ACP-COM-Ports gefunden.")
        list_acp_ports()
        return 1

    ok_any = False
    for port in ports:
        print(f"\n=== Probe {port} ===")
        try:
            from app.services.serial_devices import pro_micro_port_mode

            mode = pro_micro_port_mode(port, fast=True)
            print(f"mode={mode}")
        except Exception as exc:
            print(f"mode check: {exc}")
        try:
            ok, sample = probe_port(port)
            print(f"IDENT/MUX: {'OK' if ok else 'FAIL'}")
            if sample.strip():
                print(f"sample: {sample[:300]!r}")
            else:
                print("sample: (leer)")
            ok_any = ok_any or ok
        except Exception as exc:
            print(f"OPEN FAIL: {exc}")

    if args.flash_fo or args.flash_cpt:
        from app.services.pro_micro_flasher import ProMicroFlasher

        flasher = ProMicroFlasher(project_root=ROOT)
        targets: list[tuple[str, str]] = []
        if args.flash_fo:
            p, _ = flasher.find_port_for_profile("acp_fo")
            if not p:
                from CrewAnsagen.core.acp_sidecar import resolve_acp_com_port

                p = resolve_acp_com_port(module_name="ACP-FO")
            if p:
                targets.append(("acp_fo", p))
        if args.flash_cpt:
            p, _ = flasher.find_port_for_profile("acp")
            if not p:
                from CrewAnsagen.core.acp_sidecar import resolve_acp_com_port

                p = resolve_acp_com_port(module_name="ACP")
            if p:
                targets.append(("acp", p))
        for profile_key, port in targets:
            print(f"\n=== Flash {profile_key} @ {port} ===")
            ok, msg = flasher.flash_profile(profile_key, port)
            print("OK" if ok else "FAIL", msg[:500])
            ok_any = ok_any or ok

    return 0 if ok_any else 2


if __name__ == "__main__":
    raise SystemExit(main())
