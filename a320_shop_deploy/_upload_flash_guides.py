"""Upload flash guide PDFs to a320-shop.ch Downloads."""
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
DOCS = Path(__file__).resolve().parents[1] / "firmware" / "docs"
GUIDES = (
    (
        DOCS / "SkyPanel_Flash_Guide_DE.pdf",
        "SkyPanel Flash-Anleitung (DE)",
        "Pro Micro flashen mit dem SkyPanel Firmware Updater — Schritt für Schritt.",
        10,
    ),
    (
        DOCS / "SkyPanel_Flash_Guide_EN.pdf",
        "SkyPanel Flash Guide (EN)",
        "Flash Arduino Pro Micro with the SkyPanel Firmware Updater — step by step.",
        11,
    ),
)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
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

    for local, title, desc, sort_order in GUIDES:
        if not local.is_file():
            raise FileNotFoundError(local)
        digest = sha256(local)
        ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        stored = f"{local.stem.lower().replace(' ', '-')}-{ts}.pdf"
        remote_path = f"{remote_dir}/{stored}"
        print("Upload", local.name, "->", remote_path)
        sftp.put(str(local), remote_path)

        py = f"""
import sys
sys.path.insert(0, '{REMOTE_WEB}')
from app import app, get_db
from datetime import datetime, timezone

def now():
    return datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')

title = {title!r}
desc = {desc!r}
stored = {stored!r}
original = {local.name!r}
size = {local.stat().st_size}
digest = {digest!r}
sort_order = {sort_order}

with app.app_context():
    with get_db() as conn:
        row = conn.execute(
            "SELECT id, stored_name FROM software_downloads WHERE title = ? AND category = 'software'",
            (title,),
        ).fetchone()
        ts = now()
        if row:
            conn.execute(
                '''UPDATE software_downloads SET description = ?, version = '1.0', stored_name = ?,
                   original_name = ?, file_size = ?, file_sha256 = ?, updated_at = ?, active = 1,
                   sort_order = ? WHERE id = ?''',
                (desc, stored, original, size, digest, ts, sort_order, row['id']),
            )
            print('updated', title, row['id'])
        else:
            conn.execute(
                '''INSERT INTO software_downloads (
                    title, description, version, stored_name, original_name, file_size, file_sha256,
                    category, sort_order, active, created_at, updated_at
                ) VALUES (?, ?, '1.0', ?, ?, ?, ?, 'software', ?, 1, ?, ?)''',
                (title, desc, stored, original, size, digest, sort_order, ts, ts),
            )
            print('inserted', title)
        conn.commit()
"""
        _, stdout, stderr = client.exec_command(
            f"cd {REMOTE_WEB} && PYTHONPATH={REMOTE_WEB} .venv/bin/python3 - <<'PY'\n{py}\nPY",
            timeout=120,
        )
        print(stdout.read().decode("utf-8", "replace").strip())
        err = stderr.read().decode("utf-8", "replace").strip()
        if err:
            print("ERR", err[:800])

    sftp.close()
    client.exec_command(f"chown -R www-data:www-data {remote_dir}")
    client.close()
    print("Shop: https://a320-shop.ch/konto/downloads")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
