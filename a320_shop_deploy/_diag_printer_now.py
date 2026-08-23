"""Welche Datei liegt am Drucker? Letzte Jobs + erzwungen nachbuchen wenn noetig."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import paramiko

HOST = "217.160.54.240"
USER = "root"
PASSWORD = "0tVBsArHqgvvafn"
REMOTE = "/var/www/a320-pedestal-shop"
KEY = Path.home() / ".ssh" / "id_ed25519"
PI_HOSTS = ["192.168.1.116", "192.168.1.119"]


def run(c, cmd, t=60):
    _, o, e = c.exec_command(cmd, timeout=t)
    o.channel.recv_exit_status()
    return o.read().decode("utf-8", "replace"), e.read().decode("utf-8", "replace")


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(HOST, 22, USER, PASSWORD, timeout=40, allow_agent=False, look_for_keys=False)
    out, _ = run(
        c,
        f"""cd {REMOTE} && .venv/bin/python3 - <<'PY'
import sqlite3
conn = sqlite3.connect("shop.db")
conn.row_factory = sqlite3.Row
print("=== printer_state cols ===")
cols = [r[1] for r in conn.execute("PRAGMA table_info(printer_state)").fetchall()]
print(cols)
print("=== rows ===")
for r in conn.execute("SELECT * FROM printer_state").fetchall():
    print(dict(r))
print("=== last job ===")
r = conn.execute("SELECT * FROM printer_jobs ORDER BY id DESC LIMIT 1").fetchone()
print(dict(r) if r else None)
conn.close()
PY""",
    )
    print(out)

    key = paramiko.Ed25519Key.from_private_key_file(str(KEY))
    for host in PI_HOSTS:
        try:
            p = paramiko.SSHClient()
            p.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            p.connect(host, username="feltypaede", pkey=key, timeout=12, allow_agent=False, look_for_keys=False)
            o, _ = run(
                p,
                "journalctl -u skypanel-bridge --since '2 hours ago' --no-pager 2>/dev/null | "
                "grep -iE 'P1S:|Buchung|Fertig|RUNNING|FINISH' | tail -60",
            )
            print(f"=== Pi {host} last 2h ===")
            print(o)
            p.close()
            break
        except Exception as exc:
            print("pi", host, exc)
    c.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
