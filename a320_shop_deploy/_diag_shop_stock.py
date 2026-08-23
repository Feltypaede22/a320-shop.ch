from app import get_db
from warehouse import resolve_shop_product_id, normalize_print_key

with get_db() as conn:
    print("=== 3D PARTS ===")
    for p in conn.execute(
        "SELECT id, name, qty, category, print_key, shop_product_id, barcode "
        "FROM warehouse_parts WHERE lower(category)='3d' OR lower(name) LIKE '%encod%' "
        "OR lower(name) LIKE '%beleucht%' ORDER BY name"
    ):
        d = dict(p)
        sid = resolve_shop_product_id(conn, p)
        shop = None
        if sid:
            s = conn.execute(
                "SELECT id, name, stock FROM products WHERE id=?", (sid,)
            ).fetchone()
            shop = dict(s) if s else None
        print("PART", d)
        print("  resolved_shop", sid, shop)

    print("=== RECENT JOBS ===")
    for j in conn.execute(
        "SELECT id, status, qty, print_key, part_name, detail, created_at "
        "FROM printer_jobs ORDER BY id DESC LIMIT 5"
    ):
        d = dict(j)
        d["detail"] = (d.get("detail") or "").replace("\u2192", "->")[:200]
        print(d)

    print("=== RECENT MOVES ===")
    for m in conn.execute(
        "SELECT id, barcode, direction, qty, note, created_at "
        "FROM warehouse_moves ORDER BY id DESC LIMIT 8"
    ):
        print(dict(m))
