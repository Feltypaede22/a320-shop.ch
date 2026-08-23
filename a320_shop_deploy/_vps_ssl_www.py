"""Add www to the existing Let's Encrypt cert. Does not touch crew-announcement files."""
from __future__ import annotations

import sys

import paramiko

HOST = "217.160.54.240"
USER = "root"
PASSWORD = "0tVBsArHqgvvafn"


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, 22, USER, PASSWORD, timeout=40, allow_agent=False, look_for_keys=False)
    cmd = (
        "certbot --nginx -d a320-shop.ch -d www.a320-shop.ch --expand "
        "--non-interactive --agree-tos --register-unsafely-without-email --redirect"
    )
    _, stdout, stderr = client.exec_command(cmd, timeout=180)
    print(stdout.read().decode("utf-8", "replace")[-2000:])
    print(stderr.read().decode("utf-8", "replace")[-800:])
    client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
