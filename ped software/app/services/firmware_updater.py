"""GitHub-Firmware-Updates — Dateiname = Panelname (z. B. RMP.hex, ATC-TCAS.hex)."""

from __future__ import annotations

import json
import shutil
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from app.models.panels import PANEL_FIRMWARE_SPECS, PANEL_BY_NAME, PanelFirmwareSpec
from app.runtime_paths import firmware_cache_dir
from app.services.settings_manager import SettingsManager


@dataclass
class PanelFirmwareStatus:
    panel_name: str
    filename: str
    local_version: str
    remote_version: str
    update_available: bool
    on_github: bool
    download_url: str = ""
    local_path: str = ""
    slug: str = ""
    title: str = ""
    github_path: str = ""
    description: str = ""


@dataclass
class GithubPanelEntry:
    slug: str
    title: str
    panel_name: str
    filename: str
    version: str
    description: str
    github_path: str
    download_url: str


@dataclass
class FirmwareReleaseInfo:
    tag: str
    name: str
    published_at: str
    assets: dict[str, str]
    panel_meta: dict[str, GithubPanelEntry] | None = None
    repo: str = ""
    branch: str = "main"


class FirmwareUpdater:
    MANIFEST_NAME = "manifest.json"
    GITHUB_MANIFEST_PATH = "firmware/manifest.json"
    GITHUB_PANELS_PREFIX = "firmware/panels"

    def __init__(
        self,
        project_root: str | Path | None = None,
        *,
        github_only: bool = False,
    ) -> None:
        self._root = Path(project_root or Path.cwd())
        self._settings = SettingsManager()
        self._github_only = github_only
        self._cache_dir = firmware_cache_dir()

    @property
    def cache_dir(self) -> Path:
        return self._cache_dir

    def specs(self) -> list[PanelFirmwareSpec]:
        return list(PANEL_FIRMWARE_SPECS)

    def parse_repo(self, repo: str) -> tuple[str, str] | None:
        cleaned = repo.strip().rstrip("/")
        if not cleaned:
            return None
        if cleaned.startswith("https://github.com/"):
            cleaned = cleaned.removeprefix("https://github.com/")
        if cleaned.startswith("github.com/"):
            cleaned = cleaned.removeprefix("github.com/")
        parts = cleaned.split("/")
        if len(parts) < 2:
            return None
        owner = parts[0].strip()
        name = parts[1].strip()
        if not owner or not name:
            return None
        return owner, name

    def fetch_latest_release(self, repo: str) -> FirmwareReleaseInfo:
        parsed = self.parse_repo(repo)
        if parsed is None:
            raise ValueError("Invalid GitHub repository")

        owner, name = parsed
        # Panel-HEX liegen im Repo-Tree (firmware/manifest.json), nicht in
        # App-Releases (SkyPanelFirmwareUpdater_*.zip). Zuerst Manifest/Snapshot.
        try:
            snapshot = self._fetch_repo_firmware_snapshot(owner, name)
            if snapshot.assets:
                return snapshot
        except Exception:
            snapshot = None

        url = f"https://api.github.com/repos/{owner}/{name}/releases/latest"
        try:
            payload = self._http_get_json(url, not_found_message="No GitHub release found")
        except ValueError as exc:
            if snapshot is not None:
                return snapshot
            if "No GitHub release found" not in str(exc):
                return self._fetch_git_repo_snapshot(owner, name)
            raise

        tag = str(payload.get("tag_name") or payload.get("name") or "unknown")
        release_name = str(payload.get("name") or tag)
        published_at = str(payload.get("published_at") or "")

        assets: dict[str, str] = {}
        for asset in payload.get("assets") or []:
            asset_name = str(asset.get("name") or "").strip()
            download_url = str(asset.get("browser_download_url") or "").strip()
            # Nur echte Panel-Firmware aus Release-Assets (nicht App-ZIPs).
            if asset_name and download_url and asset_name.lower().endswith(".hex"):
                assets[asset_name] = download_url

        if not assets:
            if snapshot is not None:
                return snapshot
            raise ValueError("No panel firmware found on GitHub")

        return FirmwareReleaseInfo(
            tag=tag,
            name=release_name,
            published_at=published_at,
            assets=assets,
            panel_meta=None,
            repo=f"{owner}/{name}",
        )

    def _fetch_repo_firmware_snapshot(self, owner: str, name: str) -> FirmwareReleaseInfo:
        branch = self._detect_repo_branch(owner, name)
        repo = f"{owner}/{name}"
        manifest = self._fetch_github_manifest(owner, name, branch)
        if manifest:
            return self._release_from_github_manifest(manifest, owner, name, branch, repo)

        assets: dict[str, str] = {}
        panel_meta: dict[str, GithubPanelEntry] = {}
        for spec in PANEL_FIRMWARE_SPECS:
            for prefix in (self.GITHUB_PANELS_PREFIX, "panels"):
                github_path = f"{prefix}/{spec.repo_dir}/{spec.filename}"
                quoted_path = urllib.parse.quote(github_path, safe="/")
                url = (
                    f"https://raw.githubusercontent.com/{owner}/{name}/{branch}/{quoted_path}"
                )
                if self._url_exists(url):
                    assets[spec.filename] = url
                    panel_meta[spec.panel_name] = GithubPanelEntry(
                        slug=spec.repo_dir,
                        title=spec.panel_name,
                        panel_name=spec.panel_name,
                        filename=spec.filename,
                        version=branch,
                        description="",
                        github_path=github_path,
                        download_url=url,
                    )
                    break
        return FirmwareReleaseInfo(
            tag=branch,
            name=f"GitHub {branch}",
            published_at="",
            assets=assets,
            panel_meta=panel_meta or None,
            repo=repo,
            branch=branch,
        )

    def _fetch_github_manifest(self, owner: str, name: str, branch: str) -> dict | None:
        quoted = urllib.parse.quote(self.GITHUB_MANIFEST_PATH, safe="/")
        url = f"https://raw.githubusercontent.com/{owner}/{name}/{branch}/{quoted}"
        try:
            request = urllib.request.Request(
                url,
                headers={"User-Agent": "FenixControlPanel-FirmwareUpdater"},
            )
            with urllib.request.urlopen(request, timeout=20) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError, OSError):
            return None
        return payload if isinstance(payload, dict) else None

    def _release_from_github_manifest(
        self,
        manifest: dict,
        owner: str,
        name: str,
        branch: str,
        repo: str,
    ) -> FirmwareReleaseInfo:
        manifest_version = str(manifest.get("version") or branch)
        panels = manifest.get("panels") or []
        assets: dict[str, str] = {}
        panel_meta: dict[str, GithubPanelEntry] = {}

        for entry in panels:
            if not isinstance(entry, dict):
                continue
            slug = str(entry.get("slug") or "").strip()
            panel_name = str(entry.get("panel_name") or "").strip()
            filename = str(entry.get("filename") or "").strip()
            if not slug or not panel_name or not filename:
                continue

            github_path = f"{self.GITHUB_PANELS_PREFIX}/{slug}/{filename}"
            quoted_path = urllib.parse.quote(github_path, safe="/")
            url = f"https://raw.githubusercontent.com/{owner}/{name}/{branch}/{quoted_path}"
            if not self._url_exists(url):
                continue

            version = str(entry.get("version") or manifest_version)
            meta = GithubPanelEntry(
                slug=slug,
                title=str(entry.get("title") or panel_name),
                panel_name=panel_name,
                filename=filename,
                version=version,
                description=str(entry.get("description") or ""),
                github_path=github_path,
                download_url=url,
            )
            assets[filename] = url
            panel_meta[panel_name] = meta

        return FirmwareReleaseInfo(
            tag=manifest_version,
            name=f"manifest {manifest_version}",
            published_at="",
            assets=assets,
            panel_meta=panel_meta or None,
            repo=repo,
            branch=branch,
        )

    def _detect_repo_branch(self, owner: str, name: str) -> str:
        for branch in ("main", "master"):
            readme_url = (
                f"https://raw.githubusercontent.com/{owner}/{name}/{branch}/README.md"
            )
            if self._url_exists(readme_url):
                return branch
        return "main"

    def _fetch_git_repo_snapshot(self, owner: str, name: str) -> FirmwareReleaseInfo:
        repo_root = self.local_repo_root()
        if repo_root is None or not (repo_root / ".git").exists():
            raise ValueError("GitHub repository not accessible")
        remote_url = self._run_git(repo_root, ["remote", "get-url", "origin"]).strip()
        if f"{owner}/{name}".lower() not in remote_url.lower():
            raise ValueError("GitHub repository not accessible")
        try:
            self._run_git(repo_root, ["fetch", "origin"])
        except ValueError:
            pass
        branch = self._git_branch_name(repo_root)
        try:
            revision = self._run_git(repo_root, ["rev-parse", f"origin/{branch}"]).strip()
        except ValueError:
            revision = self._run_git(repo_root, ["rev-parse", "HEAD"]).strip()
        assets: dict[str, str] = {}
        for spec in PANEL_FIRMWARE_SPECS:
            candidate = repo_root / "panels" / spec.repo_dir / spec.filename
            if candidate.exists():
                assets[spec.filename] = f"git+repo://{spec.panel_name}"
        return FirmwareReleaseInfo(
            tag=revision[:8],
            name=f"Git Repo {branch}",
            published_at="",
            assets=assets,
            panel_meta=None,
            repo=f"{owner}/{name}",
            branch=branch,
        )

    def _git_branch_name(self, repo_root: Path) -> str:
        try:
            branch = self._run_git(repo_root, ["rev-parse", "--abbrev-ref", "HEAD"]).strip()
        except ValueError:
            branch = "main"
        if branch in {"HEAD", ""}:
            return "main"
        return branch

    def _sync_repo_from_git(self) -> Path:
        repo_root = self.local_repo_root()
        if repo_root is None or not (repo_root / ".git").exists():
            raise ValueError("Lokales Firmware-Git-Repo nicht gefunden.")
        branch = self._git_branch_name(repo_root)
        self._run_git(repo_root, ["fetch", "origin"])
        self._run_git(repo_root, ["pull", "--ff-only", "origin", branch])
        return repo_root

    def get_local_version(self, panel_name: str) -> str:
        manifest = self._load_manifest()
        entry = manifest.get(panel_name)
        if entry and entry.get("version"):
            return str(entry["version"])

        if self._github_only:
            cached = self.cached_firmware_path(panel_name)
            if cached and cached.exists():
                if entry and entry.get("version"):
                    return str(entry["version"])
                return "cached"
            return "—"

        repo_path = self.repo_firmware_path(panel_name)
        if repo_path and repo_path.exists():
            revision = self._local_repo_revision()
            if revision:
                return revision
            return "repo-local"

        spec = PANEL_BY_NAME.get(panel_name)
        if spec is None:
            return "—"

        cached = self.cached_firmware_path(panel_name)
        if cached and cached.exists():
            return "cached"

        if spec.project_dir:
            built = (
                self._root
                / spec.project_dir
                / ".pio"
                / "build"
                / "promicro16"
                / "firmware.hex"
            )
            if built.exists():
                return "local-build"

            if spec.controller == "pico":
                uf2 = self._root / spec.project_dir / "build" / spec.filename.replace(".uf2", "_firmware.uf2")
                hyd = self._root / spec.project_dir / "hyd_fuel_firmware.uf2"
                if uf2.exists() or hyd.exists():
                    return "local-build"

        return "—"

    def _local_repo_revision(self) -> str:
        repo_root = self.local_repo_root()
        if repo_root is None or not (repo_root / ".git").exists():
            return ""
        try:
            revision = self._run_git(repo_root, ["rev-parse", "HEAD"]).strip()
        except ValueError:
            return ""
        return revision[:8] if revision else ""

    def cached_firmware_path(self, panel_name: str) -> Path | None:
        spec = PANEL_BY_NAME.get(panel_name)
        meta_slug = self._manifest_slug_for_panel(panel_name)
        if spec is None and not meta_slug:
            return None
        filename = spec.filename if spec else ""
        if meta_slug:
            for candidate in (
                self._cache_dir / meta_slug / filename,
                self._cache_dir / filename,
            ):
                if filename and candidate.is_file():
                    return candidate
        if spec:
            path = self._cache_dir / spec.filename
            return path if path.exists() else None
        return None

    def _manifest_slug_for_panel(self, panel_name: str) -> str:
        manifest = self._load_manifest()
        entry = manifest.get(panel_name)
        if isinstance(entry, dict):
            github_path = str(entry.get("github_path") or "")
            if github_path.startswith(f"{self.GITHUB_PANELS_PREFIX}/"):
                parts = github_path.split("/")
                if len(parts) >= 3:
                    return parts[2]
        spec = PANEL_BY_NAME.get(panel_name)
        return spec.repo_dir if spec else ""

    def local_repo_root(self) -> Path | None:
        raw = self._settings.firmware_repo_path
        if not raw:
            return None
        return Path(raw)

    def panel_repo_dir(self, panel_name: str) -> Path | None:
        spec = PANEL_BY_NAME.get(panel_name)
        root = self.local_repo_root()
        if root is None:
            return None
        repo_dir = spec.repo_dir if spec else ""
        if not repo_dir:
            return None
        for sub in ("panels", self.GITHUB_PANELS_PREFIX):
            candidate = root / sub / repo_dir
            if candidate.is_dir():
                return candidate
        return root / self.GITHUB_PANELS_PREFIX / repo_dir

    def repo_firmware_path(self, panel_name: str) -> Path | None:
        spec = PANEL_BY_NAME.get(panel_name)
        panel_dir = self.panel_repo_dir(panel_name)
        if spec is None or panel_dir is None or not panel_dir.exists():
            return None
        direct = panel_dir / spec.filename
        if direct.exists():
            return direct
        for candidate in panel_dir.rglob(spec.filename):
            if candidate.is_file():
                return candidate
        return None

    def _project_firmware_path(self, panel_name: str) -> Path | None:
        spec = PANEL_BY_NAME.get(panel_name)
        if spec is None or not spec.project_dir:
            return None

        if spec.controller == "pro_micro" and spec.filename:
            named = self._root / spec.project_dir / spec.filename
            if named.exists():
                return named

        if spec.controller == "pro_micro":
            built = (
                self._root
                / spec.project_dir
                / ".pio"
                / "build"
                / "promicro16"
                / "firmware.hex"
            )
            return built if built.exists() else None

        for candidate in (
            self._root / spec.project_dir / "hyd_fuel_firmware.uf2",
            self._root / spec.project_dir / "build" / "hyd_fuel_firmware.uf2",
        ):
            if candidate.exists():
                return candidate
        return None

    def initialize_repo_structure(
        self,
        repo_root: str | Path,
        *,
        copy_existing: bool = True,
    ) -> list[Path]:
        root = Path(repo_root)
        created: list[Path] = []
        panels_root = root / "panels"
        panels_root.mkdir(parents=True, exist_ok=True)
        created.append(panels_root)

        for spec in PANEL_FIRMWARE_SPECS:
            panel_dir = panels_root / spec.repo_dir
            panel_dir.mkdir(parents=True, exist_ok=True)
            created.append(panel_dir)

            manifest_path = panel_dir / "manifest.json"
            manifest = {
                "panel_name": spec.panel_name,
                "profile_key": spec.profile_key,
                "controller": spec.controller,
                "filename": spec.filename,
                "project_dir": spec.project_dir or "",
            }
            manifest_path.write_text(
                json.dumps(manifest, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )

            readme_path = panel_dir / "README.md"
            if not readme_path.exists():
                readme_path.write_text(
                    (
                        f"# {spec.panel_name}\n\n"
                        f"- Standarddatei: `{spec.filename}`\n"
                        f"- Profil: `{spec.profile_key}`\n"
                        f"- Controller: `{spec.controller}`\n"
                        "- Neue Firmware mit demselben Dateinamen hier ablegen.\n"
                    ),
                    encoding="utf-8",
                )

            if copy_existing:
                source = self.cached_firmware_path(spec.panel_name) or self._project_firmware_path(
                    spec.panel_name
                )
                if source and source.exists():
                    shutil.copy2(source, panel_dir / spec.filename)

        return created

    def local_downloaded_path(self, panel_name: str) -> Path | None:
        cached = self.cached_firmware_path(panel_name)
        if cached and cached.exists():
            return cached
        if self._github_only:
            return None
        repo_path = self.repo_firmware_path(panel_name)
        if repo_path and repo_path.exists():
            return repo_path
        return None

    def resolve_firmware_path(self, panel_name: str) -> Path | None:
        cached = self.cached_firmware_path(panel_name)
        if cached and cached.exists():
            return cached
        if self._github_only:
            return None
        repo_path = self.repo_firmware_path(panel_name)
        if repo_path:
            return repo_path
        spec = PANEL_BY_NAME.get(panel_name)
        if spec is None or not spec.project_dir:
            return None
        return self._project_firmware_path(panel_name)

    def cached_panel_version(self, panel_name: str) -> str:
        manifest = self._load_manifest()
        entry = manifest.get(panel_name)
        if isinstance(entry, dict) and entry.get("version"):
            return str(entry["version"])
        return ""

    def export_to_desktop(self, panel_name: str) -> Path:
        return self.export_to_folder(panel_name, str(Path.home() / "Desktop"))

    def export_to_folder(self, panel_name: str, folder: str | Path) -> Path:
        source = self.cached_firmware_path(panel_name)
        if source is None or not source.is_file():
            raise ValueError(f"Firmware not downloaded: {panel_name}")
        dest_dir = Path(folder)
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / source.name
        shutil.copy2(source, dest)
        return dest

    def display_title(
        self,
        panel_name: str,
        release: FirmwareReleaseInfo | None = None,
    ) -> str:
        if release and release.panel_meta and panel_name in release.panel_meta:
            title = str(release.panel_meta[panel_name].title or "").strip()
            if title:
                return title
        spec = PANEL_BY_NAME.get(panel_name)
        return spec.panel_name if spec else panel_name

    def pro_micro_panel_names(self) -> list[str]:
        return [
            spec.panel_name
            for spec in PANEL_FIRMWARE_SPECS
            if spec.controller == "pro_micro"
        ]

    def build_status(
        self,
        release: FirmwareReleaseInfo | None,
    ) -> list[PanelFirmwareStatus]:
        rows: list[PanelFirmwareStatus] = []
        entries: list[tuple[str, str, str, str, str, str]] = []

        if release and release.panel_meta:
            for panel_name, meta in release.panel_meta.items():
                entries.append(
                    (
                        panel_name,
                        meta.filename,
                        meta.title,
                        meta.slug,
                        meta.github_path,
                        meta.description,
                    )
                )
        else:
            for spec in PANEL_FIRMWARE_SPECS:
                entries.append(
                    (
                        spec.panel_name,
                        spec.filename,
                        spec.panel_name,
                        spec.repo_dir,
                        f"{self.GITHUB_PANELS_PREFIX}/{spec.repo_dir}/{spec.filename}",
                        "",
                    )
                )

        for panel_name, filename, title, slug, github_path, description in entries:
            spec = PANEL_BY_NAME.get(panel_name)
            local_version = self.get_local_version(panel_name)
            meta = release.panel_meta.get(panel_name) if release and release.panel_meta else None
            remote_version = meta.version if meta else (release.tag if release else "—")
            on_github = bool(release and filename in release.assets)
            update_available = False
            download_url = ""

            if release and on_github:
                download_url = release.assets[filename]
                manifest = self._load_manifest()
                entry = manifest.get(panel_name, {})
                installed = str(entry.get("version") or "")
                local_copy = self.local_downloaded_path(panel_name)
                compare_version = meta.version if meta else release.tag
                update_available = not (
                    local_copy is not None
                    and (local_version == compare_version or installed == compare_version)
                )
            elif release:
                remote_version = "—"

            local_download = self.local_downloaded_path(panel_name)
            display_version = "—"
            if on_github and release:
                online_ver = meta.version if meta else release.tag
                if local_download:
                    display_version = self.cached_panel_version(panel_name) or online_ver
                else:
                    display_version = online_ver

            rows.append(
                PanelFirmwareStatus(
                    panel_name=panel_name,
                    filename=filename,
                    local_version=local_version,
                    remote_version=display_version,
                    update_available=update_available,
                    on_github=on_github,
                    download_url=download_url,
                    local_path=str(local_download) if local_download else "",
                    slug=slug,
                    title=title,
                    github_path=github_path if on_github else "",
                    description=description,
                )
            )
        return rows

    def download_panel_firmware(
        self,
        panel_name: str,
        release: FirmwareReleaseInfo,
        *,
        save_dir: str | Path | None = None,
    ) -> Path:
        meta = release.panel_meta.get(panel_name) if release.panel_meta else None
        spec = PANEL_BY_NAME.get(panel_name)
        filename = spec.filename if spec else (meta.filename if meta else "")
        if not filename:
            raise ValueError(f"Unknown panel: {panel_name}")

        download_url = release.assets.get(filename)
        if not download_url:
            raise ValueError(f"No GitHub asset named {filename}")

        panel_meta = release.panel_meta.get(panel_name) if release.panel_meta else None
        meta_version = panel_meta.version if panel_meta else release.tag

        if download_url.startswith("git+repo://"):
            self._sync_repo_from_git()
            target = self.repo_firmware_path(panel_name)
            if target is None or not target.exists():
                raise ValueError(f"Firmware im Git-Repo nicht gefunden: {filename}")
            manifest = self._load_manifest()
            manifest[panel_name] = {
                "version": meta_version,
                "filename": filename,
                "downloaded_at": datetime.now(timezone.utc).isoformat(),
                "release_name": release.name,
                "github_path": panel_meta.github_path if panel_meta else "",
                "source_repo": release.repo or "",
            }
            self._save_manifest(manifest)
            return target

        target = self._cache_dir / (panel_meta.slug if panel_meta else "panels") / filename
        target.parent.mkdir(parents=True, exist_ok=True)
        self._http_download(download_url, target)

        manifest = self._load_manifest()
        manifest[panel_name] = {
            "version": meta_version,
            "filename": filename,
            "downloaded_at": datetime.now(timezone.utc).isoformat(),
            "release_name": release.name,
            "github_path": panel_meta.github_path if panel_meta else "",
            "source_repo": release.repo or "",
        }
        self._save_manifest(manifest)
        if save_dir:
            dest_dir = Path(save_dir)
            dest_dir.mkdir(parents=True, exist_ok=True)
            user_copy = dest_dir / filename
            shutil.copy2(target, user_copy)
            return user_copy
        return target

    def panel_for_connected_firmware(self, probed_panel: str) -> str | None:
        from app.services.serial_devices import normalize_panel_name

        normalized = normalize_panel_name(probed_panel)
        return normalized if normalized in PANEL_BY_NAME else None

    def _load_manifest(self) -> dict:
        path = self._cache_dir / self.MANIFEST_NAME
        if not path.exists():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        return data if isinstance(data, dict) else {}

    def _save_manifest(self, manifest: dict) -> None:
        path = self._cache_dir / self.MANIFEST_NAME
        path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    def _http_get_json(self, url: str, *, not_found_message: str = "GitHub HTTP 404") -> dict:
        request = urllib.request.Request(
            url,
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": "FenixControlPanel-FirmwareUpdater",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                payload = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise ValueError(not_found_message) from exc
            raise ValueError(f"GitHub HTTP {exc.code}") from exc
        except urllib.error.URLError as exc:
            raise ValueError(str(exc.reason)) from exc

        data = json.loads(payload)
        if not isinstance(data, dict):
            raise ValueError("Invalid GitHub response")
        return data

    def _http_download(self, url: str, target: Path) -> None:
        request = urllib.request.Request(
            url,
            headers={"User-Agent": "FenixControlPanel-FirmwareUpdater"},
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                data = response.read()
        except urllib.error.URLError as exc:
            raise ValueError(str(exc.reason)) from exc
        target.write_bytes(data)

    def _url_exists(self, url: str) -> bool:
        request = urllib.request.Request(
            url,
            headers={"User-Agent": "FenixControlPanel-FirmwareUpdater"},
            method="HEAD",
        )
        try:
            with urllib.request.urlopen(request, timeout=20):
                return True
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return False
            return False
        except urllib.error.URLError:
            return False

    def _run_git(self, repo_root: Path, args: list[str]) -> str:
        try:
            completed = subprocess.run(
                ["git", "-C", str(repo_root), *args],
                check=True,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=60,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise ValueError(f"Git-Fehler: {exc}") from exc
        return (completed.stdout or completed.stderr or "").strip()
