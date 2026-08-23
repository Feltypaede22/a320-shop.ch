"""Test: Packzettel-Scan + Post-Tracking -> Versendet, dann Cleanup."""
from __future__ import annotations

import re
import time

import paramiko
import requests

SHOP = "https://a320-shop.ch"
ADMIN_PW = "skypanel"
HOST = "217.160.54.240"
ROOT_PW = "0tVBsArHqgvvafn"
REMOTE = "/var/www/a320-pedestal-shop"
NOTE = "VERSAND-SCAN-TEST loeschen"
TRACKING = "99.00.123456.12345678"  # Fake Post-CH-aehnlich


def ssh_py(script: str) -> str:
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(HOST, 22, "root", ROOT_PW, timeout=40, allow_agent=False, look_for_keys=False)
    path = "/tmp/versand_scan_test.py"
    sftp = c.open_sftp()
    with sftp.file(path, "w") as f:
        f.write(script)
    sftp.close()
    _, o, e = c.exec_command(
        f"cd {REMOTE} && PYTHONPATH={REMOTE} .venv/bin/python {path}", timeout=120
    )
    out = o.read().decode("utf-8", "replace")
    err = e.read().decode("utf-8", "replace")
    c.close()
    if err.strip() and "Warning" not in err:
        out += "\nSTDERR:\n" + err[:800]
    return out


def main() -> None:
    s = requests.Session()
    r = s.post(f"{SHOP}/admin/login", data={"password": ADMIN_PW}, timeout=30, allow_redirects=True)
    assert r.status_code == 200, r.status_code
    print("[OK] Admin Login")

    create = f'''
from datetime import datetime, timezone
from app import get_db, mark_order_paid, get_order, mark_order_started, mark_order_packed

PRODUCT_ID = 26
created = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
email = "versand-scan-test@a320-shop.ch"
NOTE = {NOTE!r}

with get_db() as conn:
    p = conn.execute("SELECT id, name, stock, price_eur, customs_weight_kg FROM products WHERE id=?", (PRODUCT_ID,)).fetchone()
    if int(p["stock"] or 0) < 1:
        conn.execute("UPDATE products SET stock = 5 WHERE id=?", (PRODUCT_ID,))
    row = conn.execute("SELECT id FROM customers WHERE email=?", (email,)).fetchone()
    if row:
        cid = int(row["id"])
    else:
        cur = conn.execute(
            "INSERT INTO customers (email, name, phone, street, city, country, created_at) VALUES (?,?,?,?,?,?,?)",
            (email, "Versand Scan Test", "", "Test 1", "8000 Zürich", "Schweiz", created),
        )
        cid = int(cur.lastrowid)
    cur = conn.execute(
        "INSERT INTO orders (product_id, customer_id, status, created_at, payment_method, guest_email, payment_status, ship_name, ship_street, ship_city, ship_country, shipping_chf, notes) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (PRODUCT_ID, cid, "Zahlung ausstehend", created, "Gratis / Test", email, "pending",
         "Versand Scan Test", "Test 1", "8000 Zürich", "Schweiz", 7.5, NOTE),
    )
    oid = int(cur.lastrowid)
    conn.execute(
        "INSERT INTO order_items (order_id, product_id, quantity, unit_price_chf, weight_kg, name) VALUES (?,?,1,?,?,?)",
        (oid, PRODUCT_ID, float(p["price_eur"] or 0), float(p["customs_weight_kg"] or 0.05), p["name"]),
    )
    conn.execute("UPDATE products SET stock = stock - 1 WHERE id=? AND stock >= 1", (PRODUCT_ID,))
    conn.commit()

print("ORDER", oid)
print("PAID", mark_order_paid(oid, "test", "versand-scan", "x"))
print("START", mark_order_started(oid))
print("PACK", mark_order_packed(oid))
o = get_order(oid)
print("BARCODE", o.get("job_barcode"))
print("STATUS", o.get("status"))
'''
    out = ssh_py(create)
    print(out)
    oid = int(re.search(r"ORDER (\d+)", out).group(1))
    barcode = re.search(r"BARCODE (\S+)", out).group(1)
    status = re.search(r"STATUS (.+)", out).group(1).strip()
    print(f"[OK] Auftrag #{oid} Status={status} Barcode={barcode}")

    # 1) Packzettel scannen
    r1 = s.post(
        f"{SHOP}/admin/versand/scan",
        json={"code": barcode},
        headers={"Accept": "application/json"},
        timeout=30,
    )
    d1 = r1.json()
    print("SCAN1", d1)
    if not (d1.get("ok") and d1.get("step") == "need_tracking"):
        raise SystemExit(f"[FAIL] Packzettel-Scan: {d1}")
    print("[OK] Packzettel-Scan -> need_tracking")

    # 2) Post-Tracking scannen
    r2 = s.post(
        f"{SHOP}/admin/versand/scan",
        json={"code": TRACKING, "pending_id": oid},
        headers={"Accept": "application/json"},
        timeout=30,
    )
    d2 = r2.json()
    print("SCAN2", d2)
    if not d2.get("ok"):
        # retry without pending_id (session)
        r2b = s.post(
            f"{SHOP}/admin/versand/scan",
            json={"code": TRACKING},
            headers={"Accept": "application/json"},
            timeout=30,
        )
        d2 = r2b.json()
        print("SCAN2b", d2)
    if not d2.get("ok"):
        raise SystemExit(f"[FAIL] Tracking-Scan: {d2}")
    print("[OK] Tracking-Scan")

    # 3) Verify DB
    verify = ssh_py(
        f"from app import get_order\n"
        f"o=get_order({oid})\n"
        f"print(o['status'])\n"
        f"print(o.get('tracking_number') or '')\n"
    )
    lines = [ln.strip() for ln in verify.strip().splitlines() if ln.strip()]
    final_status = lines[-2] if len(lines) >= 2 else lines[-1]
    tracking = lines[-1] if len(lines) >= 2 else ""
    print("VERIFY", final_status, tracking)
    if final_status != "Versendet":
        raise SystemExit(f"[FAIL] Status ist {final_status!r}, erwartet Versendet")
    if TRACKING not in tracking and tracking.replace(" ", "") == "":
        raise SystemExit(f"[FAIL] Tracking fehlt: {tracking!r}")
    print(f"[OK] Status Versendet · Tracking {tracking}")

    # Cleanup
    cleanup = f'''
from app import get_db
NOTE = {NOTE!r}
with get_db() as c:
    rows = c.execute("SELECT id FROM orders WHERE notes LIKE ?", (NOTE + "%",)).fetchall()
    ids = [int(r["id"]) for r in rows]
    for oid in ids:
        c.execute("DELETE FROM doc_print_jobs WHERE order_id=?", (oid,))
        c.execute("DELETE FROM order_items WHERE order_id=?", (oid,))
        c.execute("DELETE FROM shipping_labels WHERE order_id=?", (oid,))
        c.execute("DELETE FROM customs_documents WHERE order_id=?", (oid,))
        c.execute("DELETE FROM orders WHERE id=?", (oid,))
        print("del", oid)
    c.execute("DELETE FROM customers WHERE email=?", ("versand-scan-test@a320-shop.ch",))
    if ids:
        c.execute("UPDATE products SET stock = stock + ? WHERE id=26", (len(ids),))
    c.commit()
    print("cleaned", len(ids))
'''
    print(ssh_py(cleanup))
    print("[OK] Testdaten geloescht")
    print("\n======== VERSAND-SCAN: ALLES OK ========")


if __name__ == "__main__":
    main()
