"""Status-Austausch zwischen Fenix Control Panel und Fenix RMP GUI."""
from __future__ import annotations

import json
import time
from pathlib import Path

from app.runtime_paths import user_data_dir


def status_path() -> Path:
    return user_data_dir() / "rmp_companion.json"


def lock_path() -> Path:
    return user_data_dir() / "rmp_gui.lock"


def _load_status() -> dict:
    path = status_path()
    try:
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _save_status(data: dict) -> None:
    path = status_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def write_control_status(*, fenix_connect: bool, msfs_connected: bool) -> None:
    data = _load_status()
    data["control"] = {
        "fenix_connect": fenix_connect,
        "msfs_connected": msfs_connected,
        "updated_at": time.time(),
    }
    _save_status(data)


def write_open_request(slot: str) -> None:
    data = _load_status()
    data["open_request"] = {
        "slot": slot,
        "updated_at": time.time(),
    }
    _save_status(data)


def read_open_request(max_age_sec: float = 10.0) -> str | None:
    data = _load_status()
    req = data.get("open_request")
    if not isinstance(req, dict):
        return None
    updated = float(req.get("updated_at", 0))
    if time.time() - updated > max_age_sec:
        return None
    slot = str(req.get("slot", "") or "")
    return slot or None


def clear_open_request() -> None:
    data = _load_status()
    if "open_request" in data:
        data.pop("open_request", None)
        _save_status(data)


def write_rmp_status(
    *,
    msfs_connected: bool,
    lvars_ready: bool = False,
    message: str = "",
    slot: str = "",
) -> None:
    data = _load_status()
    data["rmp"] = {
        "msfs_connected": msfs_connected,
        "lvars_ready": lvars_ready,
        "message": message,
        "slot": slot,
        "updated_at": time.time(),
    }
    _save_status(data)


def read_control_status(max_age_sec: float = 8.0) -> dict:
    data = _load_status()
    control = data.get("control")
    if isinstance(control, dict):
        updated = float(control.get("updated_at", 0))
        if time.time() - updated <= max_age_sec:
            return control
    updated = float(data.get("updated_at", 0))
    if updated and time.time() - updated <= max_age_sec:
        return data
    return {}


def read_fenix_control_status(max_age_sec: float = 45.0) -> dict:
    data = _load_status()
    control = data.get("control")
    if not isinstance(control, dict):
        if data.get("source") == "fenix_control":
            updated = float(data.get("updated_at", 0))
            if time.time() - updated <= max_age_sec:
                return data
        return {}
    updated = float(control.get("updated_at", 0))
    if time.time() - updated > max_age_sec:
        return {}
    return control


def read_rmp_status(max_age_sec: float = 8.0) -> dict:
    data = _load_status()
    rmp = data.get("rmp")
    if not isinstance(rmp, dict):
        return {}
    updated = float(rmp.get("updated_at", 0))
    if time.time() - updated > max_age_sec:
        return {}
    return rmp


def mark_gui_running(pid: int) -> None:
    path = lock_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(str(pid), encoding="utf-8")


def clear_gui_running() -> None:
    try:
        lock_path().unlink(missing_ok=True)
    except OSError:
        pass


def gui_running() -> bool:
    try:
        pid_text = lock_path().read_text(encoding="utf-8").strip()
        pid = int(pid_text)
    except (OSError, ValueError):
        return False
    if pid <= 0:
        return False
    try:
        import os

        os.kill(pid, 0)
        return True
    except OSError:
        clear_gui_running()
        return False
