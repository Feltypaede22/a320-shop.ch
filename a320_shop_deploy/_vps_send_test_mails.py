"""Upload and run mail test on VPS shop venv."""
from __future__ import annotations

import sys
from pathlib import Path

import paramiko

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HOST = "217.160.54.240"
USER = "root"
PASSWORD = "0tVBsArHqgvvafn"
LOCAL = Path(r"C:\Users\skytycoon\Desktop\Test ordner\a320_shop_deploy\_send_all_test_mails_remote.py")
REMOTE = "/tmp/_send_all_test_mails_remote.py"


def main() -> int:
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, 22, USER, PASSWORD, timeout=40, allow_agent=False, look_for_keys=False)
    sftp = client.open_sftp()
    sftp.put(str(LOCAL), REMOTE)
    sftp.close()
    cmd = (
        "cd /var/www/a320-pedestal-shop && "
        "PYTHONPATH=/var/www/a320-pedestal-shop "
        f".venv/bin/python {REMOTE}; "
        f"rm -f {REMOTE}"
    )
    _, stdout, stderr = client.exec_command(cmd, timeout=90)
    code = stdout.channel.recv_exit_status()
    print(stdout.read().decode("utf-8", "replace"))
    err = stderr.read().decode("utf-8", "replace")
    if err:
        print(err)
    client.close()
    return code


if __name__ == "__main__":
    raise SystemExit(main())
