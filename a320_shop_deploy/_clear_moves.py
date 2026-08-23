"""Clear warehouse_moves so Waren last-bookings list is empty."""
from __future__ import annotations

import paramiko

HOST = "217.160.54.240"
USER = "root"
PASSWORD = "0tVBsArHqgvvafn"
REMOTE = "/var/www/a320-pedestal-shop"


def main() -> None:
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, 22, USER, PASSWORD, timeout=40, allow_agent=False, look_for_keys=False)
    sftp = client.open_sftp()
    with sftp.file(f"{REMOTE}/_clear_moves_once.py", "w") as f:
        f.write(
            "import sqlite3\n"
            "conn = sqlite3.connect('shop.db')\n"
            "before = conn.execute('SELECT COUNT(*) FROM warehouse_moves').fetchone()[0]\n"
            "conn.execute('DELETE FROM warehouse_moves')\n"
            "conn.commit()\n"
            "after = conn.execute('SELECT COUNT(*) FROM warehouse_moves').fetchone()[0]\n"
            "print(f'before={before} after={after}')\n"
            "conn.close()\n"
        )
    sftp.close()
    _, stdout, stderr = client.exec_command(
        f"cd {REMOTE} && .venv/bin/python _clear_moves_once.py && rm -f _clear_moves_once.py",
        timeout=30,
    )
    print(stdout.read().decode("utf-8", "replace"))
    err = stderr.read().decode("utf-8", "replace")
    if err.strip():
        print("ERR", err)
    client.close()


if __name__ == "__main__":
    main()
