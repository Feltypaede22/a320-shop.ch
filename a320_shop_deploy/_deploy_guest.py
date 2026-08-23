"""Deploy guest-checkout UX files."""
from __future__ import annotations

import paramiko
from pathlib import Path

HOST = "217.160.54.240"
USER = "root"
PASSWORD = "0tVBsArHqgvvafn"
REMOTE = "/var/www/a320-pedestal-shop"
LOCAL = Path(r"C:\Users\skytycoon\Desktop\Test ordner\panel_shop")
FILES = [
    "i18n.py",
    "app.py",
    "templates/checkout.html",
    "templates/warenkorb.html",
    "templates/bestellung.html",
    "templates/_shop_nav.html",
    "templates/konto_login.html",
    "templates/konto_register.html",
]


def main() -> None:
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, 22, USER, PASSWORD, timeout=40, allow_agent=False, look_for_keys=False)
    sftp = client.open_sftp()
    remote_paths = []
    for rel in FILES:
        loc = LOCAL / rel.replace("/", "\\")
        rem = f"{REMOTE}/{rel}"
        print("upload", rel)
        sftp.put(str(loc), rem)
        remote_paths.append(rem)
    sftp.close()
    chown = " ".join(remote_paths)
    _, stdout, stderr = client.exec_command(
        f"chown www-data:www-data {chown} && systemctl restart a320-pedestal-shop && sleep 1 && systemctl is-active a320-pedestal-shop",
        timeout=60,
    )
    print(stdout.read().decode("utf-8", "replace"))
    err = stderr.read().decode("utf-8", "replace")
    if err.strip():
        print("ERR", err)
    client.close()


if __name__ == "__main__":
    main()
