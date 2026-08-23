"""E2E: Testbestellung erzeugen, bezahlen, Canon-Druckjobs prüfen."""
from __future__ import annotations

import json
import time
import urllib.request
from datetime import datetime, timezone

import paramiko

HOST = "217.160.54.240"
USER = "root"
PASSWORD = "0tVBsArHqgvvafn"
REMOTE = "/var/www/a320-pedestal-shop"
SHOP = "https://a320-shop.ch"
ADMIN_PW = "skypanel"
PRODUCT_ID = 26  # Beleuchtungsknopf — Set 2 Stk.


REMOTE_PY = r'''
from datetime import datetime, timezone
from app import get_db, mark_order_paid, get_order, LEGAL
from print_queue import list_recent_jobs, enqueue_order_docs

PRODUCT_ID = 26
created = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

with get_db() as conn:
    p = conn.execute(
        "SELECT id, name, stock, price_eur, customs_weight_kg, coming_soon FROM products WHERE id=?",
        (PRODUCT_ID,),
    ).fetchone()
    if p is None:
        raise SystemExit("product missing")
    stock_before = int(p["stock"] or 0)
    # Testkunde
    email = "canon-print-test@a320-shop.ch"
    row = conn.execute("SELECT id FROM customers WHERE email=?", (email,)).fetchone()
    if row:
        cid = int(row["id"])
    else:
        cur = conn.execute(
            """
            INSERT INTO customers (email, name, phone, street, city, country, created_at)
            VALUES (?, ?, '', ?, ?, 'Schweiz', ?)
            """,
            (email, "Canon Drucktest", "Teststrasse 1", "8000 Zürich", created),
        )
        cid = int(cur.lastrowid)

    # Lager kurz sicherstellen (Test)
    if stock_before < 1:
        conn.execute("UPDATE products SET stock = 1 WHERE id=?", (PRODUCT_ID,))
        stock_before = 1

    cur = conn.execute(
        """
        INSERT INTO orders (
            product_id, customer_id, status, created_at,
            payment_method, guest_email, payment_status,
            ship_name, ship_street, ship_city, ship_country, shipping_chf, notes
        ) VALUES (?, ?, 'Zahlung ausstehend', ?, 'Gratis / Test', ?, 'pending',
                  'Canon Drucktest', 'Teststrasse 1', '8000 Zürich', 'Schweiz', 0, ?)
        """,
        (
            PRODUCT_ID,
            cid,
            created,
            email,
            "E2E Canon-Drucktest — automatisch",
        ),
    )
    oid = int(cur.lastrowid)
    conn.execute(
        """
        INSERT INTO order_items (
            order_id, product_id, quantity, unit_price_chf, weight_kg, name
        ) VALUES (?, ?, 1, ?, ?, ?)
        """,
        (
            oid,
            PRODUCT_ID,
            float(p["price_eur"] or 0),
            float(p["customs_weight_kg"] or 0.05),
            p["name"],
        ),
    )
    conn.execute(
        "UPDATE products SET stock = stock - 1 WHERE id=? AND stock >= 1",
        (PRODUCT_ID,),
    )
    conn.commit()
    print("ORDER_CREATED", oid, "stock_before", stock_before)

# Zahlung = wie Checkout gratis/PayPal-Success
ok = mark_order_paid(oid, "test", "canon-e2e", "e2e-capture")
print("PAID", ok)

with get_db() as conn:
    jobs = conn.execute(
        "SELECT id, doc_type, status FROM doc_print_jobs WHERE order_id=? ORDER BY id",
        (oid,),
    ).fetchall()
    print("JOBS", [(j["id"], j["doc_type"], j["status"]) for j in jobs])
    if not jobs:
        enqueue_order_docs(conn, oid)
        conn.commit()
        jobs = conn.execute(
            "SELECT id, doc_type, status FROM doc_print_jobs WHERE order_id=? ORDER BY id",
            (oid,),
        ).fetchall()
        print("JOBS_ENQUEUED", [(j["id"], j["doc_type"], j["status"]) for j in jobs])
    order = get_order(oid)
    print("ORDER_STATUS", order.get("status"), order.get("payment_status"), order.get("order_number"))
'''


def ssh_py(script: str) -> str:
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, 22, USER, PASSWORD, timeout=40, allow_agent=False, look_for_keys=False)
    sftp = client.open_sftp()
    remote_path = "/tmp/canon_e2e_test.py"
    with sftp.file(remote_path, "w") as f:
        f.write(script)
    sftp.close()
    cmd = f"cd {REMOTE} && PYTHONPATH={REMOTE} .venv/bin/python {remote_path}"
    _, o, e = client.exec_command(cmd, timeout=120)
    out = o.read().decode("utf-8", "replace")
    err = e.read().decode("utf-8", "replace")
    client.close()
    if err.strip():
        out += "\nERR:\n" + err[:2000]
    return out


def http_json(url: str, payload: dict | None = None, token: str = "") -> dict:
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {"Accept": "application/json"}
    if token:
        headers["X-Lager-Token"] = token
    if body is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(
        url, data=body, method="GET" if body is None else "POST", headers=headers
    )
    with urllib.request.urlopen(req, timeout=40) as resp:
        return json.loads(resp.read().decode("utf-8"))


def poll_jobs(order_id: int, timeout_sec: int = 90) -> list[dict]:
    token = http_json(
        SHOP + "/admin/lager/scanner-token", {"password": ADMIN_PW}
    )["token"]
    # Admin session not needed — read via SSH instead for status
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, 22, USER, PASSWORD, timeout=40, allow_agent=False, look_for_keys=False)
    deadline = time.time() + timeout_sec
    last: list[dict] = []
    while time.time() < deadline:
        check = f"""
import json
from app import get_db
with get_db() as conn:
    rows = conn.execute(
        "SELECT id, doc_type, status, error, updated_at FROM doc_print_jobs WHERE order_id={int(order_id)} ORDER BY id"
    ).fetchall()
    print(json.dumps([dict(r) for r in rows], ensure_ascii=False))
"""
        remote = "/tmp/canon_e2e_poll.py"
        sftp = client.open_sftp()
        with sftp.file(remote, "w") as f:
            f.write(check)
        sftp.close()
        _, o, _ = client.exec_command(
            f"cd {REMOTE} && PYTHONPATH={REMOTE} .venv/bin/python {remote}", timeout=60
        )
        raw = o.read().decode("utf-8", "replace").strip()
        try:
            last = json.loads(raw)
        except Exception:
            last = []
            print("poll raw", raw[:500])
        print(datetime.now().strftime("%H:%M:%S"), last)
        if last and all(j.get("status") in ("done", "failed") for j in last):
            break
        time.sleep(5)
    client.close()
    return last


def main() -> None:
    print("=== 1) Testbestellung + Zahlung ===")
    out = ssh_py(REMOTE_PY)
    print(out)
    order_id = None
    for line in out.splitlines():
        if line.startswith("ORDER_CREATED"):
            order_id = int(line.split()[1])
    if not order_id:
        raise SystemExit("keine Order-ID")

    print("=== 2) Warte auf Bridge/Canon (max ~90s) ===")
    jobs = poll_jobs(order_id, 90)
    print("=== Ergebnis ===")
    for j in jobs:
        print(j)
    ok = bool(jobs) and all(j.get("status") == "done" for j in jobs)
    print("PRINT_OK" if ok else "PRINT_FAIL")
    print("ORDER_ID", order_id)


if __name__ == "__main__":
    main()
