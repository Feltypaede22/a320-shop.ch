"""Set Laser-RMP (id 1) to 0 CHF for the live checkout test. Does not touch other products."""
from __future__ import annotations

import sys

import paramiko

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

REMOTE = r"""
cd /var/www/a320-pedestal-shop
.venv/bin/python - <<'PY'
from app import get_db
with get_db() as conn:
    row = conn.execute("SELECT id, name, price_eur, stock, visible, customs_value_chf FROM products WHERE id=1").fetchone()
    print("before", dict(row) if row else None)
    conn.execute(
        "UPDATE products SET price_eur = 0, visible = 1, stock = CASE WHEN stock < 1 THEN 5 ELSE stock END WHERE id = 1"
    )
    conn.commit()
    row = conn.execute("SELECT id, name, price_eur, stock, visible, customs_value_chf FROM products WHERE id=1").fetchone()
    print("after", dict(row))
PY
"""


def main() -> int:
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(
        "217.160.54.240",
        22,
        "root",
        "0tVBsArHqgvvafn",
        timeout=40,
        allow_agent=False,
        look_for_keys=False,
    )
    _, stdout, stderr = client.exec_command(REMOTE, timeout=40)
    stdout.channel.recv_exit_status()
    print(stdout.read().decode("utf-8", "replace"))
    err = stderr.read().decode("utf-8", "replace")
    if err.strip():
        print("ERR", err[-1500:])
    client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
