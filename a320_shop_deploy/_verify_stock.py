from app import get_db

with get_db() as conn:
    print("PART", dict(conn.execute(
        "SELECT id,name,qty,shop_product_id FROM warehouse_parts WHERE shop_product_id=24"
    ).fetchone() or {}))
    print("SHOP", dict(conn.execute(
        "SELECT id,name,stock,coming_soon FROM products WHERE id=24"
    ).fetchone() or {}))
    print("SHOP26", dict(conn.execute(
        "SELECT id,name,stock FROM products WHERE id=26"
    ).fetchone() or {}))
