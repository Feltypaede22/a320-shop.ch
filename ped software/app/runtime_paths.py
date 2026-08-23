"""Writable paths for logs, locks, and user data when installed under Program Files."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

_ORG = "SkyTycoon"
_SHARED_APP_KEY = "SkyPanel"


def is_frozen() -> bool:
    from app.services.app_paths import is_frozen as _is_frozen

    return _is_frozen()


def bundle_root() -> Path:
    from app.services.app_paths import bundle_root as _bundle_root

    return _bundle_root()


def runtime_root() -> Path:
    from app.services.app_paths import runtime_root as _runtime_root

    return _runtime_root()


def writable_app_dir(app_key: str) -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
    if not base:
        base = str(Path.home() / "AppData" / "Local")
    path = Path(base) / _ORG / app_key
    path.mkdir(parents=True, exist_ok=True)
    return path


def data_file(app_key: str, filename: str) -> Path:
    return writable_app_dir(app_key) / filename


def configure_stdio_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        if stream is None:
            continue
        try:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
        except Exception:
            pass


def user_data_dir(app_key: str = _SHARED_APP_KEY) -> Path:
    """Writable data/ — dev: Projektordner, installiert: %LOCALAPPDATA%."""
    if is_frozen():
        path = writable_app_dir(app_key) / "data"
    else:
        path = bundle_root() / "data"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _bundled_data_candidates(relative: str) -> list[Path]:
    name = Path(relative)
    candidates: list[Path] = []
    for root in (bundle_root(), runtime_root()):
        candidates.append(root / "data" / name)
        candidates.append(root / "_internal" / "data" / name)
    return candidates


def ensure_user_data_file(relative: str, *, app_key: str = _SHARED_APP_KEY) -> Path:
    dest = user_data_dir(app_key) / relative
    if dest.is_file():
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    for src in _bundled_data_candidates(relative):
        if src.is_file():
            shutil.copy2(src, dest)
            return dest
    return dest


def pcbs_json_path() -> Path:
    return ensure_user_data_file("pcbs.json")


def firmware_cache_dir() -> Path:
    path = user_data_dir() / "firmware_cache"
    path.mkdir(parents=True, exist_ok=True)
    if not is_frozen():
        return path
    try:
        has_files = any(path.iterdir())
    except OSError:
        has_files = False
    if has_files:
        return path
    for src in (
        bundle_root() / "data" / "firmware_cache",
        runtime_root() / "_internal" / "data" / "firmware_cache",
        runtime_root() / "data" / "firmware_cache",
    ):
        if not src.is_dir():
            continue
        try:
            if not any(src.iterdir()):
                continue
        except OSError:
            continue
        shutil.copytree(src, path, dirs_exist_ok=True)
        break
    return path


def flash_history_path() -> Path:
    return user_data_dir() / "flash_history.json"


def open_append_log(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    return open(path, "a", encoding="utf-8")
