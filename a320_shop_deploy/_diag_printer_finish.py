"""Diagnose: letzte Drucker-Jobs + Bridge-Status auf VPS und Pi."""
from __future__ import annotations

import sys
from pathlib import Path

import paramiko

ROOT = Path(__file__).resolve().parents[1]
HOST = "217.160.54.240"
USER = "root"
PASSWORD = "0tVBsArHqgvvafn"
REMOTE = "/var/www/a320-pedestal-shop"
PI_HOSTS = ["192.168.1.116", "192.168.1.119", "192.168.1.118"]
PI_USER = "feltypaede"
KEY = Path.home() / ".ssh" / "id_ed25519"


def run(client, cmd, timeout=60):
    _, out, err = client.exec_command(cmd, timeout=timeout)
    out.channel.recv_exit_status()
    return out.read().decode("utf-8", "replace"), err.read().decode("utf-8", "replace")


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(HOST, 22, USER, PASSWORD, timeout=40, allow_agent=False, look_for_keys=False)
    out, err = run(
        c,
        f"""cd {REMOTE} && .venv/bin/python3 - <<'PY'
import sqlite3
from pathlib import Path
conn = sqlite3.connect("shop.db")
conn.row_factory = sqlite3.Row
print("=== printer_state ===")
try:
    for r in conn.execute("SELECT * FROM printer_state ORDER BY printer_key").fetchall():
        print(dict(r))
except Exception as e:
    print("printer_state err", e)
print("=== last printer_jobs ===")
try:
    for r in conn.execute(
        "SELECT id, printer_key, filename, qty, status, detail, created_at, job_id "
        "FROM printer_jobs ORDER BY id DESC LIMIT 12"
    ).fetchall():
        print(dict(r))
except Exception as e:
    print("jobs err", e)
print("=== recent warehouse_moves print ===")
try:
    for r in conn.execute(
        "SELECT id, barcode, delta, qty_after, kind, note, created_at "
        "FROM warehouse_moves WHERE note LIKE '%fertig%' OR note LIKE '%P1%' "
        "ORDER BY id DESC LIMIT 10"
    ).fetchall():
        print(dict(r))
except Exception as e:
    print("moves err", e)
conn.close()
PY""",
        timeout=90,
    )
    print(out)
    if err.strip():
        print("stderr", err[:500])
    c.close()

    key = paramiko.Ed25519Key.from_private_key_file(str(KEY))
    for host in PI_HOSTS:
        try:
            p = paramiko.SSHClient()
            p.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            p.connect(host, username=PI_USER, pkey=key, timeout=12, allow_agent=False, look_for_keys=False)
            print(f"=== Pi {host} hub log ===")
            o, e = run(
                p,
                "journalctl -u skypanel-bridge -n 80 --no-pager 2>/dev/null | "
                "grep -iE 'fertig|buchung|finish|p1s|fehler|error|shop offline' || true; "
                "pgrep -af skypanel_hub || true",
                timeout=40,
            )
            print(o)
            p.close()
            break
        except Exception as exc:
            print(f"skip {host}: {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
