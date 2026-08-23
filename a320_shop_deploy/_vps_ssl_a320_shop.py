"""Issue Let's Encrypt cert for a320-shop.ch without touching crew-announcement nginx file."""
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
        "certbot --nginx -d a320-shop.ch "
        "--non-interactive --agree-tos --register-unsafely-without-email --redirect"
    )
    _, stdout, stderr = client.exec_command(cmd, timeout=180)
    print(stdout.read().decode("utf-8", "replace")[-2500:])
    print(stderr.read().decode("utf-8", "replace")[-1500:])
    _, o, _ = client.exec_command(
        "curl -sI -H 'Host: a320-shop.ch' http://127.0.0.1/ | head -12; "
        "ls /etc/nginx/sites-enabled; ls /var/www",
        timeout=30,
    )
    print(o.read().decode("utf-8", "replace"))
    client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
