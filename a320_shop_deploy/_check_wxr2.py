from app import get_db
from warehouse import sync_shop_stock_from_part

with get_db() as conn:
    part = conn.execute(
        "SELECT * FROM warehouse_parts WHERE shop_product_id=25 OR lower(print_key) LIKE '%wetter%'"
    ).fetchone()
    print("PART", dict(part) if part else None)
    shop = conn.execute("SELECT id,stock,coming_soon FROM products WHERE id=25").fetchone()
    print("SHOP", dict(shop))
