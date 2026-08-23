"""Upload Firmware Updater Setup nach a320-shop.ch Downloads."""
from __future__ import annotations

import hashlib
import os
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
VERSION = "1.0.0"
TITLE_DE = "SkyPanel Firmware Updater"
TITLE_EN = "SkyPanel Firmware Updater"
DESCRIPTION = (
    "Panel-Firmware von GitHub laden (RMP, ACP, TCAS, …). "
    "Deutsch / English. In-App-Updates."
)


def find_setup() -> Path:
    pattern = f"SkyPanel_FirmwareUpdater_Setup_{VERSION}.exe"
    direct = DESKTOP / pattern
    if direct.is_file():
        return direct
    matches = sorted(DESKTOP.glob("SkyPanel_FirmwareUpdater_Setup_*.exe"), key=lambda p: p.stat().st_mtime)
    if matches:
        return matches[-1]
    raise FileNotFoundError(f"Setup nicht gefunden auf Desktop: {pattern}")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    setup = find_setup()
    digest = sha256(setup)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    stored_name = f"skypanel-firmware-updater-{VERSION}-{ts}.exe"

    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, 22, USER, PASSWORD, timeout=40, allow_agent=False, look_for_keys=False)
    sftp = client.open_sftp()

    remote_dir = f"{REMOTE_WEB}/data/software"
    try:
        sftp.stat(remote_dir)
    except OSError:
        cur = ""
        for part in remote_dir.strip("/").split("/"):
            cur += "/" + part
            try:
                sftp.stat(cur)
            except OSError:
                sftp.mkdir(cur)

    remote_path = f"{remote_dir}/{stored_name}"
    print("Upload", setup, "->", remote_path)
    sftp.put(str(setup), remote_path)
    sftp.close()

    py = f"""
import sys
sys.path.insert(0, '{REMOTE_WEB}')
from app import app, get_db
from datetime import datetime, timezone

def now():
    return datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')

title = {TITLE_DE!r}
desc = {DESCRIPTION!r}
version = {VERSION!r}
stored = {stored_name!r}
original = {setup.name!r}
size = {setup.stat().st_size}
digest = {digest!r}

with app.app_context():
    with get_db() as conn:
        row = conn.execute(
            "SELECT id, stored_name FROM software_downloads WHERE title = ? AND category = 'software'",
            (title,),
        ).fetchone()
        ts = now()
        if row:
            old = row['stored_name']
            conn.execute(
                '''
                UPDATE software_downloads
                SET description = ?, version = ?, stored_name = ?, original_name = ?,
                    file_size = ?, file_sha256 = ?, updated_at = ?, active = 1, sort_order = 5
                WHERE id = ?
                ''',
                (desc, version, stored, original, size, digest, ts, row['id']),
            )
            print('updated id', row['id'])
        else:
            conn.execute(
                '''
                INSERT INTO software_downloads (
                    title, description, version, stored_name, original_name,
                    file_size, file_sha256, category, sort_order, active, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'software', 5, 1, ?, ?)
                ''',
                (title, desc, version, stored, original, size, digest, ts, ts),
            )
            print('inserted')
        conn.commit()
"""
    _, stdout, stderr = client.exec_command(
        f"cd {REMOTE_WEB} && PYTHONPATH={REMOTE_WEB} .venv/bin/python3 - <<'PY'\n{py}\nPY",
        timeout=120,
    )
    out = stdout.read().decode("utf-8", "replace")
    err = stderr.read().decode("utf-8", "replace")
    print(out.strip())
    if err.strip():
        print("ERR", err[:1500])

    client.exec_command(f"chown -R www-data:www-data {remote_dir}")
    client.close()
    print("Shop: https://a320-shop.ch/konto/downloads")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
