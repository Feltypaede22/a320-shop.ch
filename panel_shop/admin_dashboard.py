"""Admin-Dashboard und Backup-Monitor — Live-Daten."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

from backup_queue import build_backup_summary, list_recent_backup_jobs


def _order_board_counts(conn: sqlite3.Connection) -> dict[str, int]:
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    neu = conn.execute(
        "SELECT COUNT(*) FROM orders WHERE status = 'Bestätigt'"
    ).fetchone()[0]
    fertigung = conn.execute(
        "SELECT COUNT(*) FROM orders WHERE status = 'In Bearbeitung'"
    ).fetchone()[0]
    pack = conn.execute(
        "SELECT COUNT(*) FROM orders WHERE status = 'Verpackt'"
    ).fetchone()[0]
    post = conn.execute(
        """
        SELECT COUNT(*) FROM orders
        WHERE status = 'Versendet'
          AND (
            COALESCE(shipped_at, '') LIKE ?
            OR (COALESCE(shipped_at, '') = '' AND created_at LIKE ?)
          )
        """,
        (f"{today}%", f"{today}%"),
    ).fetchone()[0]
    return {
        "neu": int(neu),
        "fertigung": int(fertigung),
        "pack": int(pack),
        "post": int(post),
    }


def _low_stock_count(conn: sqlite3.Connection) -> int:
    shop = conn.execute(
        """
        SELECT COUNT(*) FROM products
        WHERE min_stock > 0 AND stock <= min_stock
        """
    ).fetchone()[0]
    lager = conn.execute(
        "SELECT COUNT(*) FROM warehouse_parts WHERE qty <= min_qty"
    ).fetchone()[0]
    return int(shop) + int(lager)


def _low_stock_rows(conn: sqlite3.Connection, *, limit: int = 12) -> list[dict]:
    from warehouse import bambu_label, normalize_print_key

    rows = conn.execute(
        """
        SELECT wp.name, wp.qty AS lager_qty, wp.min_qty AS lager_min,
               wp.print_key, p.stock AS shop_stock, p.min_stock AS shop_min
        FROM warehouse_parts wp
        LEFT JOIN products p ON p.id = wp.shop_product_id
        WHERE (p.id IS NOT NULL AND p.min_stock > 0 AND p.stock <= p.min_stock)
           OR wp.qty <= wp.min_qty
        ORDER BY COALESCE(p.stock, wp.qty) ASC, wp.name COLLATE NOCASE
        LIMIT ?
        """,
        (max(1, min(int(limit), 30)),),
    ).fetchall()
    out: list[dict] = []
    for row in rows:
        shop = int(row["shop_stock"]) if row["shop_stock"] is not None else int(row["lager_qty"])
        min_val = int(row["shop_min"]) if row["shop_min"] is not None else int(row["lager_min"] or 5)
        pk = normalize_print_key(row["print_key"] or row["name"] or "")
        printer = bambu_label(pk) if pk in ("p1s", "p1p") else ("K40" if pk == "k40" else (pk.upper() or "—"))
        out.append(
            {
                "name": row["name"],
                "shop": shop,
                "min": min_val,
                "printer": printer,
            }
        )
    return out


def _printer_rows(conn: sqlite3.Connection) -> list[dict]:
    from warehouse import (
        BAMBU_PRINTERS,
        bambu_label,
        get_laser_state,
        get_printer_state,
        printer_is_busy,
        printer_is_online,
    )

    rows: list[dict] = []
    for key in BAMBU_PRINTERS:
        st = get_printer_state(conn, key)
        online = printer_is_online(st) if st else False
        busy = printer_is_busy(st) if st else False
        state = (st["gcode_state"] if st else "") or ("OFFLINE" if not online else "IDLE")
        if busy and online:
            state = (st["gcode_state"] if st else "BUSY") or "BUSY"
        filename = (st["filename"] if st else "") or ""
        rows.append(
            {
                "key": key,
                "label": bambu_label(key),
                "online": online,
                "state": state,
                "file": filename,
                "ok": True if online and not busy else (None if not online else True),
            }
        )

    try:
        laser = get_laser_state(conn)
    except Exception:
        laser = None
    if laser:
        ld = dict(laser)
        online = bool(ld.get("online"))
        rows.append(
            {
                "key": "k40",
                "label": "K40",
                "online": online,
                "state": (ld.get("gcode_state") or "Bereit") if online else "—",
                "file": ld.get("filename") or "",
                "ok": online,
            }
        )

    try:
        from print_queue import count_by_status

        counts = count_by_status(conn)
        pending = int(counts.get("pending") or 0) + int(counts.get("printing") or 0)
        rows.append(
            {
                "key": "canon",
                "label": "Canon",
                "online": True,
                "state": f"{pending} in Queue" if pending else "Queue leer",
                "file": "",
                "ok": pending == 0,
            }
        )
    except Exception:
        rows.append(
            {
                "key": "canon",
                "label": "Canon",
                "online": False,
                "state": "—",
                "file": "",
                "ok": None,
            }
        )
    return rows


def build_dashboard_context(conn: sqlite3.Connection, stats: dict) -> dict:
    from returns import count_admin_unread
    from support import count_admin_open

    stats = dict(stats)
    stats["low_stock_count"] = _low_stock_count(conn)
    return {
        "stats": stats,
        "board": _order_board_counts(conn),
        "printers": _printer_rows(conn),
        "backup": build_backup_summary(conn),
        "low_stock": _low_stock_rows(conn),
        "retouren_open": count_admin_unread(conn),
        "support_open": count_admin_open(conn),
        "today_label": datetime.now().strftime("%A, %d.%m.%Y"),
    }


def build_backup_page_context(conn: sqlite3.Connection) -> dict:
    return {
        "backup": build_backup_summary(conn),
        "recent_jobs": list_recent_backup_jobs(conn, limit=50),
    }
