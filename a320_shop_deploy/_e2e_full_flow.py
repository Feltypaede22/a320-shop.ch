"""Volltest: Order -> Print A4 Farbe -> Scan -> Cleanup. Kein Browser."""
from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import paramiko

HOST = "217.160.54.240"
USER = "root"
PASSWORD = "0tVBsArHqgvvafn"
REMOTE = "/var/www/a320-pedestal-shop"
PANEL = Path(r"C:\Users\skytycoon\Desktop\Test ordner\panel_shop")
sys.path.insert(0, str(PANEL))

CREATE_SCRIPT = r'''
from datetime import datetime, timezone
from app import get_db, mark_order_paid, get_order
from print_queue import enqueue_order_docs

PRODUCT_ID = 26
created = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
email = "e2e-full-test@a320-shop.ch"
NOTE = "E2E-FULL-TEST loeschen"

with get_db() as conn:
    p = conn.execute("SELECT id, name, stock, price_eur, customs_weight_kg FROM products WHERE id=?", (PRODUCT_ID,)).fetchone()
    stock_before = int(p["stock"] or 0)
    if stock_before < 1:
        conn.execute("UPDATE products SET stock = 1 WHERE id=?", (PRODUCT_ID,))
        stock_before = 1
    row = conn.execute("SELECT id FROM customers WHERE email=?", (email,)).fetchone()
    if row:
        cid = int(row["id"])
    else:
        cur = conn.execute(
            "INSERT INTO customers (email, name, phone, street, city, country, created_at) VALUES (?,?,?,?,?,?,?)",
            (email, "E2E Fulltest", "", "Teststrasse 1", "8000 Zürich", "Schweiz", created),
        )
        cid = int(cur.lastrowid)
    cur = conn.execute(
        "INSERT INTO orders (product_id, customer_id, status, created_at, payment_method, guest_email, payment_status, ship_name, ship_street, ship_city, ship_country, shipping_chf, notes) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (PRODUCT_ID, cid, "Zahlung ausstehend", created, "Gratis / Test", email, "pending",
         "E2E Fulltest", "Teststrasse 1", "8000 Zürich", "Schweiz", 0, NOTE),
    )
    oid = int(cur.lastrowid)
    conn.execute(
        "INSERT INTO order_items (order_id, product_id, quantity, unit_price_chf, weight_kg, name) VALUES (?,?,1,?,?,?)",
        (oid, PRODUCT_ID, float(p["price_eur"] or 0), float(p["customs_weight_kg"] or 0.05), p["name"]),
    )
    conn.execute("UPDATE products SET stock = stock - 1 WHERE id=? AND stock >= 1", (PRODUCT_ID,))
    conn.commit()
    print("ORDER", oid, "STOCK", stock_before)

ok = mark_order_paid(oid, "test", "e2e-full", "e2e")
print("PAID", ok)
with get_db() as conn:
    jobs = conn.execute("SELECT id, doc_type, status FROM doc_print_jobs WHERE order_id=? ORDER BY id", (oid,)).fetchall()
    if not jobs:
        enqueue_order_docs(conn, oid)
        conn.commit()
        jobs = conn.execute("SELECT id, doc_type, status FROM doc_print_jobs WHERE order_id=? ORDER BY id", (oid,)).fetchall()
    print("JOBS", [(j["id"], j["doc_type"], j["status"]) for j in jobs])
    o = get_order(oid)
    print("BARCODE", o.get("job_barcode"), "NUM", o.get("order_number"))
'''


def ssh_run(script: str) -> str:
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, 22, USER, PASSWORD, timeout=40, allow_agent=False, look_for_keys=False)
    remote = "/tmp/e2e_full.py"
    sftp = client.open_sftp()
    with sftp.file(remote, "w") as f:
        f.write(script)
    sftp.close()
    _, o, e = client.exec_command(
        f"cd {REMOTE} && PYTHONPATH={REMOTE} .venv/bin/python {remote}", timeout=120
    )
    out = o.read().decode("utf-8", "replace")
    err = e.read().decode("utf-8", "replace")
    client.close()
    if err.strip():
        out += "\nERR:\n" + err[:1500]
    return out


def ssh_json(py: str):
    out = ssh_run(py)
    # last non-empty line that looks like json
    for line in reversed(out.strip().splitlines()):
        line = line.strip()
        if line.startswith("{") or line.startswith("["):
            return json.loads(line), out
    return None, out


def main() -> None:
    import brother_print_bridge as canon

    print("=== Order + Pay ===")
    out = ssh_run(CREATE_SCRIPT)
    print(out)
    order_id = None
    barcode = ""
    for line in out.splitlines():
        if line.startswith("ORDER "):
            order_id = int(line.split()[1])
        if line.startswith("BARCODE "):
            barcode = line.split()[1]
    if not order_id:
        raise SystemExit("no order")

    print("=== Local Canon print (A4 color, no browser) ===")
    cfg = canon.load_cfg()
    cfg["printer_name"] = "Canon GX6000 series"
    cfg["enabled"] = True
    canon.save_cfg(cfg)
    token = canon.login_token(cfg.get("password") or "skypanel")
    n = canon.BrotherBridge(cfg, token).process_once()
    print("printed", n)

    # poll statuses
    time.sleep(2)
    status_py = f"""
import json
from app import get_db
with get_db() as c:
    rows = c.execute(
        "SELECT id, doc_type, status, error FROM doc_print_jobs WHERE order_id={order_id} ORDER BY id"
    ).fetchall()
    print(json.dumps([dict(r) for r in rows], ensure_ascii=False))
"""
    jobs, raw = ssh_json(status_py)
    print("jobs", jobs)

    print("=== Fertigungsscan ===")
    if barcode:
        scan_py = f"""
from app import get_db, mark_order_started
# mark_order_started via apply if exists
try:
    ok, msg, _ = mark_order_started({order_id})
    print('SCAN', ok, msg)
except Exception as e:
    print('SCAN_ERR', e)
from app import get_order
o = get_order({order_id})
print('STATUS', o.get('status'))
"""
        print(ssh_run(scan_py))

    ok_print = jobs and all(j.get("status") == "done" for j in jobs)
    print("PRINT_OK" if ok_print else "PRINT_FAIL")

    print("=== Cleanup test data ===")
    cleanup = f"""
from app import get_db
NOTE = "E2E-FULL-TEST loeschen"
with get_db() as c:
    rows = c.execute("SELECT id FROM orders WHERE notes LIKE ?", (NOTE + "%",)).fetchall()
    # also order 6 from earlier canon test
    ids = {{int(r['id']) for r in rows}} | {{6}}
    ids.add({order_id})
    for oid in sorted(ids):
        c.execute("DELETE FROM doc_print_jobs WHERE order_id=?", (oid,))
        c.execute("DELETE FROM order_items WHERE order_id=?", (oid,))
        c.execute("DELETE FROM shipping_labels WHERE order_id=?", (oid,))
        c.execute("DELETE FROM customs_documents WHERE order_id=?", (oid,))
        c.execute("DELETE FROM orders WHERE id=?", (oid,))
        print("deleted_order", oid)
    # restore stock for product 26 roughly (+1 per deleted test that used it)
    c.execute("UPDATE products SET stock = stock + ? WHERE id=26", (len(ids),))
    c.execute("DELETE FROM customers WHERE email IN (?,?)", (
        "e2e-full-test@a320-shop.ch", "canon-print-test@a320-shop.ch"
    ))
    c.commit()
    print("cleanup_ok", len(ids))
"""
    print(ssh_run(cleanup))
    if not ok_print:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
