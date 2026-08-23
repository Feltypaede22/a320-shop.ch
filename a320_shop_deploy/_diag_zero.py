from app import get_db

with get_db() as conn:
    print("=== ALL ENCOD* PARTS ===")
    for p in conn.execute(
        "SELECT * FROM warehouse_parts WHERE lower(name) LIKE '%encod%' OR lower(print_key) LIKE '%encod%'"
    ):
        print(dict(p))

    print("=== PRODUCTS 24 ===")
    print(dict(conn.execute("SELECT * FROM products WHERE id=24").fetchone()))

    print("=== MOVES SCHEMA ===")
    print(conn.execute("PRAGMA table_info(warehouse_moves)").fetchall())

    print("=== LAST MOVES ===")
    cols = [r[1] for r in conn.execute("PRAGMA table_info(warehouse_moves)")]
    print("cols", cols)
    for m in conn.execute("SELECT * FROM warehouse_moves ORDER BY id DESC LIMIT 20"):
        print(dict(m))

    print("=== PART 45 HISTORY NOTES ===")
    # try common column names
    try:
        for m in conn.execute(
            "SELECT * FROM warehouse_moves WHERE part_id=45 OR barcode='LS000024' ORDER BY id DESC LIMIT 20"
        ):
            print(dict(m))
    except Exception as e:
        print("err", e)
