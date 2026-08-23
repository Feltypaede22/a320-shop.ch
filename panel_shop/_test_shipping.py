from app import init_db, get_db
from shipping import process_new_order

init_db()
conn = get_db()
conn.execute("UPDATE products SET stock = 10")
conn.execute(
    "INSERT OR IGNORE INTO customers (email, name, created_at) VALUES (?, ?, ?)",
    ("test@de.de", "Test DE", "now"),
)
cid = conn.execute(
    "SELECT id FROM customers WHERE email = ?", ("test@de.de",)
).fetchone()[0]
conn.execute(
    "UPDATE customers SET street=?, city=?, country=? WHERE id=?",
    ("Berlin 1", "Berlin", "Deutschland", cid),
)
cur = conn.execute(
    "INSERT INTO orders (product_id, customer_id, status, created_at) VALUES (1, ?, ?, ?)",
    (cid, "Bestätigt", "now"),
)
oid = cur.lastrowid
process_new_order(conn, oid, cid)
conn.commit()
c = conn.execute(
    "SELECT form_type FROM customs_documents WHERE order_id=?", (oid,)
).fetchone()
t = conn.execute(
    "SELECT tracking_number FROM orders WHERE id=?", (oid,)
).fetchone()
print("OK CN:", c[0], "Tracking:", t[0])
