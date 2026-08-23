"""Deploy shop feature updates to VPS."""
from __future__ import annotations

import sys
from pathlib import Path

import paramiko

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HOST = "217.160.54.240"
REMOTE = "/var/www/a320-pedestal-shop"
LOCAL = Path(__file__).resolve().parents[1] / "panel_shop"
FILES = [
    "app.py",
    "stock_notify.py",
    "coupons.py",
    "mailer.py",
    "i18n.py",
    "templates/produkt.html",
    "templates/bestellung.html",
    "templates/konto_bestellungen.html",
    "templates/warenkorb.html",
    "templates/checkout.html",
    "templates/admin_coupons.html",
    "templates/admin_base.html",
]


def main() -> int:
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, 22, "root", "0tVBsArHqgvvafn", timeout=40, allow_agent=False, look_for_keys=False)
    sftp = client.open_sftp()
    for rel in FILES:
        local = LOCAL / rel.replace("/", "\\")
        remote = f"{REMOTE}/{rel}"
        parent = str(Path(remote).parent).replace("\\", "/")
        parts = [p for p in parent.strip("/").split("/") if p]
        cur = ""
        for part in parts:
            cur += "/" + part
            try:
                sftp.stat(cur)
            except OSError:
                sftp.mkdir(cur)
        sftp.put(str(local), remote)
        print("upload", rel)
    sftp.close()

    _, stdout, stderr = client.exec_command(
        f"cd {REMOTE} && PYTHONPATH={REMOTE} .venv/bin/python3 - <<'PY'\n"
        "from app import init_db\n"
        "init_db()\n"
        "print('db ok')\n"
        "PY\n"
        "chown -R www-data:www-data "
        f"{REMOTE}/app.py {REMOTE}/stock_notify.py {REMOTE}/coupons.py {REMOTE}/mailer.py {REMOTE}/i18n.py "
        f"{REMOTE}/templates/produkt.html {REMOTE}/templates/bestellung.html "
        f"{REMOTE}/templates/konto_bestellungen.html {REMOTE}/templates/warenkorb.html "
        f"{REMOTE}/templates/checkout.html {REMOTE}/templates/admin_coupons.html "
        f"{REMOTE}/templates/admin_base.html\n"
        "systemctl restart a320-pedestal-shop\n"
        "sleep 2\n"
        "systemctl is-active a320-pedestal-shop",
        timeout=120,
    )
    print(stdout.read().decode("utf-8", "replace"))
    err = stderr.read().decode("utf-8", "replace")
    if err.strip():
        print("ERR", err[:800])
    client.close()
    print("done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
