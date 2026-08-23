"""Aktuellen Drucker-Status vom Shop lesen."""
from __future__ import annotations

import sys

import paramiko

HOST = "217.160.54.240"
PASSWORD = "0tVBsArHqgvvafn"
REMOTE = "/var/www/a320-pedestal-shop"

SCRIPT = r"""
import sqlite3
conn = sqlite3.connect("shop.db")
conn.row_factory = sqlite3.Row
print("COLS", [r[1] for r in conn.execute("PRAGMA table_info(printer_state)")])
for r in conn.execute("SELECT * FROM printer_state"):
    print("STATE", dict(r))
r = conn.execute("SELECT * FROM printer_jobs ORDER BY id DESC LIMIT 3").fetchall()
for x in r:
    print("JOB", dict(x))
conn.close()
"""


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(HOST, 22, "root", PASSWORD, timeout=40, allow_agent=False, look_for_keys=False)
    sftp = c.open_sftp()
    with sftp.file("/tmp/printer_state.py", "w") as f:
        f.write(SCRIPT)
    sftp.close()
    _, out, err = c.exec_command(
        f"cd {REMOTE} && PYTHONPATH={REMOTE} .venv/bin/python3 /tmp/printer_state.py",
        timeout=60,
    )
    print(out.read().decode("utf-8", "replace"))
    e = err.read().decode("utf-8", "replace")
    if e.strip():
        print("ERR", e[:500])
    c.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
