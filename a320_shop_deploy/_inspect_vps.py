"""Read-only inspect of IONOS VPS. Does not delete anything."""
from __future__ import annotations

import sys

import paramiko

HOST = "217.160.54.240"
USER = "root"
PASSWORD = "0tVBsArHqgvvafn"


def run(client: paramiko.SSHClient, cmd: str) -> None:
    _, stdout, stderr = client.exec_command(cmd, timeout=60)
    print("===", cmd)
    print(stdout.read().decode("utf-8", "replace"))
    err = stderr.read().decode("utf-8", "replace")
    if err.strip():
        print("ERR", err[:1500])


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, 22, USER, PASSWORD, timeout=40, allow_agent=False, look_for_keys=False)
    run(client, "ls -la /var/www")
    run(client, "ls -la /etc/nginx/sites-enabled")
    run(client, "ss -tlnp")
    run(client, "python3 --version")
    run(client, "nginx -t")
    client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
