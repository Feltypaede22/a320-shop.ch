"""Interne Update-Quelle — nicht in der UI anzeigen."""
from __future__ import annotations

from app.services.settings_manager import DEFAULT_UPDATE_REPO, DEFAULT_FW_APP_UPDATE_REPO


def update_repo_slug(repo: str | None = None) -> str:
    text = str(repo or DEFAULT_UPDATE_REPO).strip().strip("/")
    if "/" not in text:
        return DEFAULT_UPDATE_REPO
    return text


def update_manifest_urls(channel: str, repo: str | None = None) -> list[str]:
    ch = "beta" if str(channel or "").lower() == "beta" else "stable"
    slug = update_repo_slug(repo)
    return [
        f"https://raw.githubusercontent.com/{slug}/main/updates/latest.json",
        f"https://raw.githubusercontent.com/{slug}/master/updates/latest.json",
        f"https://raw.githubusercontent.com/{slug}/main/latest.json",
        f"https://raw.githubusercontent.com/{slug}/master/latest.json",
        (
            f"https://api.github.com/repos/{slug}/releases"
            if ch == "beta"
            else f"https://api.github.com/repos/{slug}/releases/latest"
        ),
    ]


def firmware_updater_manifest_urls(channel: str, repo: str | None = None) -> list[str]:
    ch = "beta" if str(channel or "").lower() == "beta" else "stable"
    slug = update_repo_slug(repo or DEFAULT_FW_APP_UPDATE_REPO)
    rel = "updates/firmware-updater/latest.json"
    return [
        f"https://raw.githubusercontent.com/{slug}/main/{rel}",
        f"https://raw.githubusercontent.com/{slug}/master/{rel}",
        (
            f"https://api.github.com/repos/{slug}/releases"
            if ch == "beta"
            else f"https://api.github.com/repos/{slug}/releases/latest"
        ),
    ]
