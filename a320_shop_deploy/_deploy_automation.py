"""Deploy automation files and install nightly cron."""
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
    "mailer.py",
    "automation.py",
    "night_check.py",
    "i18n.py",
    "templates/checkout.html",
]

CRON = (
    f"15 3 * * * cd {REMOTE} && "
    f".venv/bin/python night_check.py >> {REMOTE}/print_output/night_check.log 2>&1"
)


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
chown -R www-data:www-data {REMOTE}/app.py {REMOTE}/mailer.py {REMOTE}/automation.py {REMOTE}/night_check.py {REMOTE}/i18n.py {REMOTE}/templates/checkout.html
mkdir -p {REMOTE}/backups {REMOTE}/print_output
chown -R www-data:www-data {REMOTE}/backups {REMOTE}/print_output
systemctl restart a320-pedestal-shop
sleep 2
systemctl is-active a320-pedestal-shop
# cron for night check (idempotent)
(crontab -l 2>/dev/null | grep -v 'night_check.py'; echo '{CRON}') | crontab -
crontab -l | grep night_check || true
cd {REMOTE}
.venv/bin/python - <<'PY'
from app import init_db
init_db()
print('db_ok')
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
