"""Windows-ACARS-Drucker — Erkennung für Panel Hub (kein COM-Panel)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class AcarsPrinterStatus:
    ready: bool
    printer_name: str
    status_label: str


def _match_acars_name(name: str) -> bool:
    upper = (name or "").strip().upper()
    if not upper:
        return False
    tokens = ("ACARS", "CPDLC", "PRINTER", "FENIX", "AOC", "TELEX")
    return any(token in upper for token in tokens)


def _list_windows_printers() -> list[str]:
    try:
        import win32print

        flags = win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
        raw = win32print.EnumPrinters(flags)
        return [str(row[2] or "").strip() for row in raw if row and row[2]]
    except Exception:
        pass
    try:
        import subprocess

        out = subprocess.check_output(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "Get-Printer | Select-Object -ExpandProperty Name",
            ],
            text=True,
            timeout=8,
            stderr=subprocess.DEVNULL,
        )
        return [line.strip() for line in out.splitlines() if line.strip()]
    except Exception:
        return []


def get_acars_printer_status() -> AcarsPrinterStatus:
    """Treiber installiert + Druckername mit ACARS/CPDLC im Namen."""
    names = _list_windows_printers()
    for name in names:
        if _match_acars_name(name):
            return AcarsPrinterStatus(
                ready=True,
                printer_name=name,
                status_label="Treiber bereit",
            )
    if names:
        default = ""
        try:
            import win32print

            default = str(win32print.GetDefaultPrinter() or "").strip()
        except Exception:
            default = names[0] if len(names) == 1 else ""
        if default and _match_acars_name(default):
            return AcarsPrinterStatus(
                ready=True,
                printer_name=default,
                status_label="Standarddrucker",
            )
    return AcarsPrinterStatus(
        ready=False,
        printer_name="",
        status_label="Kein ACARS-Drucker gefunden",
    )
