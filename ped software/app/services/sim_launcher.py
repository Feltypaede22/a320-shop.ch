"""Start/Stop + Online-Status für MSFS, Active Sky, GSX und FSUIPC.

Erkennt laufende Programme über die Prozessliste (tasklist) und startet sie
über automatisch erkannte Pfade bzw. den MS-Store-AppsFolder (MSFS 2024).
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from glob import glob
from pathlib import Path

from PySide6.QtCore import QObject, Signal

_NO_WINDOW = 0
if sys.platform == "win32":
    _NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)


@dataclass(frozen=True)
class SimProgram:
    key: str
    label: str
    process_names: tuple[str, ...]
    exe_candidates: tuple[str, ...] = ()
    exe_globs: tuple[str, ...] = ()
    store_app: str = ""  # shell:AppsFolder\<AUMID> für MS-Store (MSFS 2024)
    match_contains: tuple[str, ...] = ()  # Teilstring-Treffer im Prozessnamen


def _env(name: str) -> str:
    return os.environ.get(name, "")


# Reihenfolge = Startreihenfolge (FSUIPC/MSFS zuerst, dann Add-ons).
SIM_PROGRAMS: tuple[SimProgram, ...] = (
    SimProgram(
        key="msfs",
        label="MSFS 2024",
        process_names=(
            "FlightSimulator2024.exe",
            "FlightSimulator.exe",
        ),
        store_app=r"Microsoft.Limitless_8wekyb3d8bbwe!App",
    ),
    SimProgram(
        key="fsuipc",
        label="FSUIPC7",
        process_names=("FSUIPC7.exe",),
        exe_candidates=(
            r"C:\FSUIPC7\FSUIPC7.exe",
            rf"{_env('ProgramFiles')}\FSUIPC7\FSUIPC7.exe",
            rf"{_env('ProgramFiles(x86)')}\FSUIPC7\FSUIPC7.exe",
        ),
        exe_globs=(
            r"C:\*\FSUIPC7\FSUIPC7.exe",
        ),
    ),
    SimProgram(
        key="activesky",
        label="Active Sky",
        process_names=(
            "AS_FS24.exe",
            "ActiveSkyFS24.exe",
            "ActiveSky.exe",
            "as_btstrp.exe",
        ),
        exe_globs=(
            r"C:\HiFi\**\AS_FS24.exe",
            r"C:\HiFi\**\ActiveSky*.exe",
            rf"{_env('ProgramFiles')}\HiFi\**\ActiveSky*.exe",
            rf"{_env('ProgramFiles(x86)')}\HiFi\**\ActiveSky*.exe",
            rf"{_env('LOCALAPPDATA')}\HiFi\**\ActiveSky*.exe",
        ),
    ),
    SimProgram(
        key="gsx",
        label="GSX (Couatl)",
        process_names=(
            "Couatl64_MSFS.exe",
            "Couatl64.exe",
            "couatl.exe",
        ),
        match_contains=("couatl",),
        exe_candidates=(
            rf"{_env('ProgramFiles(x86)')}\Addon Manager\couatl64\Couatl64_MSFS.exe",
            rf"{_env('ProgramFiles')}\Addon Manager\couatl64\Couatl64_MSFS.exe",
        ),
        exe_globs=(
            r"C:\**\Addon Manager\couatl64\Couatl64*.exe",
            rf"{_env('APPDATA')}\Virtuali\**\Couatl64*.exe",
        ),
    ),
)


def _running_process_names() -> set[str]:
    """Liefert die Menge laufender Prozess-Image-Namen (lowercase)."""
    if sys.platform != "win32":
        return set()
    import psutil
    names: set[str] = set()
    try:
        for proc in psutil.process_iter(['name']):
            try:
                name = proc.info['name']
                if name:
                    names.add(name.lower())
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                pass
    except Exception:
        pass
    return names


class SimLauncher(QObject):
    status_changed = Signal(dict)          # {key: bool}
    log_message = Signal(str, str)         # (text, level)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._status: dict[str, bool] = {p.key: False for p in SIM_PROGRAMS}
        self._exe_cache: dict[str, str | None] = {}
        self._busy = False

    # ----- Status -------------------------------------------------------
    def refresh_status(self) -> dict[str, bool]:
        running = _running_process_names()
        status: dict[str, bool] = {}
        for prog in SIM_PROGRAMS:
            exact = any(name.lower() in running for name in prog.process_names)
            contains = bool(prog.match_contains) and any(
                token in proc
                for proc in running
                for token in prog.match_contains
            )
            status[prog.key] = exact or contains
        if status != self._status:
            self._status = status
            self.status_changed.emit(dict(status))
        return dict(status)

    @property
    def status(self) -> dict[str, bool]:
        return dict(self._status)

    @property
    def is_busy(self) -> bool:
        return self._busy

    # ----- Pfaderkennung ------------------------------------------------
    def resolve_exe(self, prog: SimProgram) -> str | None:
        if prog.key in self._exe_cache:
            return self._exe_cache[prog.key]
        found: str | None = None
        for candidate in prog.exe_candidates:
            if candidate and Path(candidate).is_file():
                found = candidate
                break
        if found is None:
            for pattern in prog.exe_globs:
                if not pattern:
                    continue
                try:
                    matches = glob(pattern, recursive=True)
                except Exception:
                    matches = []
                if matches:
                    found = matches[0]
                    break
        self._exe_cache[prog.key] = found
        return found

    def is_launchable(self, prog: SimProgram) -> bool:
        if prog.store_app:
            return True
        return self.resolve_exe(prog) is not None

    # ----- Start / Stop -------------------------------------------------
    def start_all(self) -> None:
        if self._busy:
            return
        self._busy = True
        threading.Thread(target=self._do_start_all, daemon=True).start()

    def stop_all(self) -> None:
        if self._busy:
            return
        self._busy = True
        threading.Thread(target=self._do_stop_all, daemon=True).start()

    def _do_start_all(self) -> None:
        try:
            running = _running_process_names()
            for prog in SIM_PROGRAMS:
                already = any(n.lower() in running for n in prog.process_names) or (
                    bool(prog.match_contains)
                    and any(
                        t in proc for proc in running for t in prog.match_contains
                    )
                )
                if already:
                    self.log_message.emit(f"{prog.label}: läuft bereits.", "info")
                    continue
                self._start_program(prog)
        finally:
            self._busy = False
            self.refresh_status()

    def _start_program(self, prog: SimProgram) -> None:
        if sys.platform != "win32":
            self.log_message.emit(f"{prog.label}: nur unter Windows.", "warn")
            return
        # MS-Store-App (MSFS 2024) über AppsFolder starten.
        if prog.store_app:
            try:
                subprocess.Popen(
                    ["explorer.exe", rf"shell:AppsFolder\{prog.store_app}"],
                    creationflags=_NO_WINDOW,
                )
                self.log_message.emit(f"{prog.label}: gestartet (Store).", "ok")
                return
            except Exception as exc:
                self.log_message.emit(f"{prog.label}: Start fehlgeschlagen ({exc}).", "error")
                return
        exe = self.resolve_exe(prog)
        if not exe:
            self.log_message.emit(
                f"{prog.label}: EXE nicht gefunden — Pfad in Einstellungen prüfen.",
                "warn",
            )
            return
        try:
            subprocess.Popen(
                [exe],
                cwd=str(Path(exe).parent),
                creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
                close_fds=False,
            )
            self.log_message.emit(f"{prog.label}: gestartet.", "ok")
        except Exception as exc:
            self.log_message.emit(f"{prog.label}: Start fehlgeschlagen ({exc}).", "error")

    def _do_stop_all(self) -> None:
        try:
            # Add-ons zuerst beenden, MSFS zuletzt (umgekehrte Startreihenfolge).
            for prog in reversed(SIM_PROGRAMS):
                self._stop_program(prog)
        finally:
            self._busy = False
            self.refresh_status()

    def _stop_program(self, prog: SimProgram) -> None:
        if sys.platform != "win32":
            return
        killed_any = False
        for name in prog.process_names:
            try:
                result = subprocess.run(
                    ["taskkill", "/F", "/T", "/IM", name],
                    capture_output=True,
                    text=True,
                    creationflags=_NO_WINDOW,
                    timeout=15,
                )
                if result.returncode == 0:
                    killed_any = True
            except Exception:
                pass
        if killed_any:
            self.log_message.emit(f"{prog.label}: beendet.", "ok")
        else:
            self.log_message.emit(f"{prog.label}: war nicht aktiv.", "info")
