"""Delete all test shop orders for Patrick Gmail accounts and restock."""
from __future__ import annotations

import sys

import paramiko

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

REMOTE = r"""
cd /var/www/a320-pedestal-shop
.venv/bin/python - <<'PY'
from app import get_db, restock_order

emails = (
    "schmid.patrick1993@gmail.com",
    "schmid.patrick199@gmail.com",
)
with get_db() as conn:
    ids = []
    for em in emails:
        rows = conn.execute(
            "SELECT id, email FROM customers WHERE lower(email) = ?",
            (em.lower(),),
        ).fetchall()
        cids = [r["id"] for r in rows]
        print("customers", em, cids)
        if not cids:
            extra = conn.execute(
                "SELECT id, status FROM orders WHERE lower(guest_email) = ?",
                (em.lower(),),
            ).fetchall()
            ids.extend([(r["id"], r["status"]) for r in extra])
            continue
        q = ",".join("?" * len(cids))
        orows = conn.execute(
            f"SELECT id, status FROM orders WHERE customer_id IN ({q}) OR lower(guest_email) = ?",
            (*cids, em.lower()),
        ).fetchall()
        ids.extend([(r["id"], r["status"]) for r in orows])
    seen = set()
    unique = []
    for oid, st in ids:
        if oid not in seen:
            seen.add(oid)
            unique.append((oid, st))
    print("orders", unique)
    for oid, st in unique:
        if st != "Storniert":
            restock_order(conn, oid)
        for table in ("order_items", "customs_documents", "shipping_labels"):
            conn.execute(f"DELETE FROM {table} WHERE order_id = ?", (oid,))
        conn.execute("DELETE FROM orders WHERE id = ?", (oid,))
        print("deleted", oid, st)
    conn.commit()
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
    _, stdout, stderr = client.exec_command(REMOTE, timeout=60)
    stdout.channel.recv_exit_status()
    print(stdout.read().decode("utf-8", "replace"))
    err = stderr.read().decode("utf-8", "replace")
    if err.strip():
        print("ERR", err[-2000:])
    client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
