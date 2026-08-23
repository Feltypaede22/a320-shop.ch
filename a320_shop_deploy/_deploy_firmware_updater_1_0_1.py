"""Deploy Firmware Updater 1.0.1 + PDFs + screenshot to a320-shop.ch downloads."""
from __future__ import annotations

import hashlib
import sys
from datetime import datetime, timezone
from pathlib import Path

import paramiko

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HOST = "217.160.54.240"
USER = "root"
PASSWORD = "0tVBsArHqgvvafn"
REMOTE_WEB = "/var/www/a320-pedestal-shop"
DESKTOP = Path(r"C:\Users\skytycoon\Desktop")
ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "firmware" / "docs"
VERSION = "1.0.4"

FENIX_DESC = (
    "SkyPanel Firmware Updater {ver} — Panel-Firmware online laden, Pro Micro flashen. "
    "WICHTIG: SkyPanel funktioniert nur mit Fenix A320 (MSFS), nicht JeeHell. DE/EN."
)
FENIX_DESC_EN = (
    "SkyPanel Firmware Updater {ver} — download panel firmware online, flash Pro Micro. "
    "IMPORTANT: SkyPanel works with Fenix A320 (MSFS) only, not JeeHell. DE/EN."
)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def find_setup() -> Path:
    name = f"SkyPanel_FirmwareUpdater_Setup_{VERSION}.exe"
    direct = DESKTOP / name
    if direct.is_file():
        return direct
    matches = sorted(DESKTOP.glob("SkyPanel_FirmwareUpdater_Setup_*.exe"), key=lambda p: p.stat().st_mtime)
    if matches:
        return matches[-1]
    raise FileNotFoundError(name)


def remote_python(body: str, client: paramiko.SSHClient) -> str:
    _, stdout, stderr = client.exec_command(
        f"cd {REMOTE_WEB} && PYTHONPATH={REMOTE_WEB} .venv/bin/python3 - <<'PY'\n{body}\nPY",
        timeout=180,
    )
    out = stdout.read().decode("utf-8", "replace")
    err = stderr.read().decode("utf-8", "replace")
    if err.strip():
        print("ERR", err[:600])
    return out.strip()


def main() -> int:
    setup = find_setup()
    preview = DOCS / "annotated" / "01_updates_de_marked.png"
    if not preview.is_file():
        preview = DOCS / "images" / "01_updates_de.png"

    uploads: list[tuple[Path, str, str, int, str]] = [
        (
            setup,
            "SkyPanel Firmware Updater",
            FENIX_DESC.format(ver=VERSION),
            5,
            "software",
        ),
        (
            DOCS / "SkyPanel_Flash_Guide_DE.pdf",
            "SkyPanel Flash-Anleitung (DE)",
            "Pro Micro flashen mit Firmware Updater. Rot markierte Klickstellen. Nur Fenix A320 (MSFS).",
            10,
            "software",
        ),
        (
            DOCS / "SkyPanel_Flash_Guide_EN.pdf",
            "SkyPanel Flash Guide (EN)",
            "Flash Pro Micro with Firmware Updater. Red click markers. Fenix A320 (MSFS) only.",
            11,
            "software",
        ),
    ]
    if preview.is_file():
        uploads.append(
            (
                preview,
                "SkyPanel Firmware Updater — Vorschau",
                "Screenshot des Firmware Updaters (Updates-Tab). SkyPanel nur fuer Fenix A320 (MSFS).",
                6,
                "software",
            )
        )

    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, 22, USER, PASSWORD, timeout=40, allow_agent=False, look_for_keys=False)
    sftp = client.open_sftp()
    remote_dir = f"{REMOTE_WEB}/data/software"

    for local, title, desc, sort_order, category in uploads:
        if not local.is_file():
            print("SKIP missing", local)
            continue
        digest = sha256(local)
        ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        ext = local.suffix.lower()
        stored = f"{local.stem.lower().replace(' ', '-')[:48]}-{ts}{ext}"
        remote_path = f"{remote_dir}/{stored}"
        print("Upload", local.name, "->", stored)
        sftp.put(str(local), remote_path)

        py = f"""
import sys
sys.path.insert(0, '{REMOTE_WEB}')
from app import app, get_db
from datetime import datetime, timezone
from pathlib import Path

def now():
    return datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')

title = {title!r}
desc = {desc!r}
stored = {stored!r}
original = {local.name!r}
size = {local.stat().st_size}
digest = {digest!r}
sort_order = {sort_order}
category = {category!r}
version = {VERSION!r} if {ext!r} == '.exe' else '1.0'

with app.app_context():
    with get_db() as conn:
        if {ext!r} == '.exe':
            old_rows = conn.execute(
                "SELECT id, stored_name FROM software_downloads WHERE title = ? AND category = 'software' AND id NOT IN (SELECT id FROM software_downloads WHERE stored_name = ?)",
                (title, stored),
            ).fetchall()
            for row in old_rows:
                conn.execute("UPDATE software_downloads SET active = 0, updated_at = ? WHERE id = ?", (now(), row['id']))
                old_path = Path('{REMOTE_WEB}/data/software') / (row['stored_name'] or '')
                if old_path.is_file() and row['stored_name'] != stored:
                    try:
                        old_path.unlink()
                    except OSError:
                        pass
        row = conn.execute(
            "SELECT id FROM software_downloads WHERE title = ? AND category = ?",
            (title, category),
        ).fetchone()
        ts = now()
        if row:
            conn.execute(
                '''UPDATE software_downloads SET description = ?, version = ?, stored_name = ?,
                   original_name = ?, file_size = ?, file_sha256 = ?, updated_at = ?, active = 1,
                   sort_order = ? WHERE id = ?''',
                (desc, version, stored, original, size, digest, ts, sort_order, row['id']),
            )
            print('updated', title)
        else:
            conn.execute(
                '''INSERT INTO software_downloads (
                    title, description, version, stored_name, original_name, file_size, file_sha256,
                    category, sort_order, active, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)''',
                (title, desc, version, stored, original, size, digest, category, sort_order, ts, ts),
            )
            print('inserted', title)
        conn.commit()
"""
        print(remote_python(py, client))

    sftp.close()
    client.exec_command(f"chown -R www-data:www-data {remote_dir}")
    client.close()
    print("Done: https://a320-shop.ch/konto/downloads")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
