"""GitHub → Shop Firmware-Sync (ein Eintrag pro Panel, alte Datei wird ersetzt)."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

GITHUB_REPO = (os.environ.get("FIRMWARE_GITHUB_REPO") or "Feltypaede22/a320-shop.ch").strip()
GITHUB_BRANCH = (os.environ.get("FIRMWARE_GITHUB_BRANCH") or "main").strip()
MANIFEST_PATH = "firmware/manifest.json"
PANELS_PREFIX = "firmware/panels"


def now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _raw_url(rel_path: str) -> str:
    quoted = urllib.parse.quote(rel_path.replace("\\", "/").lstrip("/"), safe="/")
    return f"https://raw.githubusercontent.com/{GITHUB_REPO}/{GITHUB_BRANCH}/{quoted}"


def _http_get_bytes(url: str, *, timeout: int = 120) -> bytes:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "SkyPanel-Shop-FirmwareSync/1.0"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _http_get_json(url: str) -> dict:
    data = _http_get_bytes(url, timeout=30)
    parsed = json.loads(data.decode("utf-8"))
    if not isinstance(parsed, dict):
        raise ValueError("manifest.json ist kein JSON-Objekt")
    return parsed


def fetch_github_manifest() -> dict:
    return _http_get_json(_raw_url(MANIFEST_PATH))


def firmware_storage_dir() -> Path:
    from app import APP_DIR

    d = APP_DIR / "data" / "firmware"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _delete_stored_file(stored_name: str | None) -> None:
    if not stored_name:
        return
    path = firmware_storage_dir() / Path(stored_name).name
    try:
        if path.is_file():
            path.unlink()
    except OSError:
        pass


def _upsert_firmware_row(
    conn: sqlite3.Connection,
    *,
    slug: str,
    title: str,
    description: str,
    version: str,
    stored_name: str,
    original_name: str,
    file_size: int,
    sort_order: int,
) -> tuple[str, int]:
    existing = conn.execute(
        "SELECT id, stored_name, file_sha256 FROM software_downloads WHERE firmware_slug = ?",
        (slug,),
    ).fetchone()

    ts = now_utc()
    path = firmware_storage_dir() / stored_name
    digest = _sha256(path.read_bytes()) if path.is_file() else ""

    if existing and existing["file_sha256"] == digest and digest:
        conn.execute(
            """
            UPDATE software_downloads
            SET title = ?, description = ?, version = ?, updated_at = ?, active = 1
            WHERE id = ?
            """,
            (title, description, version, ts, int(existing["id"])),
        )
        return "unchanged", int(existing["id"])

    if existing:
        old_stored = existing["stored_name"]
        conn.execute(
            """
            UPDATE software_downloads SET
                title = ?, description = ?, version = ?,
                stored_name = ?, original_name = ?, file_size = ?,
                file_sha256 = ?, active = 1, sort_order = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                title,
                description,
                version,
                stored_name,
                original_name,
                file_size,
                digest,
                sort_order,
                ts,
                int(existing["id"]),
            ),
        )
        if old_stored and old_stored != stored_name:
            _delete_stored_file(old_stored)
        return "updated", int(existing["id"])

    cur = conn.execute(
        """
        INSERT INTO software_downloads (
            title, description, version, stored_name, original_name,
            file_size, file_sha256, product_id, active, sort_order,
            category, firmware_slug, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, 1, ?, 'firmware', ?, ?, ?)
        """,
        (
            title,
            description,
            version,
            stored_name,
            original_name,
            file_size,
            digest,
            sort_order,
            slug,
            ts,
            ts,
        ),
    )
    return "created", int(cur.lastrowid)


def sync_firmware_from_github(conn: sqlite3.Connection) -> dict:
    manifest = fetch_github_manifest()
    panels = manifest.get("panels") or []
    if not isinstance(panels, list):
        raise ValueError("manifest.panels fehlt oder ist ungültig")

    results: list[dict] = []
    errors: list[str] = []

    for idx, entry in enumerate(panels):
        if not isinstance(entry, dict):
            continue
        slug = str(entry.get("slug") or "").strip().lower()
        filename = Path(str(entry.get("filename") or "")).name
        title = str(entry.get("title") or slug or filename).strip()
        version = str(entry.get("version") or manifest.get("version") or "").strip()
        description = str(entry.get("description") or entry.get("panel_name") or "").strip()
        if not slug or not filename:
            errors.append(f"Eintrag #{idx + 1}: slug/filename fehlt")
            continue

        rel = f"{PANELS_PREFIX}/{slug}/{filename}"
        url = _raw_url(rel)
        try:
            blob = _http_get_bytes(url)
        except urllib.error.HTTPError as exc:
            errors.append(f"{slug}: HTTP {exc.code} ({rel})")
            continue
        except urllib.error.URLError as exc:
            errors.append(f"{slug}: {exc.reason}")
            continue

        if len(blob) < 32:
            errors.append(f"{slug}: Datei zu klein")
            continue

        stored = f"{slug}-{version or 'fw'}-{filename}".replace(" ", "_")
        dest = firmware_storage_dir() / stored
        dest.write_bytes(blob)

        action, row_id = _upsert_firmware_row(
            conn,
            slug=slug,
            title=title,
            description=description,
            version=version,
            stored_name=stored,
            original_name=filename,
            file_size=len(blob),
            sort_order=100 + idx,
        )
        results.append(
            {
                "slug": slug,
                "title": title,
                "action": action,
                "id": row_id,
                "bytes": len(blob),
            }
        )

    conn.commit()
    return {
        "ok": len(errors) == 0 or len(results) > 0,
        "repo": GITHUB_REPO,
        "branch": GITHUB_BRANCH,
        "manifest_version": str(manifest.get("version") or ""),
        "synced": results,
        "errors": errors,
    }


def find_local_firmware_root() -> Path | None:
    candidates = [
        Path(__file__).resolve().parent.parent / "firmware",
        Path("/var/www/a320-shop-firmware"),
    ]
    extra = (os.environ.get("FIRMWARE_LOCAL_ROOT") or "").strip()
    if extra:
        candidates.insert(0, Path(extra))
    for root in candidates:
        if (root / "manifest.json").is_file():
            return root
    return None


def sync_firmware_from_local(conn: sqlite3.Connection, root: Path | None = None) -> dict:
    if root is None:
        root = find_local_firmware_root()
    if root is None:
        raise FileNotFoundError("Lokaler firmware/-Ordner mit manifest.json nicht gefunden")

    manifest_path = root / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    panels = manifest.get("panels") or []
    results: list[dict] = []
    errors: list[str] = []

    for idx, entry in enumerate(panels):
        if not isinstance(entry, dict):
            continue
        slug = str(entry.get("slug") or "").strip().lower()
        filename = Path(str(entry.get("filename") or "")).name
        title = str(entry.get("title") or slug).strip()
        version = str(entry.get("version") or "").strip()
        description = str(entry.get("description") or "").strip()
        src = root / "panels" / slug / filename
        if not src.is_file():
            errors.append(f"{slug}: {src.name} fehlt lokal")
            continue
        blob = src.read_bytes()
        stored = f"{slug}-{version or 'fw'}-{filename}".replace(" ", "_")
        dest = firmware_storage_dir() / stored
        dest.write_bytes(blob)
        action, row_id = _upsert_firmware_row(
            conn,
            slug=slug,
            title=title,
            description=description,
            version=version,
            stored_name=stored,
            original_name=filename,
            file_size=len(blob),
            sort_order=100 + idx,
        )
        results.append({"slug": slug, "title": title, "action": action, "id": row_id})

    conn.commit()
    return {"ok": True, "source": "local", "synced": results, "errors": errors}
