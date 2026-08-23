"""Shop-Automatisierung: Nacht-Check, Reminder, Bewertungsmails, Hilfen für Versand/Zoll."""
from __future__ import annotations

import gzip
import os
import shutil
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get("SHOP_DB") or (APP_DIR / "shop.db"))
BACKUP_DIR = APP_DIR / "backups"
DOCS_DIR = APP_DIR / "order_docs"
PRINT_DIR = APP_DIR / "print_output"
PUBLIC_URL = os.environ.get("SHOP_PUBLIC_URL", "https://a320-shop.ch").rstrip("/")

PAYMENT_REMINDER_HOURS = 24
REVIEW_DAYS_AFTER_SHIP = 7
BACKUP_KEEP_DAYS = 14
DEFAULT_MIN_STOCK = 5


def ensure_min_stock_column(conn: sqlite3.Connection) -> None:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(products)").fetchall()}
    if "min_stock" not in cols:
        conn.execute(
            f"ALTER TABLE products ADD COLUMN min_stock INTEGER NOT NULL DEFAULT {DEFAULT_MIN_STOCK}"
        )
        conn.execute(
            f"UPDATE products SET min_stock = {DEFAULT_MIN_STOCK} WHERE min_stock IS NULL OR min_stock < 0"
        )


def ensure_stock_alerts(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS stock_alerts (
            product_id INTEGER PRIMARY KEY,
            last_stock INTEGER NOT NULL,
            sent_at TEXT NOT NULL
        )
        """
    )


def maybe_alert_low_stock(conn: sqlite3.Connection, product_ids: list[int] | None = None) -> list[dict]:
    """Sendet Nachschub-Mail wenn Bestand <= min_stock (einmal pro Unterschreitung)."""
    ensure_min_stock_column(conn)
    ensure_stock_alerts(conn)
    if product_ids:
        placeholders = ",".join("?" * len(product_ids))
        rows = conn.execute(
            f"SELECT id, name, code, stock, min_stock FROM products WHERE id IN ({placeholders})",
            list(product_ids),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT id, name, code, stock, min_stock FROM products"
        ).fetchall()

    to_mail: list[dict] = []
    for row in rows:
        pid = int(row["id"])
        stock = int(row["stock"] or 0)
        minimum = int(row["min_stock"] if row["min_stock"] is not None else DEFAULT_MIN_STOCK)
        alert = conn.execute(
            "SELECT last_stock FROM stock_alerts WHERE product_id = ?", (pid,)
        ).fetchone()
        if stock > minimum:
            if alert:
                conn.execute("DELETE FROM stock_alerts WHERE product_id = ?", (pid,))
            continue
        if alert:
            continue
        item = {
            "id": pid,
            "name": row["name"],
            "code": row["code"],
            "stock": stock,
            "min_stock": minimum,
        }
        to_mail.append(item)
        conn.execute(
            "INSERT OR REPLACE INTO stock_alerts (product_id, last_stock, sent_at) VALUES (?, ?, ?)",
            (pid, stock, utc_stamp()),
        )

    if to_mail:
        _send_low_stock_mail(to_mail)
    return to_mail


def _send_low_stock_mail(items: list[dict]) -> str:
    from mailer import _env, send_html_mail

    to_addr = _env("NIGHT_CHECK_TO") or _env("MAIL_REPLY_TO") or "info@a320-shop.ch"
    lines = ["Nachschub nötig — Lager unter Mindestbestand:", ""]
    for it in items:
        lines.append(
            f"· {it['name']} ({it['code']}): {it['stock']} Stück "
            f"(Minimum {it['min_stock']}) — Nachschub?"
        )
    lines.append("")
    lines.append(f"Admin: {PUBLIC_URL}/admin")
    body = "\n".join(lines)
    subject = f"[SkyPanel] Nachschub: {len(items)} Artikel unter Minimum"
    html = "<pre style='font-family:Segoe UI,monospace;font-size:13px'>" + body.replace(
        "<", "&lt;"
    ) + "</pre>"
    try:
        return send_html_mail(to_addr, subject, body, html)
    except Exception as exc:  # noqa: BLE001
        return f"fehler: {exc}"


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def utc_stamp() -> str:
    return utc_now().strftime("%Y-%m-%d %H:%M:%S UTC")


def is_abroad_country(country: str | None) -> bool:
    c = (country or "").strip().lower()
    if not c:
        return False
    return c not in {"schweiz", "switzerland", "ch", "swiss"}


def post_tracking_url(tracking: str | None) -> str:
    code = (tracking or "").strip()
    if not code or code == "—":
        return f"{PUBLIC_URL}/"
    return f"https://www.post.ch/swisspost-tracking?formattedParcelCodes={code}"


def ensure_mail_log(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS mail_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id INTEGER NOT NULL,
            kind TEXT NOT NULL,
            sent_at TEXT NOT NULL,
            UNIQUE(order_id, kind)
        )
        """
    )


def mail_already_sent(conn: sqlite3.Connection, order_id: int, kind: str) -> bool:
    ensure_mail_log(conn)
    row = conn.execute(
        "SELECT 1 FROM mail_log WHERE order_id = ? AND kind = ?",
        (order_id, kind),
    ).fetchone()
    return row is not None


def log_mail_sent(conn: sqlite3.Connection, order_id: int, kind: str) -> None:
    ensure_mail_log(conn)
    conn.execute(
        """
        INSERT OR IGNORE INTO mail_log (order_id, kind, sent_at)
        VALUES (?, ?, ?)
        """,
        (order_id, kind, utc_stamp()),
    )


def ensure_shipped_at_column(conn: sqlite3.Connection) -> None:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(orders)").fetchall()}
    if "shipped_at" not in cols:
        conn.execute("ALTER TABLE orders ADD COLUMN shipped_at TEXT")


def backup_database() -> Path | None:
    if not DB_PATH.is_file():
        return None
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    day = utc_now().strftime("%Y%m%d")
    dest = BACKUP_DIR / f"shop_{day}.db.gz"
    if dest.is_file():
        return dest
    with DB_PATH.open("rb") as src, gzip.open(dest, "wb") as out:
        shutil.copyfileobj(src, out)
    cutoff = utc_now() - timedelta(days=BACKUP_KEEP_DAYS)
    for path in BACKUP_DIR.glob("shop_*.db.gz"):
        try:
            stamp = path.stem.replace("shop_", "")[:8]
            when = datetime.strptime(stamp, "%Y%m%d").replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        if when < cutoff:
            path.unlink(missing_ok=True)
    return dest


def _parse_order_time(value: str | None) -> datetime | None:
    if not value:
        return None
    text = value.replace(" UTC", "").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(text[:19], fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def collect_night_report(conn: sqlite3.Connection) -> dict:
    ensure_mail_log(conn)
    ensure_shipped_at_column(conn)
    pending = conn.execute(
        """
        SELECT id, status, payment_status, created_at, guest_email, ship_country
        FROM orders
        WHERE COALESCE(payment_status, '') = 'pending'
          AND COALESCE(status, '') NOT IN ('Storniert', 'Versendet')
        ORDER BY id DESC
        LIMIT 80
        """
    ).fetchall()
    old_pending = []
    for row in pending:
        created = _parse_order_time(row["created_at"])
        if created and utc_now() - created >= timedelta(hours=PAYMENT_REMINDER_HOURS):
            old_pending.append(dict(row))

    missing_pdfs: list[dict] = []
    paid = conn.execute(
        """
        SELECT id, status, payment_status, created_at
        FROM orders
        WHERE COALESCE(payment_status, '') = 'paid'
          AND COALESCE(status, '') != 'Storniert'
          AND created_at >= datetime('now', '-14 days')
        ORDER BY id DESC
        LIMIT 120
        """
    ).fetchall()
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    for row in paid:
        oid = int(row["id"])
        hits = list(DOCS_DIR.glob(f"*A{oid:06d}*"))
        if not hits and PRINT_DIR.exists():
            hits = list(PRINT_DIR.glob(f"LS-*{oid}*"))
        if not hits:
            missing_pdfs.append({"id": oid, "status": row["status"]})

    abroad_open = conn.execute(
        """
        SELECT id, ship_country, status, payment_status
        FROM orders
        WHERE COALESCE(status, '') NOT IN ('Storniert', 'Versendet')
          AND COALESCE(ship_country, '') != ''
          AND lower(trim(ship_country)) NOT IN ('schweiz', 'switzerland', 'ch')
        ORDER BY id DESC
        LIMIT 40
        """
    ).fetchall()

    return {
        "pending_total": len(pending),
        "pending_old": old_pending,
        "missing_pdfs": missing_pdfs,
        "abroad_open": [dict(r) for r in abroad_open],
        "checked_at": utc_stamp(),
    }


def format_admin_digest(report: dict, backup_path: Path | None) -> tuple[str, str]:
    subject = f"[SkyPanel] Nacht-Check {utc_now().strftime('%Y-%m-%d')}"
    lines = [
        f"Nacht-Check {report['checked_at']}",
        "",
        f"Backup: {backup_path or 'kein Backup'}",
        f"Offene Zahlungen gesamt: {report['pending_total']}",
        f"Offen > {PAYMENT_REMINDER_HOURS}h: {len(report['pending_old'])}",
    ]
    for row in report["pending_old"][:20]:
        lines.append(
            f"  · #{row['id']} {row.get('status')} · {row.get('created_at')} · {row.get('guest_email') or '—'}"
        )
    lines.append("")
    lines.append(f"Fehlende PDFs (bezahlt, 14 Tage): {len(report['missing_pdfs'])}")
    for row in report["missing_pdfs"][:20]:
        lines.append(f"  · #{row['id']} Status {row.get('status')}")
    lines.append("")
    lines.append(f"Offene Ausland-Aufträge: {len(report['abroad_open'])}")
    for row in report["abroad_open"][:15]:
        lines.append(
            f"  · #{row['id']} → {row.get('ship_country')} · {row.get('status')} / {row.get('payment_status')}"
        )
    lines.append("")
    lines.append(f"Admin: {PUBLIC_URL}/admin/auftraege")
    return subject, "\n".join(lines)


def send_admin_digest(subject: str, body: str) -> str:
    from mailer import _env, send_html_mail

    to_addr = (
        _env("NIGHT_CHECK_TO")
        or _env("MAIL_REPLY_TO")
        or "info@a320-shop.ch"
    )
    html = (
        "<pre style='font-family:Segoe UI,monospace;font-size:13px'>"
        + body.replace("<", "&lt;")
        + "</pre>"
    )
    try:
        return send_html_mail(to_addr, subject, body, html)
    except Exception as exc:  # noqa: BLE001
        return f"fehler: {exc}"


def run_payment_reminders(conn: sqlite3.Connection, notify_fn) -> list[int]:
    ensure_mail_log(conn)
    sent: list[int] = []
    rows = conn.execute(
        """
        SELECT id, created_at FROM orders
        WHERE COALESCE(payment_status, '') = 'pending'
          AND COALESCE(status, '') = 'Zahlung ausstehend'
        """
    ).fetchall()
    for row in rows:
        oid = int(row["id"])
        created = _parse_order_time(row["created_at"])
        if not created or utc_now() - created < timedelta(hours=PAYMENT_REMINDER_HOURS):
            continue
        if mail_already_sent(conn, oid, "payment_reminder"):
            continue
        _, how = notify_fn(oid, "payment_reminder")
        if how and not str(how).startswith("fehler") and how not in ("keine-email", "keine-bestellung"):
            log_mail_sent(conn, oid, "payment_reminder")
            sent.append(oid)
    return sent


def run_review_mails(conn: sqlite3.Connection, notify_fn) -> list[int]:
    ensure_mail_log(conn)
    ensure_shipped_at_column(conn)
    sent: list[int] = []
    rows = conn.execute(
        """
        SELECT id, shipped_at, created_at FROM orders
        WHERE COALESCE(status, '') = 'Versendet'
          AND COALESCE(payment_status, '') = 'paid'
        """
    ).fetchall()
    for row in rows:
        oid = int(row["id"])
        when = _parse_order_time(row["shipped_at"]) or _parse_order_time(row["created_at"])
        if not when or utc_now() - when < timedelta(days=REVIEW_DAYS_AFTER_SHIP):
            continue
        if mail_already_sent(conn, oid, "review"):
            continue
        _, how = notify_fn(oid, "review")
        if how and not str(how).startswith("fehler") and how not in ("keine-email", "keine-bestellung"):
            log_mail_sent(conn, oid, "review")
            sent.append(oid)
    return sent


def run_night_jobs(notify_fn) -> dict:
    backup = backup_database()
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        report = collect_night_report(conn)
        reminders = run_payment_reminders(conn, notify_fn)
        reviews = run_review_mails(conn, notify_fn)
        low = maybe_alert_low_stock(conn)
        conn.commit()
        subject, body = format_admin_digest(report, backup)
        body += f"\n\nPayment-Reminder gesendet: {reminders or '—'}"
        body += f"\nReview-Mails gesendet: {reviews or '—'}"
        body += f"\nLow-Stock Alerts: {[x['name'] for x in low] or '—'}"
        how = send_admin_digest(subject, body)
        return {
            "backup": str(backup) if backup else None,
            "reminders": reminders,
            "reviews": reviews,
            "low_stock": low,
            "admin_mail": how,
            "report": report,
        }
    finally:
        conn.close()
