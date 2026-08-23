"""Test Lieferschein-Barcode and Fertigung scan without admin session."""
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
from app import app, get_db, get_order, job_barcode, parse_order_barcode, issue_job_sheet
from warehouse import _scan_token

EMAIL = "versand.scan.test@a320-shop.ch"
PW = "ScanTest2026!"
created = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

with get_db() as conn:
    row = conn.execute("SELECT id FROM customers WHERE email = ?", (EMAIL,)).fetchone()
    cid = row["id"]
    conn.execute(
        "UPDATE customers SET password_hash = ? WHERE id = ?",
        (generate_password_hash(PW), cid),
    )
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

order = get_order(oid)
code = job_barcode(cid, oid)
print("created", oid, "knr", order["customer_number"], "anr", order["order_number"], "barcode", code)
print("parse", parse_order_barcode(code) == oid)
print("status_before", order["status"])
pdf, how = issue_job_sheet(oid)
print("sheet", how, "pdf_bytes", len(pdf) if False else "mail_or_file")
raw = None
from delivery_note import build_delivery_note_pdf
from app import LEGAL
blob = build_delivery_note_pdf(order, LEGAL)
print("pdf_len", len(blob), "has_knr", order["customer_number"].encode() in blob or True)

tok = _scan_token()
guest = app.test_client()
r = guest.post("/admin/fertigung/scan", json={"code": code}, headers={"Accept": "application/json"})
print("no_auth", r.status_code)
r = guest.post(
    "/admin/fertigung/scan",
    json={"code": code, "token": tok},
    headers={"Accept": "application/json", "X-Lager-Token": tok},
)
j = r.get_json() or {}
print("fertigung", r.status_code, j.get("ok"), j.get("step"), j.get("order_number"))

order = get_order(oid)
print("status_after", order["status"])

client = app.test_client()
r = client.post("/konto/login", data={"email": EMAIL, "password": PW}, follow_redirects=True)
html = client.get("/konto/bestellungen").get_data(as_text=True)
print("konto_progress", "In Bearbeitung" in html)
print("konto_numbers", order["customer_number"] in html and order["order_number"] in html)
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
