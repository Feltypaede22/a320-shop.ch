"""Update-Pruefung und Download fuer SkyPanel (GitHub / Manifest)."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from app.services.app_paths import bundle_root, runtime_root
from app.services.app_version import app_version
from app.services.settings_manager import SettingsManager
from app.services.update_source import update_manifest_urls

USER_AGENT = "SkyPanel-Updater/1.0"


def _public_error(exc: BaseException | str) -> str:
    text = str(exc)
    lowered = text.lower()
    if "github" in lowered or "raw.githubusercontent" in lowered or "ibiza" in lowered:
        return "offline"
    if "404" in text or "Not Found" in text:
        return "offline"
    if len(text) > 120:
        return text[:120] + "…"
    return text


@dataclass
class UpdateInfo:
    version: str
    channel: str = "stable"
    mandatory: bool = False
    breaking: bool = False
    changelog: str = ""
    download_url: str = ""
    sha256: str = ""
    size: int = 0
    release_notes_url: str = ""
    offline: bool = False
    error: str = ""
    current_version: str = ""
    raw: dict = field(default_factory=dict)

    @property
    def available(self) -> bool:
        if self.offline or self.error or not self.version:
            return False
        return _version_newer(self.version, self.current_version or app_version())


def _version_tuple(text: str) -> tuple[int, ...]:
    parts: list[int] = []
    for chunk in str(text or "0").strip().lstrip("vV").split("."):
        num = ""
        for ch in chunk:
            if ch.isdigit():
                num += ch
            else:
                break
        parts.append(int(num or 0))
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts[:4])


def _version_newer(remote: str, local: str) -> bool:
    return _version_tuple(remote) > _version_tuple(local)


def _http_json(url: str, timeout: float = 12.0) -> dict:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Manifest ist kein JSON-Objekt")
    return data


def _pick_asset(release: dict, channel: str, *, kind: str = "main") -> dict:
    assets = release.get("assets") or []
    if not isinstance(assets, list):
        return {}
    scored: list[tuple[int, dict]] = []
    for asset in assets:
        if not isinstance(asset, dict):
            continue
        name = str(asset.get("name") or "").lower()
        if not name.endswith(".zip"):
            continue
        if "setup" in name or "inno" in name:
            continue
        is_fw_app = "firmware" in name and "updater" in name
        if kind == "main" and is_fw_app:
            continue
        if kind == "firmware_app" and not is_fw_app:
            continue
        score = 0
        if "skypanel" in name:
            score += 3
        if is_fw_app:
            score += 4
        if channel == "beta" and "beta" in name:
            score += 3
        if channel == "stable" and "beta" not in name:
            score += 2
        scored.append((score, asset))
    if not scored:
        return {}
    scored.sort(key=lambda x: x[0], reverse=True)
    return scored[0][1]


def _normalize_manifest(
    data: dict,
    *,
    channel: str,
    current: str,
    asset_kind: str = "main",
) -> UpdateInfo:
    if "tag_name" in data or "assets" in data:
        tag = str(data.get("tag_name") or data.get("name") or "").lstrip("vV")
        asset = _pick_asset(data, channel, kind=asset_kind)
        body = str(data.get("body") or "")
        breaking = bool(data.get("breaking"))
        mandatory = bool(data.get("mandatory") or breaking)
        return UpdateInfo(
            version=tag,
            channel=channel,
            mandatory=mandatory,
            breaking=breaking,
            changelog=body,
            download_url=str(asset.get("browser_download_url") or ""),
            sha256=str(data.get("sha256") or asset.get("digest") or "").replace("sha256:", ""),
            size=int(asset.get("size") or 0),
            release_notes_url=str(data.get("html_url") or ""),
            current_version=current,
            raw=data,
        )

    block = data
    if channel in data and isinstance(data.get(channel), dict):
        block = data[channel]
    elif "channels" in data and isinstance(data["channels"], dict):
        ch = data["channels"].get(channel) or data["channels"].get("stable") or {}
        if isinstance(ch, dict):
            block = ch

    ver = str(block.get("version") or data.get("version") or "").strip()
    return UpdateInfo(
        version=ver,
        channel=str(block.get("channel") or channel),
        mandatory=bool(block.get("mandatory") or block.get("breaking") or data.get("mandatory")),
        breaking=bool(block.get("breaking") or data.get("breaking")),
        changelog=str(block.get("changelog") or block.get("notes") or data.get("changelog") or ""),
        download_url=str(block.get("download_url") or block.get("url") or ""),
        sha256=str(block.get("sha256") or "").strip(),
        size=int(block.get("size") or 0),
        release_notes_url=str(block.get("release_notes_url") or ""),
        current_version=current,
        raw=data,
    )


def should_auto_check(settings: SettingsManager) -> bool:
    if not settings.update_auto_check:
        return False
    last = settings.update_last_check_ts
    interval = settings.update_check_hours * 3600.0
    return (time.time() - last) >= interval


def is_ignored(settings: SettingsManager, info: UpdateInfo) -> bool:
    if info.mandatory or info.breaking:
        return False
    if settings.update_ignore_version != info.version:
        return False
    return settings.update_ignore_until_ts > time.time()


def _load_local_manifest(channel: str) -> UpdateInfo | None:
    current = app_version()
    for root in (runtime_root(), bundle_root()):
        path = root / "updates" / "latest.json"
        try:
            if not path.is_file():
                continue
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                continue
            info = _normalize_manifest(data, channel=channel, current=current)
            if info.version:
                return info
        except Exception:
            continue
    return None


def check_for_updates(settings: SettingsManager) -> UpdateInfo:
    current = app_version()
    urls = update_manifest_urls(settings.update_channel, settings.update_repo)
    last_err = ""
    for url in urls:
        try:
            if "api.github.com" in url and url.rstrip("/").endswith("/releases"):
                req = urllib.request.Request(
                    url,
                    headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"},
                )
                with urllib.request.urlopen(req, timeout=12.0) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                if isinstance(payload, list) and payload:
                    data = payload[0] if isinstance(payload[0], dict) else {}
                else:
                    data = {}
            else:
                data = _http_json(url)
            info = _normalize_manifest(
                data,
                channel=settings.update_channel,
                current=current,
                asset_kind="main",
            )
            if not info.version:
                last_err = "empty"
                continue
            # Release ohne SkyPanel-ZIP (nur Firmware-Updater) → weiterprobieren.
            if ("tag_name" in data or "assets" in data) and not info.download_url:
                last_err = "no_main_asset"
                continue
            settings.set_update_last_check_ts(time.time())
            return info
        except urllib.error.HTTPError as exc:
            last_err = _public_error(exc)
            continue
        except urllib.error.URLError as exc:
            last_err = _public_error(exc.reason if hasattr(exc, "reason") else exc)
            continue
        except Exception as exc:
            last_err = _public_error(exc)
            continue

    local = _load_local_manifest(settings.update_channel)
    if local is not None:
        settings.set_update_last_check_ts(time.time())
        return local

    return UpdateInfo(
        version="",
        current_version=current,
        offline=True,
        error=last_err or "offline",
    )


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


ProgressCb = Callable[[int, int], None]
CancelCb = Callable[[], bool]


class DownloadCancelled(Exception):
    """Download vom Nutzer abgebrochen."""


def download_update(
    info: UpdateInfo,
    *,
    dest_dir: Path | None = None,
    on_progress: ProgressCb | None = None,
    should_cancel: CancelCb | None = None,
) -> Path:
    if not info.download_url:
        raise ValueError("Kein Download-Link")
    dest_dir = dest_dir or (runtime_root() / "updates")
    dest_dir.mkdir(parents=True, exist_ok=True)
    name = info.download_url.rstrip("/").split("/")[-1] or f"SkyPanel_{info.version}.zip"
    name_l = name.lower()
    if not name_l.endswith(".zip") or "setup" in name_l or "inno" in name_l:
        raise ValueError("Ungueltiges Update-Paket (nur ZIP).")
    target = dest_dir / name
    req = urllib.request.Request(info.download_url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=60.0) as resp, target.open("wb") as out:
            total = int(resp.headers.get("Content-Length") or info.size or 0)
            done = 0
            while True:
                if should_cancel is not None and should_cancel():
                    raise DownloadCancelled()
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                done += len(chunk)
                if on_progress:
                    on_progress(done, total)
    except DownloadCancelled:
        try:
            target.unlink(missing_ok=True)
        except Exception:
            pass
        raise
    if info.sha256:
        digest = sha256_file(target)
        expect = info.sha256.lower().replace("sha256:", "").strip()
        if digest.lower() != expect:
            try:
                target.unlink(missing_ok=True)
            except Exception:
                pass
            raise ValueError("SHA256-Pruefung fehlgeschlagen")
    return target


def ignore_until_days(settings: SettingsManager, info: UpdateInfo, days: int = 7) -> None:
    settings.set_update_ignore(info.version, time.time() + days * 86400.0)


def _clean_env_for_updater() -> dict[str, str]:
    env = os.environ.copy()
    drop_prefixes = ("QT_", "QML", "PYSIDE", "SHIBOKEN")
    drop_exact = {"PYTHONPATH", "PYTHONHOME", "PYTHONEXECUTABLE", "PYTHONNOUSERSITE", "TCL_LIBRARY", "TK_LIBRARY"}
    for key in list(env.keys()):
        up = key.upper()
        if up in drop_exact or up.startswith(drop_prefixes):
            env.pop(key, None)
    return env


def launch_installer(package: Path, *, app_dir: Path | None = None) -> None:
    import tempfile

    app_dir = app_dir or runtime_root()
    backup_name = "-"
    pid = os.getpid()
    cwd = str(tempfile.gettempdir())
    env = _clean_env_for_updater()

    updater_candidates = [
        app_dir / "SkyPanelUpdater.exe",
        app_dir / "tools" / "SkyPanelUpdater.exe",
        bundle_root() / "tools" / "SkyPanelUpdater.exe",
        bundle_root() / "SkyPanelUpdater.exe",
    ]
    updater_path: Path | None = None
    for updater in updater_candidates:
        if not updater.is_file():
            continue
        target = app_dir / "SkyPanelUpdater.exe"
        if updater.resolve() != target.resolve():
            try:
                shutil.copy2(updater, target)
                updater = target
            except Exception:
                pass
        updater_path = updater
        break
    if updater_path is None:
        raise FileNotFoundError("SkyPanelUpdater.exe fehlt")

    create_no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    detached = getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
    new_group = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
    breakaway = 0x01000000
    flags = create_no_window | detached | new_group | breakaway

    launcher = Path(cwd) / f"sp_launch_upd_{pid}.cmd"
    launcher.write_text(
        "\r\n".join(
            [
                "@echo off",
                "set QT_PLUGIN_PATH=",
                "set QT_QPA_PLATFORM_PLUGIN_PATH=",
                "set QT_QPA_PLATFORM=",
                "set QML2_IMPORT_PATH=",
                "set PYTHONPATH=",
                "set PYTHONHOME=",
                f'start "" "{updater_path}" "{package}" "{app_dir}" {pid} {backup_name}',
                'del "%~f0" >nul 2>&1',
                "",
            ]
        ),
        encoding="utf-8",
    )
    subprocess.Popen(
        ["cmd.exe", "/c", str(launcher)],
        cwd=cwd,
        env=env,
        close_fds=True,
        creationflags=flags,
    )
