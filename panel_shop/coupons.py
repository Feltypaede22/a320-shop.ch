"""Gutschein-Codes — Validierung, Rabatt, Einlösung."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Any


def utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def ensure_coupon_tables(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS coupons (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT NOT NULL UNIQUE COLLATE NOCASE,
            discount_type TEXT NOT NULL,
            discount_value REAL NOT NULL,
            product_id INTEGER,
            category TEXT,
            min_order_chf REAL NOT NULL DEFAULT 0,
            max_uses INTEGER,
            used_count INTEGER NOT NULL DEFAULT 0,
            valid_from TEXT,
            valid_until TEXT,
            active INTEGER NOT NULL DEFAULT 1,
            note TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS coupon_redemptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id INTEGER NOT NULL UNIQUE,
            coupon_id INTEGER NOT NULL,
            discount_chf REAL NOT NULL,
            redeemed_at TEXT NOT NULL,
            FOREIGN KEY (order_id) REFERENCES orders(id),
            FOREIGN KEY (coupon_id) REFERENCES coupons(id)
        )
        """
    )


def ensure_order_coupon_columns(conn: sqlite3.Connection) -> None:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(orders)").fetchall()}
    if "coupon_code" not in cols:
        conn.execute("ALTER TABLE orders ADD COLUMN coupon_code TEXT")
    if "discount_chf" not in cols:
        conn.execute("ALTER TABLE orders ADD COLUMN discount_chf REAL NOT NULL DEFAULT 0")


def normalize_code(code: str) -> str:
    return (code or "").strip().upper()


def _parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    text = str(value).replace(" UTC", "").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(text[:19], fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def get_coupon(conn: sqlite3.Connection, code: str) -> sqlite3.Row | None:
    ensure_coupon_tables(conn)
    normalized = normalize_code(code)
    if not normalized:
        return None
    return conn.execute(
        "SELECT * FROM coupons WHERE code = ? COLLATE NOCASE",
        (normalized,),
    ).fetchone()


def list_coupons(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    ensure_coupon_tables(conn)
    return conn.execute(
        """
        SELECT c.*, p.name AS product_name
        FROM coupons c
        LEFT JOIN products p ON p.id = c.product_id
        ORDER BY c.active DESC, c.code
        """
    ).fetchall()


def validate_coupon(
    conn: sqlite3.Connection,
    code: str,
    cart_lines: list[dict],
    goods_chf: float,
    *,
    lang: str = "de",
) -> tuple[sqlite3.Row | None, float, str]:
    """Returns (coupon_row, discount_chf, error_key). error_key empty if OK."""
    coupon = get_coupon(conn, code)
    if coupon is None:
        return None, 0.0, "coupon_invalid"
    if int(coupon["active"] or 0) != 1:
        return None, 0.0, "coupon_invalid"

    now = datetime.now(timezone.utc)
    vf = _parse_ts(coupon["valid_from"])
    if vf and now < vf:
        return None, 0.0, "coupon_not_yet"
    vu = _parse_ts(coupon["valid_until"])
    if vu and now > vu:
        return None, 0.0, "coupon_expired"

    max_uses = coupon["max_uses"]
    used = int(coupon["used_count"] or 0)
    if max_uses is not None and int(max_uses) > 0 and used >= int(max_uses):
        return None, 0.0, "coupon_exhausted"

    goods = float(goods_chf or 0)
    min_order = float(coupon["min_order_chf"] or 0)
    if goods < min_order:
        return None, 0.0, "coupon_min_order"

    product_id = coupon["product_id"]
    if product_id is not None:
        pid = int(product_id)
        if not any(int(line["product"]["id"]) == pid for line in cart_lines):
            return None, 0.0, "coupon_product"

    category = (coupon["category"] or "").strip().lower()
    if category:
        if not any(
            str(line["product"].get("category") or "").strip().lower() == category
            for line in cart_lines
        ):
            return None, 0.0, "coupon_category"

    dtype = str(coupon["discount_type"] or "").strip().lower()
    value = float(coupon["discount_value"] or 0)
    if value <= 0:
        return None, 0.0, "coupon_invalid"

    if dtype == "percent":
        discount = round(goods * min(value, 100.0) / 100.0, 2)
    elif dtype == "fixed_chf":
        discount = round(min(value, goods), 2)
    else:
        return None, 0.0, "coupon_invalid"

    if discount <= 0:
        return None, 0.0, "coupon_invalid"
    return coupon, discount, ""


def redeem_coupon_for_order(conn: sqlite3.Connection, order_id: int) -> None:
    ensure_coupon_tables(conn)
    ensure_order_coupon_columns(conn)
    row = conn.execute(
        "SELECT coupon_code, discount_chf FROM orders WHERE id = ?",
        (order_id,),
    ).fetchone()
    if row is None or not (row["coupon_code"] or "").strip():
        return
    if conn.execute(
        "SELECT 1 FROM coupon_redemptions WHERE order_id = ?",
        (order_id,),
    ).fetchone():
        return
    coupon = get_coupon(conn, row["coupon_code"])
    if coupon is None:
        return
    discount = float(row["discount_chf"] or 0)
    conn.execute(
        """
        INSERT INTO coupon_redemptions (order_id, coupon_id, discount_chf, redeemed_at)
        VALUES (?, ?, ?, ?)
        """,
        (order_id, int(coupon["id"]), discount, utc_stamp()),
    )
    conn.execute(
        "UPDATE coupons SET used_count = used_count + 1, updated_at = ? WHERE id = ?",
        (utc_stamp(), int(coupon["id"])),
    )


def create_coupon(conn: sqlite3.Connection, payload: dict[str, Any]) -> int:
    ensure_coupon_tables(conn)
    now = utc_stamp()
    code = normalize_code(str(payload.get("code") or ""))
    if not code:
        raise ValueError("code_required")
    dtype = str(payload.get("discount_type") or "percent").strip().lower()
    if dtype not in ("percent", "fixed_chf"):
        raise ValueError("invalid_type")
    value = float(payload.get("discount_value") or 0)
    if value <= 0:
        raise ValueError("invalid_value")
    product_id = payload.get("product_id")
    product_id = int(product_id) if product_id not in (None, "", 0) else None
    category = (payload.get("category") or "").strip().lower() or None
    min_order = max(0.0, float(payload.get("min_order_chf") or 0))
    max_uses = payload.get("max_uses")
    max_uses = int(max_uses) if max_uses not in (None, "", 0) else None
    valid_from = (payload.get("valid_from") or "").strip() or None
    valid_until = (payload.get("valid_until") or "").strip() or None
    note = (payload.get("note") or "").strip() or None
    cur = conn.execute(
        """
        INSERT INTO coupons (
            code, discount_type, discount_value, product_id, category,
            min_order_chf, max_uses, valid_from, valid_until, active, note,
            created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
        """,
        (
            code,
            dtype,
            value,
            product_id,
            category,
            min_order,
            max_uses,
            valid_from,
            valid_until,
            note,
            now,
            now,
        ),
    )
    return int(cur.lastrowid)


def set_coupon_active(conn: sqlite3.Connection, coupon_id: int, active: bool) -> None:
    ensure_coupon_tables(conn)
    conn.execute(
        "UPDATE coupons SET active = ?, updated_at = ? WHERE id = ?",
        (1 if active else 0, utc_stamp(), coupon_id),
    )
