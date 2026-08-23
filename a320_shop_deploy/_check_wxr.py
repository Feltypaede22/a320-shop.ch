from app import get_db

with get_db() as conn:
    print(dict(conn.execute(
        "SELECT id, name, stock, coming_soon, visible, price_eur FROM products WHERE id=25"
    ).fetchone()))
