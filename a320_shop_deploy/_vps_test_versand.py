"""Create a test order on the VPS and simulate ORD + Post barcode scans."""
from __future__ import annotations

import sys

import paramiko

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

REMOTE = r"""
cd /var/www/a320-pedestal-shop
.venv/bin/python - <<'PY'
from datetime import datetime, timezone
from werkzeug.security import generate_password_hash
from app import app, get_db, order_barcode

EMAIL = "versand.scan.test@a320-shop.ch"
PW = "ScanTest2026!"
TRACK = "990012345654321234"
created = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

with get_db() as conn:
    row = conn.execute("SELECT id FROM customers WHERE email = ?", (EMAIL,)).fetchone()
    if row:
        cid = row["id"]
        conn.execute(
            "UPDATE customers SET password_hash = ?, name = ?, street = ?, city = ?, country = ? WHERE id = ?",
            (generate_password_hash(PW), "Scan Test", "Werkstrasse 12", "8005 Zürich", "Schweiz", cid),
        )
    else:
        cur = conn.execute(
            "INSERT INTO customers (email, name, password_hash, street, city, country, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (EMAIL, "Scan Test", generate_password_hash(PW), "Werkstrasse 12", "8005 Zürich", "Schweiz", created),
        )
        cid = cur.lastrowid
    prod = conn.execute("SELECT id, name, price_eur, customs_weight_kg FROM products WHERE id = 1").fetchone()
    cur = conn.execute(
        "INSERT INTO orders (product_id, customer_id, status, created_at, payment_method, guest_email, payment_status, "
        "ship_name, ship_street, ship_city, ship_country, shipping_chf) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (1, cid, "Bestätigt", created, "Test", EMAIL, "paid", "Scan Test", "Werkstrasse 12", "8005 Zürich", "Schweiz", 7.0),
    )
    oid = cur.lastrowid
    conn.execute(
        "INSERT INTO order_items (order_id, product_id, quantity, unit_price_chf, weight_kg, name) "
        "VALUES (?, ?, 1, ?, ?, ?)",
        (oid, 1, float(prod["price_eur"] or 30), float(prod["customs_weight_kg"] or 0.9), prod["name"]),
    )
    conn.commit()

code = order_barcode(oid)
print("created", oid, code, "customer", cid)

from warehouse import _scan_token
tok = _scan_token()
print("token_ready", bool(tok))

guest = app.test_client()
r = guest.post("/admin/versand/scan", json={"code": code}, headers={"Accept": "application/json"})
print("no_auth", r.status_code)

r = guest.post(
    "/admin/versand/scan",
    json={"code": code, "token": tok},
    headers={"Accept": "application/json", "X-Lager-Token": tok},
)
j = r.get_json() or {}
print("token_ord", r.status_code, j.get("ok"), j.get("step"), j.get("order_id"))
pid = j.get("order_id")
r = guest.post(
    "/admin/versand/scan",
    json={"code": TRACK, "token": tok, "pending_id": pid},
    headers={"Accept": "application/json", "X-Lager-Token": tok},
)
j = r.get_json() or {}
print("token_track", r.status_code, j.get("ok"), j.get("step"), j.get("tracking") == TRACK)

client = app.test_client()
r = client.post("/konto/login", data={"email": EMAIL, "password": PW}, follow_redirects=True)
print("kunde_login", r.status_code)
r = client.get("/konto/bestellungen")
html = r.get_data(as_text=True)
print("konto_status", r.status_code)
print("has_versendet", "Versendet" in html)
print("has_tracking", TRACK in html)
r = client.get(f"/bestellung/{oid}")
html = r.get_data(as_text=True)
print("tracking_page", TRACK in html and "Versendet" in html)

with get_db() as conn:
    row = conn.execute("SELECT status, tracking_number, customer_id FROM orders WHERE id = ?", (oid,)).fetchone()
    print("db", dict(row))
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
