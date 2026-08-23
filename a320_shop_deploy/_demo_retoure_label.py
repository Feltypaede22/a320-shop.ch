"""Demo: Retoure im Admin sichtbar lassen + Post-PDF-Etikett auf Canon drucken."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import paramiko

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

VPS = "217.160.54.240"
VPS_USER = "root"
VPS_PW = "0tVBsArHqgvvafn"
REMOTE = "/var/www/a320-pedestal-shop"
PI_HOSTS = ["192.168.1.116", "192.168.1.119"]
PI_USER = "feltypaede"
KEY = Path.home() / ".ssh" / "id_ed25519"

SETUP = """
import json
from app import get_db
from label_queue import enqueue_label_for_packed
from returns import create_return_request, count_admin_unread
from shipping import get_order_line_items

EMAIL = "demo-retoure@a320-shop.ch"
with get_db() as conn:
    conn.execute("DELETE FROM return_request_items WHERE request_id IN (SELECT id FROM return_requests WHERE guest_email=?)", (EMAIL,))
    conn.execute("DELETE FROM return_requests WHERE guest_email=?", (EMAIL,))
    for oid in [r["id"] for r in conn.execute("SELECT id FROM orders WHERE guest_email=?", (EMAIL,)).fetchall()]:
        conn.execute("DELETE FROM label_print_jobs WHERE order_id=?", (oid,))
        conn.execute("DELETE FROM doc_print_jobs WHERE order_id=?", (oid,))
        conn.execute("DELETE FROM order_items WHERE order_id=?", (oid,))
        conn.execute("DELETE FROM orders WHERE id=?", (oid,))
    conn.execute("DELETE FROM customers WHERE lower(email)=?", (EMAIL.lower(),))
    conn.commit()
    p = conn.execute("SELECT * FROM products WHERE id=26").fetchone()
    cid = int(conn.execute(
        "INSERT INTO customers (email,name,phone,street,city,country,created_at) "
        "VALUES (?,?,?,?,?,?,datetime('now'))",
        (EMAIL, "Demo Retoure", "", "Test 1", "8000 Zuerich", "Schweiz"),
    ).lastrowid)
    oid = int(conn.execute(
        "INSERT INTO orders (product_id,customer_id,status,created_at,payment_method,"
        "guest_email,payment_status,ship_name,ship_street,ship_city,ship_country,"
        "shipping_chf,notes,tracking_number) "
        "VALUES (?,?,'Versendet',datetime('now'),'Test',?,'paid',?,?,?,?,0,?,?)",
        (26, cid, EMAIL, "Demo Kunde", "Musterstrasse 5", "8000 Zuerich", "Schweiz",
         "Demo Retoure sichtbar", "99.00.888888.88888888"),
    ).lastrowid)
    conn.execute(
        "INSERT INTO order_items (order_id,product_id,quantity,unit_price_chf,weight_kg,name) "
        "VALUES (?,?,1,?,?,?)",
        (oid, 26, float(p["price_eur"] or 0), 0.05, p["name"]),
    )
    order = {"id": oid, "customer_id": cid, "guest_email": EMAIL, "status": "Versendet"}
    items = get_order_line_items(conn, oid)
    lines = [(int(i["id"]), int(i["product_id"]), 1, str(i["name"])) for i in items]
    rid = create_return_request(conn, order, "defekt", "Demo-Retoure zum Anschauen im Admin.", lines)
    lbl = enqueue_label_for_packed(conn, oid, reason="post_label_demo")
    conn.commit()
    print(json.dumps({
        "order_id": oid,
        "return_id": rid,
        "label_job": lbl.get("job_id"),
        "unread": count_admin_unread(conn),
        "bestellung_url": f"https://a320-shop.ch/bestellung/{oid}",
        "admin_retouren": "https://a320-shop.ch/admin/retouren",
    }, ensure_ascii=False))
"""


def main() -> int:
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(VPS, 22, VPS_USER, VPS_PW, timeout=40, allow_agent=False, look_for_keys=False)
    path = "/tmp/demo_retoure_label.py"
    sftp = c.open_sftp()
    with sftp.file(path, "w") as f:
        f.write(SETUP)
    sftp.close()
    _, o, e = c.exec_command(
        f"cd {REMOTE} && PYTHONPATH={REMOTE} .venv/bin/python {path}", timeout=90
    )
    out = o.read().decode("utf-8", "replace")
    err = e.read().decode("utf-8", "replace")
    c.close()
    print(out)
    if err.strip():
        print("STDERR:", err[:500])
    data = {}
    for line in out.splitlines():
        if line.strip().startswith("{"):
            data = json.loads(line)
            break
    if not data:
        return 1

    key = paramiko.Ed25519Key.from_private_key_file(str(KEY))
    for host in PI_HOSTS:
        pc = paramiko.SSHClient()
        pc.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            pc.connect(host, username=PI_USER, pkey=key, timeout=12, allow_agent=False, look_for_keys=False)
            cmd = (
                "cd ~/SkyPanel-Raspi/bridges && ../.venv/bin/python -c "
                "'import label_print_bridge as l; c=l.load_cfg(); "
                "t=l.login_token(c.get(\"password\") or \"skypanel\"); l.process_once(c,t)'"
            )
            _, po, pe = pc.exec_command(cmd, timeout=60)
            print("PI print:", po.read().decode("utf-8", "replace"))
            if pe.read().decode().strip():
                print("PI err:", pe.read().decode()[:300])
            _, fo, _ = pc.exec_command(
                f"file ~/.config/SkyPanelLager/labels/etikett-{data['order_id']}-job{data['label_job']}.pdf"
            )
            print("PDF check:", fo.read().decode().strip())
            pc.close()
            break
        except Exception as exc:
            print(f"Pi {host}: {exc}")

    print("\nDemo aktiv (NICHT gelöscht):")
    print(f"  Admin Retouren: {data.get('admin_retouren')}")
    print(f"  Bestellung Shop: {data.get('bestellung_url')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
