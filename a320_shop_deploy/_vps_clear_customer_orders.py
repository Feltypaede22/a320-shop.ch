"""Clear all orders + returns for a customer email on VPS."""
from __future__ import annotations

import sys

import paramiko

HOST = "217.160.54.240"
USER = "root"
PASSWORD = "0tVBsArHqgvvafn"
EMAIL = "schmid.patrick1993@gmail.com"


def run(client, cmd, timeout=90):
    _, stdout, stderr = client.exec_command(cmd, timeout=timeout)
    code = stdout.channel.recv_exit_status()
    return code, stdout.read().decode("utf-8", "replace"), stderr.read().decode("utf-8", "replace")


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, 22, USER, PASSWORD, timeout=40, allow_agent=False, look_for_keys=False)

    py = f"""
import sqlite3
from pathlib import Path

db = Path('/var/www/a320-pedestal-shop/shop.db')
email = {EMAIL!r}.strip().lower()
conn = sqlite3.connect(str(db))
conn.row_factory = sqlite3.Row

cust = conn.execute(
    "SELECT id, email, name FROM customers WHERE lower(email) = ?",
    (email,),
).fetchone()
print('customer', dict(cust) if cust else None)
cid = int(cust['id']) if cust else None

# Orders: by customer_id OR guest_email
if cid is not None:
    orders = conn.execute(
        \"\"\"
        SELECT id FROM orders
        WHERE customer_id = ?
           OR lower(COALESCE(guest_email,'')) = ?
        \"\"\",
        (cid, email),
    ).fetchall()
else:
    orders = conn.execute(
        \"\"\"
        SELECT id FROM orders
        WHERE lower(COALESCE(guest_email,'')) = ?
        \"\"\",
        (email,),
    ).fetchall()

oids = [int(r['id']) for r in orders]
print('order_ids', oids)

# Return requests: by customer_id, guest_email, or order_id
if cid is not None:
    rets = conn.execute(
        \"\"\"
        SELECT id, order_id FROM return_requests
        WHERE customer_id = ?
           OR lower(COALESCE(guest_email,'')) = ?
           OR order_id IN (SELECT id FROM orders WHERE customer_id = ? OR lower(COALESCE(guest_email,'')) = ?)
        \"\"\",
        (cid, email, cid, email),
    ).fetchall()
else:
    rets = conn.execute(
        \"\"\"
        SELECT id, order_id FROM return_requests
        WHERE lower(COALESCE(guest_email,'')) = ?
           OR order_id IN (SELECT id FROM orders WHERE lower(COALESCE(guest_email,'')) = ?)
        \"\"\",
        (email, email),
    ).fetchall()

rids = [int(r['id']) for r in rets]
print('return_ids', rids)

deleted = {{}}
for rid in rids:
    deleted['return_items'] = deleted.get('return_items', 0) + conn.execute(
        'DELETE FROM return_request_items WHERE request_id = ?', (rid,)
    ).rowcount
    deleted['returns'] = deleted.get('returns', 0) + conn.execute(
        'DELETE FROM return_requests WHERE id = ?', (rid,)
    ).rowcount

for oid in oids:
    for table, col in [
        ('order_items', 'order_id'),
        ('customs_documents', 'order_id'),
        ('shipping_labels', 'order_id'),
    ]:
        try:
            n = conn.execute(f'DELETE FROM {{table}} WHERE {{col}} = ?', (oid,)).rowcount
            deleted[table] = deleted.get(table, 0) + n
        except sqlite3.OperationalError as e:
            print('skip', table, e)
    # related queues / docs if present
    for table in ('label_print_jobs', 'doc_print_jobs', 'print_jobs'):
        try:
            n = conn.execute(f'DELETE FROM {{table}} WHERE order_id = ?', (oid,)).rowcount
            deleted[table] = deleted.get(table, 0) + n
        except sqlite3.OperationalError:
            pass
    deleted['orders'] = deleted.get('orders', 0) + conn.execute(
        'DELETE FROM orders WHERE id = ?', (oid,)
    ).rowcount

conn.commit()

# Verify
if cid is not None:
    left_o = conn.execute(
        'SELECT COUNT(*) AS n FROM orders WHERE customer_id = ? OR lower(COALESCE(guest_email,\"\")) = ?',
        (cid, email),
    ).fetchone()['n']
    left_r = conn.execute(
        'SELECT COUNT(*) AS n FROM return_requests WHERE customer_id = ? OR lower(COALESCE(guest_email,\"\")) = ?',
        (cid, email),
    ).fetchone()['n']
else:
    left_o = conn.execute(
        'SELECT COUNT(*) AS n FROM orders WHERE lower(COALESCE(guest_email,\"\")) = ?',
        (email,),
    ).fetchone()['n']
    left_r = conn.execute(
        'SELECT COUNT(*) AS n FROM return_requests WHERE lower(COALESCE(guest_email,\"\")) = ?',
        (email,),
    ).fetchone()['n']

print('deleted', deleted)
print('remaining_orders', left_o)
print('remaining_returns', left_r)
conn.close()
"""
    code, out, err = run(
        client,
        f"cd /var/www/a320-pedestal-shop && .venv/bin/python3 - <<'PY'\n{py}\nPY",
    )
    print(out)
    if err.strip():
        print("ERR", err[:800])
    client.close()
    return code


if __name__ == "__main__":
    raise SystemExit(main())
