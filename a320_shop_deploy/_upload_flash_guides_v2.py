"""Re-upload corrected PDF guides and preview to shop."""
from __future__ import annotations

import hashlib
import sys
from datetime import datetime, timezone
from pathlib import Path

import paramiko

HOST = "217.160.54.240"
USER = "root"
PASSWORD = "0tVBsArHqgvvafn"
REMOTE_WEB = "/var/www/a320-pedestal-shop"
DOCS = Path(__file__).resolve().parents[1] / "firmware" / "docs"

ITEMS = (
    (DOCS / "SkyPanel_Flash_Guide_DE.pdf", "SkyPanel Flash-Anleitung (DE)", "Pro Micro flashen — rote Kreise an Klickstellen. Nur Fenix A320 (MSFS).", 10),
    (DOCS / "SkyPanel_Flash_Guide_EN.pdf", "SkyPanel Flash Guide (EN)", "Flash guide with red click markers. Fenix A320 (MSFS) only.", 11),
    (DOCS / "annotated" / "01_updates_de_marked.png", "SkyPanel Firmware Updater — Vorschau", "Screenshot Updates-Tab. SkyPanel nur fuer Fenix A320 (MSFS).", 6),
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

    for local, title, desc, sort_order in ITEMS:
        if not local.is_file():
            print("SKIP", local)
            continue
        digest = sha256(local)
        ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        stored = f"{local.stem.lower().replace(' ', '-')[:40]}-{ts}{local.suffix.lower()}"
        sftp.put(str(local), f"{remote_dir}/{stored}")
        py = f"""
import sys
sys.path.insert(0, '{REMOTE_WEB}')
from app import app, get_db
from datetime import datetime, timezone
title={title!r}; desc={desc!r}; stored={stored!r}; original={local.name!r}
size={local.stat().st_size}; digest={digest!r}; sort_order={sort_order}
with app.app_context():
    with get_db() as conn:
        row=conn.execute("SELECT id FROM software_downloads WHERE title=? AND category='software'",(title,)).fetchone()
        ts=datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')
        if row:
            conn.execute("UPDATE software_downloads SET description=?, stored_name=?, original_name=?, file_size=?, file_sha256=?, updated_at=?, active=1, sort_order=? WHERE id=?",(desc,stored,original,size,digest,ts,sort_order,row['id']))
        else:
            conn.execute("INSERT INTO software_downloads (title,description,version,stored_name,original_name,file_size,file_sha256,category,sort_order,active,created_at,updated_at) VALUES (?,?,?,?,?,?,?,'software',?,1,?,?)",(title,desc,'1.1',stored,original,size,digest,sort_order,ts,ts))
        conn.commit()
        print('ok', title)
"""
        _, stdout, _ = client.exec_command(f"cd {REMOTE_WEB} && PYTHONPATH={REMOTE_WEB} .venv/bin/python3 - <<'PY'\n{py}\nPY", timeout=60)
        print(stdout.read().decode().strip())

    sftp.close()
    client.close()
    print("Done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
