"""USB/COM-Diagnose — doppelte IDs, Ghost-COMs, Hinweise."""

from __future__ import annotations

import subprocess
import sys
from dataclasses import dataclass

from app.models.pcb import PcbBoard


@dataclass(frozen=True)
class UsbPortWarning:
    kind: str
    message: str
    severity: str = "warn"


def collect_duplicate_usb_warnings(boards: list[PcbBoard]) -> list[UsbPortWarning]:
    """Warnt, wenn zwei Panels dieselbe Windows-USB-Topologie teilen."""
    by_usb: dict[str, list[PcbBoard]] = {}
    for board in boards:
        key = (board.usb_serial or "").strip().upper()
        if not key or "&" not in key:
            continue
        by_usb.setdefault(key, []).append(board)

    warnings: list[UsbPortWarning] = []
    for usb_id, group in sorted(by_usb.items()):
        if len(group) < 2:
            continue
        labels = []
        for board in group:
            name = board.name or board.module_name or board.id
            port = board.serial_port or "—"
            state = "online" if board.usb_connected else "offline"
            labels.append(f"{name} ({port}, {state})")
        connected = sum(1 for b in group if b.usb_connected)
        if connected >= 2:
            msg = (
                f"Gleiche USB-ID {usb_id} — beide online: "
                + ", ".join(labels)
            )
        else:
            msg = (
                f"Gleiche USB-ID {usb_id} in der Konfiguration: "
                + ", ".join(labels)
            )
        warnings.append(UsbPortWarning("duplicate_usb", msg, "warn"))
    return warnings


def count_ghost_pro_micro_com_entries() -> int:
    """Alte/ausgeblendete „Serielles USB-Gerät“-Einträge (VID 1B4F, Status Unknown)."""
    if sys.platform != "win32":
        return 0
    from app.services.serial_devices import _run_powershell_json

    try:
        payload = _run_powershell_json(
            r"(Get-PnpDevice -ErrorAction SilentlyContinue | "
            r"Where-Object { $_.Status -eq 'Unknown' -and $_.InstanceId -match 'VID_1B4F' }).Count",
            timeout=4.0,
        )
        return int(payload or 0)
    except (TypeError, ValueError):
        return 0


def ghost_com_hint_message(count: int) -> str | None:
    if count < 3:
        return None
    return (
        f"{count} alte COM-Einträge im System — Geräte-Manager: "
        "„Ausgeblendete Geräte anzeigen“, graue „Serielles USB-Gerät“ deinstallieren."
    )


def open_windows_device_manager() -> None:
    if sys.platform != "win32":
        return
    subprocess.Popen(["devmgmt.msc"], shell=True)
