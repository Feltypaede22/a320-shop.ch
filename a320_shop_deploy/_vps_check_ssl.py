"""Confirm nginx SSL + certbot timer. Does not delete crew files."""
from __future__ import annotations

import sys

import paramiko

HOST = "217.160.54.240"
USER = "root"
PASSWORD = "0tVBsArHqgvvafn"


def run(c, cmd):
    _, o, e = c.exec_command(cmd, timeout=60)
    print("===", cmd)
    print(o.read().decode("utf-8", "replace"))
    err = e.read().decode("utf-8", "replace")
    if err.strip():
        print(err[:800])


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(HOST, 22, USER, PASSWORD, timeout=40, allow_agent=False, look_for_keys=False)
    run(c, "cat /etc/nginx/sites-enabled/a320-pedestal-shop")
    run(c, "certbot certificates")
    run(c, "systemctl is-active certbot.timer; systemctl is-enabled certbot.timer")
    run(c, "systemctl is-active a320-pedestal-shop")
    run(c, "curl -sI https://127.0.0.1/ -H 'Host: a320-shop.ch' --insecure | head -20")
    c.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
