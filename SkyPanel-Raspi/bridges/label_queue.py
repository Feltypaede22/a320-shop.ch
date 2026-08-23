"""Warteschlange: Versandetiketten (Absender/Empfänger) — wie Canon-Docs.

Bis ein Etikettendrucker angeschlossen ist: Jobs bleiben pending bzw. Bridge
speichert die Datei lokal. Später: gleicher Poll → echter Druck.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path


def now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def init_label_queue(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS label_print_jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id INTEGER NOT NULL,
            tracking_number TEXT NOT NULL DEFAULT '',
            label_text TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending',
            error TEXT NOT NULL DEFAULT '',
            trigger_reason TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (order_id) REFERENCES orders(id)
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_label_print_pending "
        "ON label_print_jobs(status, id)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_label_print_order "
        "ON label_print_jobs(order_id, id DESC)"
    )


def build_and_store_label(
    conn: sqlite3.Connection, order_id: int, reason: str = "verpackt"
) -> dict:
    """Erzeugt Etikett-Text + Tracking und legt History + Queue-Job an."""
    from shipping import (
        build_label_text,
        create_customs_document,
        ensure_tracking_number,
        estimate_delivery,
        order_shipment_totals,
        utc_now,
        _order_shipping_row,
        _resolve_destination,
        _simulate_print_to_file,
    )

    oid = int(order_id)
    row = _order_shipping_row(conn, oid)
    if row is None:
        return {"ok": False, "error": "Bestellung nicht gefunden"}

    tracking = ensure_tracking_number(conn, oid)
    customs = create_customs_document(conn, oid)
    dest = _resolve_destination(row)
    totals = order_shipment_totals(conn, oid)
    delivery = estimate_delivery(dest["country"], totals["weight_kg"])
    label_text = build_label_text(
        oid, tracking, dest, totals["names"], customs, delivery
    )
    label_text += f"\nTrigger: {reason}\nStatus: bereit für Etikettendrucker\n"

    filepath = _simulate_print_to_file(oid, label_text)
    created = utc_now()
    conn.execute(
        """
        INSERT INTO shipping_labels (
            order_id, tracking_number, label_text, printed_at,
            print_file_path, trigger_reason, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (oid, tracking, label_text, created, str(filepath), reason, created),
    )

    existing = conn.execute(
        """
        SELECT id FROM label_print_jobs
        WHERE order_id = ? AND status IN ('pending', 'printing', 'waiting_printer')
        LIMIT 1
        """,
        (oid,),
    ).fetchone()
    if existing:
        conn.execute(
            """
            UPDATE label_print_jobs
            SET tracking_number = ?, label_text = ?, updated_at = ?,
                trigger_reason = ?, error = ''
            WHERE id = ?
            """,
            (tracking, label_text, now_utc(), reason, int(existing["id"])),
        )
        job_id = int(existing["id"])
    else:
        cur = conn.execute(
            """
            INSERT INTO label_print_jobs (
                order_id, tracking_number, label_text, status, error,
                trigger_reason, created_at, updated_at
            ) VALUES (?, ?, ?, 'pending', '', ?, ?, ?)
            """,
            (oid, tracking, label_text, reason, now_utc(), now_utc()),
        )
        job_id = int(cur.lastrowid)

    return {
        "ok": True,
        "job_id": job_id,
        "tracking": tracking,
        "label_path": str(filepath),
        "order_id": oid,
    }


def enqueue_label_for_packed(
    conn: sqlite3.Connection, order_id: int, reason: str = "verpackt"
) -> dict:
    return build_and_store_label(conn, order_id, reason=reason)


def claim_pending_label_jobs(
    conn: sqlite3.Connection, limit: int = 4
) -> list[sqlite3.Row]:
    rows = conn.execute(
        """
        SELECT j.*, o.ship_name, o.ship_street, o.ship_city, o.ship_country,
               o.status AS order_status
        FROM label_print_jobs j
        LEFT JOIN orders o ON o.id = j.order_id
        WHERE j.status = 'pending'
        ORDER BY j.id ASC
        LIMIT ?
        """,
        (max(1, min(int(limit), 20)),),
    ).fetchall()
    claimed: list[sqlite3.Row] = []
    stamp = now_utc()
    for row in rows:
        cur = conn.execute(
            """
            UPDATE label_print_jobs
            SET status = 'printing', updated_at = ?, error = ''
            WHERE id = ? AND status = 'pending'
            """,
            (stamp, int(row["id"])),
        )
        if cur.rowcount:
            claimed.append(row)
    return claimed


def ack_label_job(
    conn: sqlite3.Connection,
    job_id: int,
    *,
    ok: bool,
    error: str = "",
    waiting_printer: bool = False,
) -> bool:
    row = conn.execute(
        "SELECT id, status FROM label_print_jobs WHERE id = ?", (int(job_id),)
    ).fetchone()
    if not row:
        return False
    if waiting_printer:
        status = "waiting_printer"
    elif ok:
        status = "done"
    else:
        status = "error"
    conn.execute(
        """
        UPDATE label_print_jobs
        SET status = ?, error = ?, updated_at = ?
        WHERE id = ?
        """,
        (status, (error or "")[:500], now_utc(), int(job_id)),
    )
    return True


def requeue_label_job(conn: sqlite3.Connection, job_id: int) -> bool:
    row = conn.execute(
        "SELECT id FROM label_print_jobs WHERE id = ?", (int(job_id),)
    ).fetchone()
    if not row:
        return False
    conn.execute(
        """
        UPDATE label_print_jobs
        SET status = 'pending', error = '', updated_at = ?
        WHERE id = ?
        """,
        (now_utc(), int(job_id)),
    )
    return True


def get_label_job(conn: sqlite3.Connection, job_id: int):
    return conn.execute(
        "SELECT * FROM label_print_jobs WHERE id = ?", (int(job_id),)
    ).fetchone()


def list_recent_label_jobs(conn: sqlite3.Connection, limit: int = 40):
    return conn.execute(
        """
        SELECT j.*, o.ship_name, o.status AS order_status
        FROM label_print_jobs j
        LEFT JOIN orders o ON o.id = j.order_id
        ORDER BY j.id DESC
        LIMIT ?
        """,
        (max(1, min(int(limit), 100)),),
    ).fetchall()


def count_label_by_status(conn: sqlite3.Connection) -> dict[str, int]:
    out: dict[str, int] = {}
    for row in conn.execute(
        "SELECT status, COUNT(*) AS n FROM label_print_jobs GROUP BY status"
    ):
        out[str(row["status"])] = int(row["n"])
    return out


def label_output_dir() -> Path:
    if __import__("sys").platform == "win32":
        base = Path.home() / "AppData" / "Roaming" / "SkyPanelLager" / "labels"
    else:
        base = Path.home() / ".config" / "SkyPanelLager" / "labels"
    base.mkdir(parents=True, exist_ok=True)
    return base
