from app import get_db

with get_db() as conn:
    rows = conn.execute(
        "SELECT id, status, qty, print_key, detail FROM printer_jobs WHERE id >= 7 ORDER BY id"
    ).fetchall()
    for x in rows:
        d = dict(x)
        d["detail"] = (d.get("detail") or "").replace("\u2192", "->")[:180]
        print(d)
    p = conn.execute(
        "SELECT name, qty FROM warehouse_parts WHERE lower(name) LIKE '%encord%'"
    ).fetchone()
    print("STOCK", dict(p) if p else None)
    j9 = conn.execute("SELECT id, status FROM printer_jobs WHERE id = 9").fetchone()
    print("JOB9", dict(j9) if j9 else None)
