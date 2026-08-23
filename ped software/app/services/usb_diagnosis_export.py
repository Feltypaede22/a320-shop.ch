"""USB/COM-Diagnose als Textdatei exportieren."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from app.models.pcb import PcbBoard
from app.services.serial_devices import diagnose_com_ports, list_serial_ports
from app.services.usb_port_diagnostics import (
    collect_duplicate_usb_warnings,
    count_ghost_pro_micro_com_entries,
    ghost_com_hint_message,
)


def build_usb_diagnosis_report(
    boards: list[PcbBoard],
    *,
    slot_notes: dict[str, str] | None = None,
) -> str:
    lines: list[str] = []
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    lines.append("Fenix Control Panel — USB/COM Diagnose")
    lines.append(f"Erstellt: {now}")
    lines.append("")

    lines.append("=== COM-Ports (Windows) ===")
    diag_lines, summary = diagnose_com_ports()
    lines.extend(diag_lines or [summary])
    lines.append("")

    lines.append("=== Serielle Geräte (App) ===")
    for device in list_serial_ports(wide_fallback=True):
        vid = f"{device.vid:04X}" if device.vid is not None else "????"
        pid = f"{device.pid:04X}" if device.pid is not None else "????"
        usb = device.usb_serial or "—"
        lines.append(
            f"{device.port} | {device.description or '?'} | VID:PID {vid}:{pid} | USB {usb}"
        )
    lines.append("")

    lines.append("=== Konfigurierte Panels ===")
    for board in boards:
        sn = board.module_serial or "—"
        lines.append(
            f"{board.module_name} | {board.name} | "
            f"COM {board.serial_port or '—'} | EEPROM {sn} | "
            f"USB-ID {board.usb_serial or '—'} | "
            f"{'online' if board.usb_connected else 'offline'}"
        )
    lines.append("")

    if slot_notes:
        lines.append("=== Merktafel (Panel → Steckplatz) ===")
        for module, note in sorted(slot_notes.items()):
            lines.append(f"{module}: {note}")
        lines.append("")

    warnings = collect_duplicate_usb_warnings(boards)
    if warnings:
        lines.append("=== Warnungen ===")
        for w in warnings:
            lines.append(w.message)
        lines.append("")

    ghost = count_ghost_pro_micro_com_entries()
    ghost_msg = ghost_com_hint_message(ghost)
    if ghost_msg:
        lines.append(f"Ghost-COM: {ghost_msg}")
    elif ghost:
        lines.append(f"Ghost-COM: {ghost} alter Eintrag (VID 1B4F, Status Unknown)")

    return "\n".join(lines)


def export_usb_diagnosis(
    boards: list[PcbBoard],
    target: Path,
    *,
    slot_notes: dict[str, str] | None = None,
) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        build_usb_diagnosis_report(boards, slot_notes=slot_notes),
        encoding="utf-8",
    )
    return target
