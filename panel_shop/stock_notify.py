"""Wieder-verfügbar: Kunden benachrichtigen wenn Coming-Soon / ausverkauft → Lager > 0."""

from __future__ import annotations

import os
import re
import sqlite3

PUBLIC_URL = os.environ.get("SHOP_PUBLIC_URL", "https://a320-shop.ch").rstrip("/")


def ensure_stock_notify_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS stock_notify (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            product_id INTEGER NOT NULL,
            email TEXT NOT NULL,
            lang TEXT NOT NULL DEFAULT 'de',
            created_at TEXT NOT NULL,
            notified_at TEXT,
            UNIQUE(product_id, email)
        )
        """
    )


def _utc_stamp() -> str:
    from automation import utc_stamp

    return utc_stamp()


def subscribe(conn: sqlite3.Connection, product_id: int, email: str, *, lang: str = "de") -> tuple[bool, str]:
    ensure_stock_notify_table(conn)
    cleaned = (email or "").strip().lower()
    if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", cleaned):
        return False, "invalid_email"
    conn.execute(
        """
        INSERT OR IGNORE INTO stock_notify (product_id, email, lang, created_at)
        VALUES (?, ?, ?, ?)
        """,
        (product_id, cleaned, (lang or "de")[:2], _utc_stamp()),
    )
    return True, "ok"


def pending_count(conn: sqlite3.Connection, product_id: int) -> int:
    ensure_stock_notify_table(conn)
    row = conn.execute(
        """
        SELECT COUNT(*) FROM stock_notify
        WHERE product_id = ? AND notified_at IS NULL
        """,
        (product_id,),
    ).fetchone()
    return int(row[0] if row else 0)


def notify_waitlist(conn: sqlite3.Connection, product_id: int) -> int:
    """Sendet «wieder verfügbar» an alle offenen Einträge. Gibt Anzahl Mails zurück."""
    ensure_stock_notify_table(conn)
    product = conn.execute(
        "SELECT id, name, name_en, stock, coming_soon, visible FROM products WHERE id = ?",
        (product_id,),
    ).fetchone()
    if product is None:
        return 0
    stock = int(product["stock"] or 0)
    if stock <= 0 or int(product["coming_soon"] or 0) == 1:
        return 0
    if int(product["visible"] or 1) != 1:
        return 0

    rows = conn.execute(
        """
        SELECT id, email, lang FROM stock_notify
        WHERE product_id = ? AND notified_at IS NULL
        ORDER BY id
        """,
        (product_id,),
    ).fetchall()
    if not rows:
        return 0

    name_de = str(product["name"] or "")
    name_en = str(product["name_en"] or name_de)
    link = f"{PUBLIC_URL}/produkt/{product_id}"
    sent = 0
    now = _utc_stamp()

    for row in rows:
        lang = (row["lang"] or "de").strip().lower()
        if lang == "en":
            subject = f"Back in stock — {name_en} — SkyPanel Shop"
            body = (
                f"Hello,\n\n"
                f"good news: «{name_en}» is available again in the SkyPanel shop.\n"
                f"Order now: {link}\n\n"
                f"SkyPanel Shop — {PUBLIC_URL}\n"
            )
        else:
            subject = f"Wieder verfügbar — {name_de} — SkyPanel Shop"
            body = (
                f"Hallo,\n\n"
                f"gute Nachricht: «{name_de}» ist wieder im SkyPanel Shop verfügbar.\n"
                f"Jetzt bestellen: {link}\n\n"
                f"SkyPanel Shop — {PUBLIC_URL}\n"
            )
        try:
            from mailer import send_html_mail

            html = (
                "<div style='font-family:Segoe UI,sans-serif;font-size:15px;line-height:1.5'>"
                + body.replace("\n", "<br>")
                + f"<p><a href='{link}' style='font-weight:700'>→ Zum Produkt / View product</a></p>"
                + "</div>"
            )
            send_html_mail(row["email"], subject, body, html)
            sent += 1
            conn.execute(
                "UPDATE stock_notify SET notified_at = ? WHERE id = ?",
                (now, int(row["id"])),
            )
        except Exception:
            continue
    return sent
