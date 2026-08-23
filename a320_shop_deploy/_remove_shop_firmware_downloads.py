"""Remove firmware HEX downloads from shop (category=firmware)."""
from __future__ import annotations

import sys

import paramiko

HOST = "217.160.54.240"
USER = "root"
PASSWORD = "0tVBsArHqgvvafn"
REMOTE_WEB = "/var/www/a320-pedestal-shop"


def main() -> int:
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, 22, USER, PASSWORD, timeout=40, allow_agent=False, look_for_keys=False)

    py = f"""
import sys
from pathlib import Path
sys.path.insert(0, '{REMOTE_WEB}')
from app import app, get_db
from datetime import datetime, timezone

def now():
    return datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')

storage = Path('{REMOTE_WEB}/data/software')

with app.app_context():
    with get_db() as conn:
        rows = conn.execute(
            "SELECT id, title, stored_name FROM software_downloads WHERE category = 'firmware'"
        ).fetchall()
        for row in rows:
            conn.execute(
                "UPDATE software_downloads SET active = 0, updated_at = ? WHERE id = ?",
                (now(), row['id']),
            )
            stored = row['stored_name'] or ''
            if stored:
                p = storage / stored
                if p.is_file():
                    try:
                        p.unlink()
                    except OSError:
                        pass
            print('removed', row['title'], stored)
        conn.commit()
        print('done', len(rows), 'firmware entries deactivated')
"""
    _, stdout, stderr = client.exec_command(
        f"cd {REMOTE_WEB} && PYTHONPATH={REMOTE_WEB} .venv/bin/python3 - <<'PY'\n{py}\nPY",
        timeout=120,
    )
    print(stdout.read().decode("utf-8", "replace"))
    err = stderr.read().decode("utf-8", "replace")
    if err.strip():
        print("ERR", err[:500])
    client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
