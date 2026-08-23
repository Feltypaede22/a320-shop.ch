"""Deploy SkyPanel Main installer to a320-shop.ch downloads."""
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
VERSION = "0.5.2"

TITLE = "SkyPanel"
DESC = (
    "SkyPanel {ver} — Cockpit-Software für Fenix A320 (MSFS). "
    "Fenix Connect, Panel-Steuerung, MCDU/FCU. Nur Fenix, nicht JeeHell. DE/EN."
)
DESC_EN = (
    "SkyPanel {ver} — cockpit software for Fenix A320 (MSFS). "
    "Fenix Connect, panel control, MCDU/FCU. Fenix only, not JeeHell. DE/EN."
)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def find_setup() -> Path:
    name = f"SkyPanel_Setup_{VERSION}.exe"
    direct = DESKTOP / name
    if direct.is_file():
        return direct
    matches = sorted(DESKTOP.glob("SkyPanel_Setup_*.exe"), key=lambda p: p.stat().st_mtime)
    if matches:
        return matches[-1]
    raise FileNotFoundError(name)


def main() -> int:
    setup = find_setup()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    stored = f"skypanel_setup_{VERSION}-{stamp}.exe"
    digest = sha256(setup)
    size = setup.stat().st_size
    desc = DESC.format(ver=VERSION)

    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, 22, USER, PASSWORD, timeout=40, allow_agent=False, look_for_keys=False)
    sftp = client.open_sftp()
    remote_dir = f"{REMOTE_WEB}/data/software"
    try:
        sftp.stat(remote_dir)
    except OSError:
        sftp.mkdir(remote_dir)
    print(f"Upload {setup.name} -> {stored}")
    sftp.put(str(setup), f"{remote_dir}/{stored}")
    sftp.close()

    py = f"""
from datetime import datetime, timezone
from app import get_db
now = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')
title = {TITLE!r}
desc = {desc!r}
stored = {stored!r}
original = {setup.name!r}
size = {size}
digest = {digest!r}
version = {VERSION!r}
with get_db() as conn:
    row = conn.execute(
        "SELECT id FROM software_downloads WHERE title = ? AND category = 'software'",
        (title,),
    ).fetchone()
    if row:
        conn.execute(
            '''UPDATE software_downloads SET description = ?, version = ?, stored_name = ?,
               original_name = ?, file_size = ?, file_sha256 = ?, updated_at = ?, active = 1
               WHERE id = ?''',
            (desc, version, stored, original, size, digest, now, row['id']),
        )
        print('updated', title)
    else:
        conn.execute(
            '''INSERT INTO software_downloads
               (title, description, version, stored_name, original_name, file_size,
                file_sha256, category, sort_order, active, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, 'software', 1, 1, ?, ?)''',
            (title, desc, version, stored, original, size, digest, now, now),
        )
        print('inserted', title)
    conn.commit()
"""
    _, stdout, stderr = client.exec_command(
        f"cd {REMOTE_WEB} && PYTHONPATH={REMOTE_WEB} .venv/bin/python3 - <<'PY'\n{py}\nPY",
        timeout=120,
    )
    print(stdout.read().decode("utf-8", "replace").strip())
    err = stderr.read().decode("utf-8", "replace")
    if err.strip():
        print("ERR", err[:500])
    client.close()
    print(f"Done: https://a320-shop.ch/konto/downloads")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
