"""Create a DE customs test order for Patrick Gmail and email the CN PDF."""
from __future__ import annotations

import sys

import paramiko

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

REMOTE = r"""
cd /var/www/a320-pedestal-shop
.venv/bin/python - <<'PY'
from datetime import datetime, timezone
from app import (
    LEGAL,
    get_customs_document,
    get_db,
    get_order,
    mark_order_paid,
)
from customs_pdf import build_customs_pdf
from delivery_note import build_delivery_note_pdf
from mailer import send_shop_delivery_note
from shipping import apply_ship_address

EMAIL = "schmid.patrick1993@gmail.com"
created = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

with get_db() as conn:
    row = conn.execute("SELECT id FROM customers WHERE lower(email) = ?", (EMAIL,)).fetchone()
    if row:
        cid = row["id"]
        conn.execute(
            "UPDATE customers SET name = ?, street = ?, city = ?, country = ? WHERE id = ?",
            ("Patrick Schmid", "Musterstrasse 1", "80331 München", "Deutschland", cid),
        )
    else:
        cur = conn.execute(
            "INSERT INTO customers (email, name, password_hash, street, city, country, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (EMAIL, "Patrick Schmid", None, "Musterstrasse 1", "80331 München", "Deutschland", created),
        )
        cid = cur.lastrowid
    prod = conn.execute(
        "SELECT id, name, price_eur, customs_weight_kg FROM products WHERE id = 1"
    ).fetchone()
    cur = conn.execute(
        "INSERT INTO orders (product_id, customer_id, status, created_at, payment_method, guest_email, payment_status, "
        "ship_name, ship_street, ship_city, ship_country, shipping_chf) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            1, cid, "Zahlung ausstehend", created, "Test", EMAIL, "pending",
            "Patrick Schmid", "Musterstrasse 1", "80331 München", "Deutschland", 0,
        ),
    )
    oid = cur.lastrowid
    conn.execute(
        "INSERT INTO order_items (order_id, product_id, quantity, unit_price_chf, weight_kg, name) "
        "VALUES (?, ?, 1, ?, ?, ?)",
        (oid, 1, float(prod["price_eur"] or 0), float(prod["customs_weight_kg"] or 0.9), prod["name"]),
    )
    apply_ship_address(conn, oid, "Patrick Schmid", "Musterstrasse 1", "80331 München", "Deutschland")
    conn.commit()

mark_order_paid(oid, "test", "zoll-demo", "")
order = get_order(oid)
print("order", oid, order["order_number"], order["status"], order["ship_country"])
customs = get_customs_document(oid)
print("customs", None if customs is None else dict(form=customs["form_type"], value=customs["item_value_eur"], hs=customs["hs_code"]))
ls = build_delivery_note_pdf(order, LEGAL)
cn = build_customs_pdf(order, customs, LEGAL)
print("cn_pdf", 0 if cn is None else len(cn))
how = send_shop_delivery_note(EMAIL, order, ls, cn)
print("mail_to_gmail", how)
print("track", f"https://a320-shop.ch/bestellung/{oid}")
print("zoll_pdf", f"https://a320-shop.ch/bestellung/{oid}/zoll.pdf")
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
    _, stdout, stderr = client.exec_command(REMOTE, timeout=90)
    stdout.channel.recv_exit_status()
    print(stdout.read().decode("utf-8", "replace"))
    err = stderr.read().decode("utf-8", "replace")
    if err.strip():
        print("ERR", err[-2500:])
    client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
