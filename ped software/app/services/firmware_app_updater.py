"""In-App-Updates für den SkyPanel Firmware Updater (wie SkyPanel Main)."""
from __future__ import annotations

import time

from app.services import app_updater
from app.services.firmware_app_version import firmware_app_version
from app.services.settings_manager import SettingsManager
from app.services.update_source import firmware_updater_manifest_urls

UpdateInfo = app_updater.UpdateInfo
DownloadCancelled = app_updater.DownloadCancelled
download_update = app_updater.download_update
launch_installer = app_updater.launch_installer
sha256_file = app_updater.sha256_file


def should_auto_check(settings: SettingsManager) -> bool:
    if not settings.fw_app_update_auto_check:
        return False
    last = settings.fw_app_update_last_check_ts
    interval = settings.fw_app_update_check_hours * 3600.0
    return (time.time() - last) >= interval


def is_ignored(settings: SettingsManager, info: UpdateInfo) -> bool:
    if info.mandatory or info.breaking:
        return False
    if settings.fw_app_update_ignore_version != info.version:
        return False
    return settings.fw_app_update_ignore_until_ts > time.time()


def ignore_until_days(settings: SettingsManager, info: UpdateInfo, days: int = 7) -> None:
    settings.set_fw_app_update_ignore(info.version, time.time() + days * 86400.0)


def check_for_updates(settings: SettingsManager) -> UpdateInfo:
    current = firmware_app_version()
    urls = firmware_updater_manifest_urls(
        settings.fw_app_update_channel,
        settings.fw_app_update_repo,
    )
    last_err = ""
    for url in urls:
        try:
            if "api.github.com" in url and url.rstrip("/").endswith("/releases"):
                import json
                import urllib.error
                import urllib.request

                req = urllib.request.Request(
                    url,
                    headers={
                        "User-Agent": app_updater.USER_AGENT,
                        "Accept": "application/vnd.github+json",
                    },
                )
                with urllib.request.urlopen(req, timeout=12.0) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                if isinstance(payload, list) and payload:
                    data = payload[0] if isinstance(payload[0], dict) else {}
                else:
                    data = {}
            else:
                data = app_updater._http_json(url)
            info = app_updater._normalize_manifest(
                data,
                channel=settings.fw_app_update_channel,
                current=current,
                asset_kind="firmware_app",
            )
            info.current_version = current
            if not info.version:
                last_err = "empty"
                continue
            if ("tag_name" in data or "assets" in data) and not info.download_url:
                last_err = "no_fw_asset"
                continue
            settings.set_fw_app_update_last_check_ts(time.time())
            return info
        except Exception as exc:
            last_err = app_updater._public_error(exc)
            continue

    local = _load_local_manifest(settings.fw_app_update_channel, current)
    if local is not None:
        settings.set_fw_app_update_last_check_ts(time.time())
        return local

    return UpdateInfo(
        version="",
        current_version=current,
        offline=True,
        error=last_err or "offline",
    )


def _load_local_manifest(channel: str, current: str) -> UpdateInfo | None:
    from pathlib import Path

    from app.services.app_paths import runtime_root

    path = runtime_root() / "updates" / "firmware-updater" / "latest.json"
    try:
        if not path.is_file():
            return None
        import json

        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        info = app_updater._normalize_manifest(data, channel=channel, current=current)
        info.current_version = current
        if info.version:
            return info
    except Exception:
        return None
    return None
