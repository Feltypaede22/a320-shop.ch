"""Reset today's admin stats by deleting all orders created today."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

DB = Path("/var/www/a320-pedestal-shop/shop.db")


def main() -> None:
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    like = f"{today}%"
    conn = sqlite3.connect(str(DB))
    conn.row_factory = sqlite3.Row

    orders = conn.execute(
        "SELECT id, status, created_at, guest_email, customer_id FROM orders WHERE created_at LIKE ?",
        (like,),
    ).fetchall()
    oids = [int(r["id"]) for r in orders]
    print("today", today)
    print("orders_today", [dict(r) for r in orders])

    # Also clear returns linked to those orders
    rids = []
    if oids:
        placeholders = ",".join("?" * len(oids))
        rets = conn.execute(
            f"SELECT id FROM return_requests WHERE order_id IN ({placeholders})",
            oids,
        ).fetchall()
        rids = [int(r["id"]) for r in rets]
    print("return_ids", rids)

    deleted: dict[str, int] = {}
    for rid in rids:
        deleted["return_items"] = deleted.get("return_items", 0) + conn.execute(
            "DELETE FROM return_request_items WHERE request_id = ?", (rid,)
        ).rowcount
        deleted["returns"] = deleted.get("returns", 0) + conn.execute(
            "DELETE FROM return_requests WHERE id = ?", (rid,)
        ).rowcount

    for oid in oids:
        for table in ("order_items", "customs_documents", "shipping_labels"):
            try:
                n = conn.execute(f"DELETE FROM {table} WHERE order_id = ?", (oid,)).rowcount
                deleted[table] = deleted.get(table, 0) + n
            except sqlite3.OperationalError:
                pass
        for table in ("label_print_jobs", "doc_print_jobs", "print_jobs"):
            try:
                n = conn.execute(f"DELETE FROM {table} WHERE order_id = ?", (oid,)).rowcount
                deleted[table] = deleted.get(table, 0) + n
            except sqlite3.OperationalError:
                pass
        deleted["orders"] = deleted.get("orders", 0) + conn.execute(
            "DELETE FROM orders WHERE id = ?", (oid,)
        ).rowcount

    conn.commit()

    # Verify today_stats style counts
    ordered = conn.execute(
        "SELECT COUNT(*) FROM orders WHERE created_at LIKE ?", (like,)
    ).fetchone()[0]
    shipped = conn.execute(
        "SELECT COUNT(*) FROM orders WHERE status = 'Versendet' AND created_at LIKE ?",
        (like,),
    ).fetchone()[0]
    rows = conn.execute(
        """
        SELECT id FROM orders
        WHERE created_at LIKE ? AND status NOT IN ('Storniert', 'Zahlung ausstehend')
        """,
        (like,),
    ).fetchall()

    print("deleted", deleted)
    print("remaining_ordered_today", ordered)
    print("remaining_shipped_today", shipped)
    print("remaining_revenue_orders", len(rows))
    conn.close()


if __name__ == "__main__":
    main()
