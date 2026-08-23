"""Clear all orders + returns for a customer email. Run on VPS."""
from __future__ import annotations

import sqlite3
from pathlib import Path

EMAIL = "schmid.patrick1993@gmail.com"
DB = Path("/var/www/a320-pedestal-shop/shop.db")


def main() -> None:
    email = EMAIL.strip().lower()
    conn = sqlite3.connect(str(DB))
    conn.row_factory = sqlite3.Row

    cust = conn.execute(
        "SELECT id, email, name FROM customers WHERE lower(email) = ?",
        (email,),
    ).fetchone()
    print("customer", dict(cust) if cust else None)
    cid = int(cust["id"]) if cust else None

    if cid is not None:
        orders = conn.execute(
            """
            SELECT id FROM orders
            WHERE customer_id = ?
               OR lower(COALESCE(guest_email,'')) = ?
            """,
            (cid, email),
        ).fetchall()
        rets = conn.execute(
            """
            SELECT id FROM return_requests
            WHERE customer_id = ?
               OR lower(COALESCE(guest_email,'')) = ?
               OR order_id IN (
                    SELECT id FROM orders
                    WHERE customer_id = ? OR lower(COALESCE(guest_email,'')) = ?
               )
            """,
            (cid, email, cid, email),
        ).fetchall()
    else:
        orders = conn.execute(
            "SELECT id FROM orders WHERE lower(COALESCE(guest_email,'')) = ?",
            (email,),
        ).fetchall()
        rets = conn.execute(
            """
            SELECT id FROM return_requests
            WHERE lower(COALESCE(guest_email,'')) = ?
               OR order_id IN (
                    SELECT id FROM orders WHERE lower(COALESCE(guest_email,'')) = ?
               )
            """,
            (email, email),
        ).fetchall()

    oids = [int(r["id"]) for r in orders]
    rids = [int(r["id"]) for r in rets]
    print("order_ids", oids)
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
            except sqlite3.OperationalError as exc:
                print("skip", table, exc)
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

    if cid is not None:
        left_o = conn.execute(
            """
            SELECT COUNT(*) AS n FROM orders
            WHERE customer_id = ? OR lower(COALESCE(guest_email,'')) = ?
            """,
            (cid, email),
        ).fetchone()["n"]
        left_r = conn.execute(
            """
            SELECT COUNT(*) AS n FROM return_requests
            WHERE customer_id = ? OR lower(COALESCE(guest_email,'')) = ?
            """,
            (cid, email),
        ).fetchone()["n"]
    else:
        left_o = conn.execute(
            "SELECT COUNT(*) AS n FROM orders WHERE lower(COALESCE(guest_email,'')) = ?",
            (email,),
        ).fetchone()["n"]
        left_r = conn.execute(
            "SELECT COUNT(*) AS n FROM return_requests WHERE lower(COALESCE(guest_email,'')) = ?",
            (email,),
        ).fetchone()["n"]

    print("deleted", deleted)
    print("remaining_orders", left_o)
    print("remaining_returns", left_r)
    conn.close()


if __name__ == "__main__":
    main()
