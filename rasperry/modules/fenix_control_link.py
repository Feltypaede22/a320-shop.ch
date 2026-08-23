"""
Erkennt, ob Fenix Control Panel / Panel Hub laeuft.

Kopplung Home-Cockpit <-> ped software:
  - Control OFFEN  -> UDP kommt vom Panel (DoorDisplayUdpDispatcher + DOME)
  - Control ZU     -> Warnung; optionale Standalone-Bridge

Stabilisierung: Status wechselt erst nach 2 gleichen Messungen (gegen Flackern).
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

DEFAULT_PED = Path(r"C:\Users\skytycoon\Desktop\ped software")

# Debounce fuer UI/Kopplung
_stable_running: Optional[bool] = None
_pending_running: Optional[bool] = None
_pending_count: int = 0
_STABLE_NEEDED: int = 2


@dataclass(frozen=True)
class FenixControlStatus:
    running: bool
    detail: str
    source: str


def ped_software_dir() -> Path:
    try:
        import config

        raw = getattr(config, "FENIX_CONTROL_PATH", "") or os.environ.get(
            "PED_SOFTWARE", ""
        )
        if raw:
            return Path(raw)
    except Exception:  # noqa: BLE001
        pass
    return Path(os.environ.get("PED_SOFTWARE", str(DEFAULT_PED)))


def _lock_held(lock_path: Path) -> bool:
    if not lock_path.is_file():
        return False
    try:
        import msvcrt
    except ImportError:
        return False
    fh = None
    try:
        fh = open(lock_path, "r+b")  # noqa: SIM115
        msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        return False
    except OSError:
        return True
    finally:
        if fh is not None:
            try:
                fh.close()
            except OSError:
                pass


def _process_match() -> Optional[tuple[bool, str]]:
    try:
        import psutil
    except ImportError:
        return None

    ped = ped_software_dir()
    ped_key = str(ped.resolve()).lower() if ped.is_dir() else "ped software"
    ped_name = ped.name.lower() if ped.name else "ped software"

    for proc in psutil.process_iter(["pid", "name", "cmdline", "cwd"]):
        try:
            info = proc.info
            cmdline_list = info.get("cmdline") or []
            cmdline = " ".join(cmdline_list).lower()
            cwd = (info.get("cwd") or "").lower()
            pid = info.get("pid")
        except (psutil.Error, TypeError, ValueError):
            continue

        if not cmdline:
            continue

        # Bridge / Home-Cockpit nie als Control Panel werten
        if "test rasperry" in cmdline or "test raspberry" in cmdline:
            continue
        if "simconnect_lvar_bridge" in cmdline:
            continue

        in_ped = (
            ped_key in cmdline
            or ped_key in cwd
            or ped_name in cmdline
            or "ped software" in cmdline
            or "ped software" in cwd
        )
        if not in_ped:
            continue

        is_main = (
            "\\main.py" in cmdline
            or "/main.py" in cmdline
            or cmdline.rstrip().endswith("main.py")
            or " main.py" in cmdline
        )
        is_hub = "panel_hub" in cmdline and "main.py" not in cmdline
        if is_main or is_hub:
            kind = "Panel Hub" if is_hub and not is_main else "Fenix Control Panel"
            return True, f"{kind} pid={pid}"

    return False, "offline"


def _raw_probe() -> FenixControlStatus:
    matched = _process_match()
    if matched is not None:
        running, detail = matched
        if running:
            return FenixControlStatus(True, detail, "process")

    lock_path = ped_software_dir() / "fenix_main.lock"
    if _lock_held(lock_path):
        return FenixControlStatus(True, "fenix_main.lock gehalten", "lock")

    if matched is not None:
        return FenixControlStatus(False, "offline", "process")
    return FenixControlStatus(False, "offline (psutil fehlt?)", "none")


def probe_fenix_control() -> FenixControlStatus:
    """Stabilisierter Status (2 gleiche Roh-Messungen)."""
    global _stable_running, _pending_running, _pending_count

    raw = _raw_probe()
    if _stable_running is None:
        _stable_running = raw.running
        _pending_running = raw.running
        _pending_count = _STABLE_NEEDED
        return raw

    if raw.running == _stable_running:
        _pending_running = raw.running
        _pending_count = 0
        return FenixControlStatus(raw.running, raw.detail, raw.source)

    if raw.running == _pending_running:
        _pending_count += 1
    else:
        _pending_running = raw.running
        _pending_count = 1

    if _pending_count >= _STABLE_NEEDED:
        _stable_running = raw.running
        return FenixControlStatus(raw.running, raw.detail, raw.source)

    # Noch nicht stabil: alten Status behalten
    return FenixControlStatus(
        bool(_stable_running),
        raw.detail + " (stabilisiere…)",
        raw.source,
    )


def is_fenix_control_running() -> bool:
    return probe_fenix_control().running
