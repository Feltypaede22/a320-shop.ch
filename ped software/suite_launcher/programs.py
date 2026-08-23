"""Programme, die der Suite-Launcher starten/beenden kann."""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

_REPO = Path(__file__).resolve().parent.parent
_ENV = os.environ.get


@dataclass(frozen=True)
class SuiteProgram:
    key: str
    label: str
    process_names: tuple[str, ...]
    # Entweder feste EXE-Kandidaten …
    exe_candidates: tuple[str, ...] = ()
    # … oder Python-Skript relativ zum Repo-Root.
    python_script: str = ""
    # Teilstring-Treffer im Prozessnamen (lowercase)
    match_contains: tuple[str, ...] = ()


def _pf(*parts: str) -> str:
    return str(Path(_ENV("ProgramFiles", r"C:\Program Files"), *parts))


def _pf86(*parts: str) -> str:
    return str(Path(_ENV("ProgramFiles(x86)", r"C:\Program Files (x86)"), *parts))


def _local(*parts: str) -> str:
    return str(Path(_ENV("LOCALAPPDATA", ""), *parts))


# Reihenfolge = Startreihenfolge (nach MSFS-Erkennung).
SUITE_PROGRAMS: tuple[SuiteProgram, ...] = (
    SuiteProgram(
        key="activesky",
        label="Active Sky",
        process_names=(
            "AS_FS.exe",
            "AS_FS24.exe",
            "ActiveSkyFS24.exe",
            "ActiveSky.exe",
        ),
        exe_candidates=(
            _pf("HiFi", "AS_FS", "AS_FS.exe"),
            _pf("HiFi", "AS_FS24", "AS_FS24.exe"),
            r"C:\HiFi\AS_FS\AS_FS.exe",
            r"C:\HiFi\AS_FS24\AS_FS24.exe",
            _local("HiFi", "AS_FS", "AS_FS.exe"),
        ),
        match_contains=("as_fs", "activesky"),
    ),
    SuiteProgram(
        key="chatter",
        label="FS Live Chatter",
        process_names=(
            "FS-ATC-Chatter.exe",
            "FSATCChatter.exe",
            "FS ATC Chatter.exe",
        ),
        exe_candidates=(
            r"C:\FS-ATC-Chatter\FS-ATC-Chatter.exe",
            _pf("FS-ATC-Chatter", "FS-ATC-Chatter.exe"),
            _pf86("FS-ATC-Chatter", "FS-ATC-Chatter.exe"),
            _local("Programs", "FS-ATC-Chatter", "FS-ATC-Chatter.exe"),
            str(_REPO / "FS-ATC-Chatter" / "FS-ATC-Chatter.exe"),
        ),
        match_contains=("fs-atc-chatter", "fsatcchatter", "atc chatter"),
    ),
    SuiteProgram(
        key="crew",
        label="Crew Announcement",
        process_names=("CrewAnnouncement.exe", "crew_ansagen.exe"),
        python_script=str(_REPO / "CrewAnsagen" / "main.py"),
        match_contains=("crewansagen", "crew_ansagen", "crewannouncement"),
    ),
    SuiteProgram(
        key="crew_mail",
        label="Crew Mail (IONOS)",
        process_names=("CrewMail.exe",),
        python_script=str(_REPO / "CrewAnsagen" / "mail_main.py"),
        match_contains=("crewmail", "crew_mail"),
    ),
    SuiteProgram(
        key="panel_hub",
        label="Panel Hub",
        process_names=("PanelHub.exe", "panel_hub.exe"),
        python_script=str(_REPO / "panel_hub_main.py"),
        match_contains=("panel_hub", "panelhub"),
    ),
    SuiteProgram(
        key="ivao",
        label="IVAO",
        process_names=(
            "Altitude.exe",
            "IVAO Pilot Client.exe",
            "PilotCore.exe",
            "ivao.exe",
        ),
        exe_candidates=(
            _local("Altitude", "Pilot Client", "Altitude.exe"),
            _local("Programs", "Altitude", "Altitude.exe"),
            _local("IVAO Pilot Client", "Altitude.exe"),
            _pf("IVAO", "Altitude.exe"),
            _pf86("IVAO", "Altitude.exe"),
            _local("Programs", "IVAO Pilot Client", "Altitude.exe"),
        ),
        match_contains=("ivao", "altitude", "pilotcore"),
    ),
    SuiteProgram(
        key="vatis",
        label="vATIS",
        process_names=("vATIS.exe", "vatis.exe"),
        exe_candidates=(
            _local("Programs", "vATIS-4", "vATIS.exe"),
            _local("Programs", "vATIS", "vATIS.exe"),
            _local("vATIS-4", "vATIS.exe"),
            _local("vATIS", "vATIS.exe"),
            _pf("vATIS", "vATIS.exe"),
            _pf86("vATIS", "vATIS.exe"),
        ),
        match_contains=("vatis",),
    ),
)

MSFS_PROCESS_NAMES = (
    "FlightSimulator2024.exe",
    "FlightSimulator.exe",
    "FlightSimulator2020.exe",
)

START_GAP_S = 3.0


def _python_for_gui() -> str:
    """pythonw bevorzugt — sonst öffnet sich kein GUI-Fenster zuverlässig."""
    exe = Path(sys.executable)
    if exe.name.lower() == "python.exe":
        pythonw = exe.with_name("pythonw.exe")
        if pythonw.is_file():
            return str(pythonw)
    return str(exe)


PYTHON = _python_for_gui()
