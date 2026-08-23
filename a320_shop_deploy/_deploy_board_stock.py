"""Deploy shop features + print Gmail IMAP reminder."""
from __future__ import annotations

import sys
from pathlib import Path

import paramiko

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HOST = "217.160.54.240"
USER = "root"
PASSWORD = "0tVBsArHqgvvafn"
REMOTE = "/var/www/a320-pedestal-shop"
LOCAL = Path(r"C:\Users\skytycoon\Desktop\Test ordner\panel_shop")
FILES = [
    "app.py",
    "automation.py",
    "warehouse.py",
    "templates/admin.html",
    "templates/admin_base.html",
    "templates/admin_auftraege.html",
    "templates/admin_coming_soon.html",
]


def main() -> int:
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, 22, USER, PASSWORD, timeout=40, allow_agent=False, look_for_keys=False)
    sftp = client.open_sftp()
    for rel in FILES:
        sftp.put(str(LOCAL / rel.replace("/", "\\")), f"{REMOTE}/{rel}")
        print("upload", rel)
    sftp.close()
    cmd = f"""
set -e
chown -R www-data:www-data {REMOTE}/app.py {REMOTE}/automation.py {REMOTE}/warehouse.py {REMOTE}/templates
systemctl restart a320-pedestal-shop
sleep 2
systemctl is-active a320-pedestal-shop
cd {REMOTE}
.venv/bin/python - <<'PY'
from app import init_db, get_db
from automation import maybe_alert_low_stock, ensure_min_stock_column
init_db()
with get_db() as c:
    ensure_min_stock_column(c)
    c.execute("UPDATE products SET min_stock = 5 WHERE id = 24")
    c.commit()
    r = c.execute("SELECT id,name,stock,min_stock,coming_soon FROM products WHERE id=24").fetchone()
    print(dict(r))
print('ok')
PY
"""
    _, stdout, stderr = client.exec_command(cmd, timeout=180)
    print(stdout.read().decode("utf-8", "replace"))
    err = stderr.read().decode("utf-8", "replace")
    if err.strip():
        print("ERR", err[:2500])
    client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
