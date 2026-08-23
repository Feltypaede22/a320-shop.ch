"""Warteschlange: Lieferschein + Rechnung automatisch am Brother (lokale Bridge)."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone


DOC_TYPES = ("lieferschein", "rechnung")


def now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def init_print_queue(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS doc_print_jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id INTEGER NOT NULL,
            doc_type TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            error TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (order_id) REFERENCES orders(id)
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_doc_print_pending "
        "ON doc_print_jobs(status, id)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_doc_print_order "
        "ON doc_print_jobs(order_id, id DESC)"
    )


def enqueue_order_docs(
    conn: sqlite3.Connection,
    order_id: int,
    doc_types: tuple[str, ...] = DOC_TYPES,
) -> list[int]:
    """Legt ausstehende Druckjobs an (kein Doppel bei pending/printing)."""
    oid = int(order_id)
    created = now_utc()
    ids: list[int] = []
    for doc_type in doc_types:
        if doc_type not in DOC_TYPES:
            continue
        existing = conn.execute(
            """
            SELECT id FROM doc_print_jobs
            WHERE order_id = ? AND doc_type = ? AND status IN ('pending', 'printing')
            LIMIT 1
            """,
            (oid, doc_type),
        ).fetchone()
        if existing:
            ids.append(int(existing["id"]))
            continue
        cur = conn.execute(
            """
            INSERT INTO doc_print_jobs (
                order_id, doc_type, status, error, created_at, updated_at
            ) VALUES (?, ?, 'pending', '', ?, ?)
            """,
            (oid, doc_type, created, created),
        )
        ids.append(int(cur.lastrowid))
    return ids


def claim_pending_jobs(
    conn: sqlite3.Connection, limit: int = 4
) -> list[sqlite3.Row]:
    """Holt pending Jobs und markiert sie als printing."""
    rows = conn.execute(
        """
        SELECT j.*, o.ship_name, o.guest_email, o.status AS order_status
        FROM doc_print_jobs j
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
            UPDATE doc_print_jobs
            SET status = 'printing', updated_at = ?, error = ''
            WHERE id = ? AND status = 'pending'
            """,
            (stamp, int(row["id"])),
        )
        if cur.rowcount:
            claimed.append(row)
    return claimed


def ack_job(
    conn: sqlite3.Connection,
    job_id: int,
    *,
    ok: bool,
    error: str = "",
) -> bool:
    row = conn.execute(
        "SELECT id, status FROM doc_print_jobs WHERE id = ?",
        (int(job_id),),
    ).fetchone()
    if row is None:
        return False
    stamp = now_utc()
    status = "done" if ok else "failed"
    conn.execute(
        """
        UPDATE doc_print_jobs
        SET status = ?, error = ?, updated_at = ?
        WHERE id = ?
        """,
        (status, (error or "")[:500], stamp, int(job_id)),
    )
    return True


def requeue_job(conn: sqlite3.Connection, job_id: int) -> bool:
    row = conn.execute(
        "SELECT id FROM doc_print_jobs WHERE id = ?", (int(job_id),)
    ).fetchone()
    if row is None:
        return False
    stamp = now_utc()
    conn.execute(
        """
        UPDATE doc_print_jobs
        SET status = 'pending', error = '', updated_at = ?
        WHERE id = ?
        """,
        (stamp, int(job_id)),
    )
    return True


def list_recent_jobs(conn: sqlite3.Connection, limit: int = 40) -> list[sqlite3.Row]:
    return conn.execute(
        """
        SELECT j.*, o.ship_name, o.status AS order_status
        FROM doc_print_jobs j
        LEFT JOIN orders o ON o.id = j.order_id
        ORDER BY j.id DESC
        LIMIT ?
        """,
        (max(1, min(int(limit), 200)),),
    ).fetchall()


def count_by_status(conn: sqlite3.Connection) -> dict[str, int]:
    rows = conn.execute(
        "SELECT status, COUNT(*) AS n FROM doc_print_jobs GROUP BY status"
    ).fetchall()
    return {str(r["status"]): int(r["n"]) for r in rows}


def get_job(conn: sqlite3.Connection, job_id: int) -> sqlite3.Row | None:
    return conn.execute(
        """
        SELECT j.*, o.ship_name
        FROM doc_print_jobs j
        LEFT JOIN orders o ON o.id = j.order_id
        WHERE j.id = ?
        """,
        (int(job_id),),
    ).fetchone()
