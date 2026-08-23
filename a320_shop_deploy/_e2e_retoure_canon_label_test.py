"""E2E: Retoure testen, Canon (LS+RE) + Etikett auf Pi, danach Cleanup."""
from __future__ import annotations

import json
import sys
import time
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
TEST_EMAIL = "e2e-retoure-canon@a320-shop.ch"
PRODUCT_ID = 26


def vps_run(script: str, timeout: int = 120) -> str:
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(VPS, 22, VPS_USER, VPS_PW, timeout=40, allow_agent=False, look_for_keys=False)
    path = "/tmp/skypanel_e2e_test.py"
    sftp = c.open_sftp()
    with sftp.file(path, "w") as f:
        f.write(script)
    sftp.close()
    _, o, e = c.exec_command(
        f"cd {REMOTE} && PYTHONPATH={REMOTE} .venv/bin/python {path}", timeout=timeout
    )
    out = o.read().decode("utf-8", "replace")
    err = e.read().decode("utf-8", "replace")
    c.close()
    if err.strip():
        out += "\nSTDERR:\n" + err[:1500]
    return out


def pi_run(cmd: str, timeout: int = 90) -> str:
    key = paramiko.Ed25519Key.from_private_key_file(str(KEY))
    last = ""
    for host in PI_HOSTS:
        c = paramiko.SSHClient()
        c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            c.connect(host, username=PI_USER, pkey=key, timeout=12, allow_agent=False, look_for_keys=False)
            _, o, e = c.exec_command(cmd, timeout=timeout)
            last = o.read().decode("utf-8", "replace") + e.read().decode("utf-8", "replace")
            c.close()
            return last
        except Exception as exc:
            last = str(exc)
    return last


def parse_json_line(raw: str) -> dict:
    for line in raw.splitlines():
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                continue
    return {}


SETUP_SCRIPT = f'''
import json
from datetime import datetime, timezone
from app import get_db
from print_queue import enqueue_order_docs
from label_queue import enqueue_label_for_packed
from returns import create_return_request, count_admin_unread
from shipping import get_order_line_items

PRODUCT_ID = {PRODUCT_ID}
EMAIL = "{TEST_EMAIL}"
created = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

with get_db() as conn:
    p = conn.execute("SELECT * FROM products WHERE id=?", (PRODUCT_ID,)).fetchone()
    if not p:
        raise SystemExit("product missing")
    row = conn.execute("SELECT id FROM customers WHERE lower(email)=?", (EMAIL.lower(),)).fetchone()
    if row:
        cid = int(row["id"])
    else:
        cid = int(conn.execute(
            "INSERT INTO customers (email,name,phone,street,city,country,created_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (EMAIL, "E2E Test", "", "Testweg 1", "8000 Zuerich", "Schweiz", created),
        ).lastrowid)
    if int(p["stock"] or 0) < 1:
        conn.execute("UPDATE products SET stock=1 WHERE id=?", (PRODUCT_ID,))
    oid = int(conn.execute(
        "INSERT INTO orders (product_id,customer_id,status,created_at,payment_method,"
        "guest_email,payment_status,ship_name,ship_street,ship_city,ship_country,"
        "shipping_chf,notes,tracking_number) "
        "VALUES (?,?,'Versendet',?,'Gratis / Test',?,'paid',?,?,?,?,?,?,?)",
        (PRODUCT_ID, cid, created, EMAIL, "E2E Test", "Testweg 1", "8000 Zuerich",
         "Schweiz", 0, "E2E Retoure+Canon Test", "99.00.999999.99999999"),
    ).lastrowid)
    conn.execute(
        "INSERT INTO order_items (order_id,product_id,quantity,unit_price_chf,weight_kg,name) "
        "VALUES (?,?,1,?,?,?)",
        (oid, PRODUCT_ID, float(p["price_eur"] or 0), float(p["customs_weight_kg"] or 0.05), p["name"]),
    )
    conn.execute("UPDATE products SET stock = stock - 1 WHERE id=? AND stock >= 1", (PRODUCT_ID,))
    order = {{
        "id": oid,
        "customer_id": cid,
        "guest_email": EMAIL,
        "status": "Versendet",
    }}
    items = get_order_line_items(conn, oid)
    lines = [(int(i["id"]), int(i["product_id"]), 1, str(i["name"])) for i in items]
    rid = create_return_request(conn, order, "defekt", "E2E automatischer Retoure-Test.", lines)
    doc_ids = enqueue_order_docs(conn, oid)
    lbl = enqueue_label_for_packed(conn, oid, reason="e2e_test")
    conn.commit()
    docs = conn.execute(
        "SELECT id, doc_type, status FROM doc_print_jobs WHERE order_id=? ORDER BY id", (oid,)
    ).fetchall()
    labels = conn.execute(
        "SELECT id, status FROM label_print_jobs WHERE order_id=? ORDER BY id", (oid,)
    ).fetchall()
    print(json.dumps({{
        "order_id": oid,
        "return_id": rid,
        "doc_ids": doc_ids,
        "label_job": lbl.get("job_id"),
        "returns_unread": count_admin_unread(conn),
        "docs": [dict(r) for r in docs],
        "labels": [dict(r) for r in labels],
    }}, ensure_ascii=False))
'''

CLEANUP_SCRIPT = f'''
import json
from app import get_db, restock_order
EMAIL = "{TEST_EMAIL}"
deleted = {{"orders": [], "returns": 0}}
with get_db() as conn:
    oids = [r["id"] for r in conn.execute(
        "SELECT id FROM orders WHERE lower(guest_email)=? OR notes LIKE '%E2E%'",
        (EMAIL.lower(),),
    ).fetchall()]
    for oid in oids:
        for rid in conn.execute("SELECT id FROM return_requests WHERE order_id=?", (oid,)).fetchall():
            conn.execute("DELETE FROM return_request_items WHERE request_id=?", (int(rid["id"]),))
            deleted["returns"] += 1
        conn.execute("DELETE FROM return_requests WHERE order_id=?", (oid,))
        conn.execute("DELETE FROM doc_print_jobs WHERE order_id=?", (oid,))
        conn.execute("DELETE FROM label_print_jobs WHERE order_id=?", (oid,))
        conn.execute("DELETE FROM shipping_labels WHERE order_id=?", (oid,))
        conn.execute("DELETE FROM customs_documents WHERE order_id=?", (oid,))
        restock_order(conn, oid)
        conn.execute("DELETE FROM order_items WHERE order_id=?", (oid,))
        conn.execute("DELETE FROM orders WHERE id=?", (oid,))
        deleted["orders"].append(oid)
    conn.execute("DELETE FROM customers WHERE lower(email)=?", (EMAIL.lower(),))
    conn.commit()
print(json.dumps(deleted, ensure_ascii=False))
'''


def poll_jobs(order_id: int, timeout: int = 120) -> dict:
    poll_py = f"""
import json
from app import get_db
oid = {int(order_id)}
with get_db() as conn:
    docs = conn.execute(
        "SELECT id, doc_type, status, error FROM doc_print_jobs WHERE order_id=? ORDER BY id",
        (oid,),
    ).fetchall()
    labels = conn.execute(
        "SELECT id, status, error FROM label_print_jobs WHERE order_id=? ORDER BY id",
        (oid,),
    ).fetchall()
    ret = conn.execute(
        "SELECT id, status FROM return_requests WHERE order_id=?", (oid,)
    ).fetchall()
out = {{"docs": [dict(r) for r in docs], "labels": [dict(r) for r in labels], "returns": [dict(r) for r in ret]}}
print("POLL_JSON=" + json.dumps(out, ensure_ascii=False))
"""
    deadline = time.time() + timeout
    last: dict = {}
    while time.time() < deadline:
        raw = vps_run(poll_py, timeout=60)
        for line in raw.splitlines():
            if line.startswith("POLL_JSON="):
                try:
                    last = json.loads(line[len("POLL_JSON="):])
                except json.JSONDecodeError:
                    pass
        docs = last.get("docs") or []
        labels = last.get("labels") or []
        print(time.strftime("%H:%M:%S"), last)
        if docs and labels:
            if all(d.get("status") == "done" for d in docs) and all(
                l.get("status") == "done" for l in labels
            ):
                break
        time.sleep(8)
    return last


def main() -> int:
    print("=== Pi: Label auf Canon + Hub bereit ===")
    print(pi_run(
        "python3 -c \"import json;from pathlib import Path;p=Path.home()/'.config/SkyPanelLager/label_bridge.json';"
        "d=json.loads(p.read_text()) if p.exists() else {};d.update({'password':'skypanel','enabled':True,"
        "'printer_name':'Canon_GX6000'});p.parent.mkdir(parents=True,exist_ok=True);"
        "p.write_text(json.dumps(d,indent=2));print('ok')\" && "
        "systemctl is-active skypanel-bridge"
    ))

    print("\n=== VPS: Testbestellung + Retoure + Druckjobs ===")
    setup_raw = vps_run(SETUP_SCRIPT)
    print(setup_raw[-2500:])
    data = parse_json_line(setup_raw)
    if not data.get("order_id"):
        for line in setup_raw.splitlines():
            if "POLL_JSON=" in line or line.strip().startswith("{"):
                print("LINE", line[:200])
        print("FEHLER: setup ohne order_id")
        vps_run(CLEANUP_SCRIPT)
        return 1
    oid = int(data["order_id"])
    print(f"ORDER {oid} RETURN {data.get('return_id')} unread={data.get('returns_unread')}")

    print("\n=== Pi: Bridge einmal Canon + Etikett anstossen ===")
    pi_once = pi_run(
        f"cd ~/SkyPanel-Raspi/bridges && ../.venv/bin/python -c \""
        "import brother_print_bridge as c, label_print_bridge as l; "
        "pw='skypanel'; t=c.login_token(pw); "
        "n1=c.BrotherBridge(c.load_cfg(), t).process_once(); "
        "l.process_once(l.load_cfg(), t); "
        f"print('canon_jobs', n1)\""
    )
    print(pi_once)

    print("\n=== Warte Druck-Jobs (max 120s) ===")
    status = poll_jobs(oid, 120)

    print("\n=== Pi Log ===")
    print(pi_run(
        "grep -E 'Canon|Etikett|lieferschein|rechnung|gedruckt|OK Job' "
        "~/.config/SkyPanelLager/hub.log 2>/dev/null | tail -25"
    ))

    docs = status.get("docs") or []
    labels = status.get("labels") or []
    rets = status.get("returns") or []
    docs_ok = len(docs) >= 2 and all(d.get("status") == "done" for d in docs)
    label_ok = bool(labels) and all(l.get("status") == "done" for l in labels)
    ret_ok = bool(rets)

    print("\n=== Cleanup ===")
    print(vps_run(CLEANUP_SCRIPT))

    print("\n=== ERGEBNIS ===")
    print(f"Retoure: {'OK' if ret_ok else 'FAIL'} {rets}")
    print(f"Canon LS+RE: {'OK' if docs_ok else 'FAIL'} {docs}")
    print(f"Etikett Canon: {'OK' if label_ok else 'FAIL'} {labels}")
    return 0 if (docs_ok and label_ok and ret_ok) else 1


if __name__ == "__main__":
    raise SystemExit(main())
