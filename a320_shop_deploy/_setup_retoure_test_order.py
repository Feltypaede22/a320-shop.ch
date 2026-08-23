"""Testbestellung fuer Retouren-Test im Kundenkonto."""
from __future__ import annotations

import json
import sys

import paramiko

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

VPS = "217.160.54.240"
VPS_USER = "root"
VPS_PW = "0tVBsArHqgvvafn"
REMOTE = "/var/www/a320-pedestal-shop"
EMAIL = "schmid.patrick1993@gmail.com"

SETUP = f'''
import json
from datetime import datetime, timezone
from app import get_db
from delivery_note import job_barcode, order_number
from shipping import get_order_line_items

EMAIL = "{EMAIL}"
PRODUCT_ID = 26

with get_db() as conn:
    # Alte Test-Retouren fuer frische Bestellung entfernen (optional offene behalten)
    cust = conn.execute(
        "SELECT id, name FROM customers WHERE lower(email)=?", (EMAIL.lower(),)
    ).fetchone()
    if not cust:
        cid = int(conn.execute(
            "INSERT INTO customers (email,name,phone,street,city,country,password_hash,created_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (EMAIL, "Patrick Schmid", "", "Fuhrstrasse 5", "8181 Höri", "Schweiz", "", datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")),
        ).lastrowid)
    else:
        cid = int(cust["id"])

    p = conn.execute("SELECT * FROM products WHERE id=?", (PRODUCT_ID,)).fetchone()
    if not p:
        raise SystemExit("product 26 missing")
    if int(p["stock"] or 0) < 1:
        conn.execute("UPDATE products SET stock=5 WHERE id=?", (PRODUCT_ID,))

    created = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    oid = int(conn.execute(
        "INSERT INTO orders (product_id,customer_id,status,created_at,payment_method,"
        "guest_email,payment_status,ship_name,ship_street,ship_city,ship_country,"
        "shipping_chf,notes,tracking_number) "
        "VALUES (?,?,'Versendet',?,?,'stripe','paid',?,?,?,?,0,?,?)",
        (PRODUCT_ID, cid, created, EMAIL, "Patrick Schmid", "Fuhrstrasse 5", "8181 Höri",
         "Schweiz", "Retouren-Test Kundenkonto", "99.00.123456.78901234"),
    ).lastrowid)
    conn.execute(
        "INSERT INTO order_items (order_id,product_id,quantity,unit_price_chf,weight_kg,name) "
        "VALUES (?,?,1,?,?,?)",
        (oid, PRODUCT_ID, float(p["price_eur"] or 0), float(p["customs_weight_kg"] or 0.05), p["name"]),
    )
    conn.execute("UPDATE products SET stock = stock - 1 WHERE id=? AND stock >= 1", (PRODUCT_ID,))
    conn.commit()

    items = get_order_line_items(conn, oid)
    code = job_barcode(cid, oid)
    anr = order_number(oid)
    print(json.dumps({{
        "order_id": oid,
        "order_number": anr,
        "job_barcode": code,
        "customer_id": cid,
        "email": EMAIL,
        "items": [{{"name": i["name"], "qty": i["quantity"]}} for i in items],
        "shop_returns": f"https://a320-shop.ch/konto/retouren",
        "scan_hint": code,
    }}, ensure_ascii=False))
'''


def main() -> int:
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(VPS, 22, VPS_USER, VPS_PW, timeout=40, allow_agent=False, look_for_keys=False)
    path = "/tmp/retoure_test_order.py"
    sftp = c.open_sftp()
    with sftp.file(path, "w") as f:
        f.write(SETUP)
    sftp.close()
    _, o, e = c.exec_command(
        f"cd {REMOTE} && PYTHONPATH={REMOTE} .venv/bin/python {path}", timeout=90
    )
    out = o.read().decode("utf-8", "replace")
    err = e.read().decode("utf-8", "replace")
    print(out)
    if err.strip():
        print("ERR:", err[:800])
    c.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
