"""Startet die separate Fenix RMP/TCAS GUI."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from app.services.rmp_companion import gui_running, write_open_request

_ROOT = Path(__file__).resolve().parents[2]
_SCRIPT = _ROOT / "fenix_rmp_gui.py"


def launch_rmp_gui(slot: str = "captain") -> tuple[bool, str]:
    if not _SCRIPT.is_file():
        return False, f"Nicht gefunden: {_SCRIPT}"
    if gui_running():
        write_open_request(slot)
        return True, "already_running"
    creationflags = 0
    if sys.platform == "win32":
        creationflags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    subprocess.Popen(
        [sys.executable, str(_SCRIPT), "--slot", slot],
        cwd=str(_ROOT),
        creationflags=creationflags,
        close_fds=False,
    )
    return True, "started"
