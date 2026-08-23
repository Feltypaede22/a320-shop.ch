"""Warteschlange: PDF-Absicherung (Lieferschein, Rechnung, Lagerbestand).

Server haelt PDFs NUR kurz als Blob in der Queue.
Sobald Raspi + PC abgeholt haben → Blob weg, keine Dateien auf IONOS.
Archive nur auf Raspi-Desktop und PC-Ordnern.
"""
from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent

KINDS = frozenset({"lieferschein", "rechnung", "lagerbestand"})

EXPECTED_CLIENTS = frozenset(
    c.strip().lower()
    for c in (os.environ.get("BACKUP_CLIENTS") or "raspi,pc").split(",")
    if c.strip()
) or frozenset({"raspi", "pc"})


def now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def init_backup_queue(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS doc_backup_jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL,
            filename TEXT NOT NULL,
            rel_path TEXT NOT NULL DEFAULT '',
            order_id INTEGER,
            created_at TEXT NOT NULL,
            pdf_blob BLOB,
            purged_at TEXT
        )
        """
    )
    cols = {r[1] for r in conn.execute("PRAGMA table_info(doc_backup_jobs)").fetchall()}
    if "pdf_blob" not in cols:
        conn.execute("ALTER TABLE doc_backup_jobs ADD COLUMN pdf_blob BLOB")
    if "purged_at" not in cols:
        conn.execute("ALTER TABLE doc_backup_jobs ADD COLUMN purged_at TEXT")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS doc_backup_acks (
            job_id INTEGER NOT NULL,
            client_id TEXT NOT NULL,
            acked_at TEXT NOT NULL,
            PRIMARY KEY (job_id, client_id),
            FOREIGN KEY (job_id) REFERENCES doc_backup_jobs(id)
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_doc_backup_kind ON doc_backup_jobs(kind, id)"
    )


def resolve_backup_path(rel_path: str) -> Path | None:
    rel = (rel_path or "").replace("\\", "/").lstrip("/")
    if not rel or ".." in rel.split("/"):
        return None
    path = (APP_DIR / rel).resolve()
    try:
        path.relative_to(APP_DIR.resolve())
    except ValueError:
        return None
    return path if path.is_file() else None


def _unlink_quiet(path: Path | None) -> None:
    if path is None:
        return
    try:
        if path.is_file():
            path.unlink()
    except OSError:
        pass


def purge_job_from_server(conn: sqlite3.Connection, job_id: int) -> bool:
    row = conn.execute(
        "SELECT id, rel_path, purged_at FROM doc_backup_jobs WHERE id = ?",
        (int(job_id),),
    ).fetchone()
    if row is None:
        return False
    if row["purged_at"]:
        return True
    _unlink_quiet(resolve_backup_path(row["rel_path"] or ""))
    # Fallback: bekannte Ordner
    for folder in ("order_docs", "monatsberichte", "monatsberichte"):
        name = Path(row["rel_path"] or "").name
        if name:
            _unlink_quiet(APP_DIR / folder / name)
    conn.execute(
        """
        UPDATE doc_backup_jobs
        SET pdf_blob = NULL, purged_at = ?, rel_path = ''
        WHERE id = ?
        """,
        (now_utc(), int(job_id)),
    )
    return True


def maybe_purge_after_acks(conn: sqlite3.Connection, job_id: int) -> bool:
    rows = conn.execute(
        "SELECT client_id FROM doc_backup_acks WHERE job_id = ?",
        (int(job_id),),
    ).fetchall()
    got = {str(r["client_id"]).strip().lower() for r in rows}
    if not EXPECTED_CLIENTS.issubset(got):
        return False
    return purge_job_from_server(conn, job_id)


def enqueue_backup_bytes(
    conn: sqlite3.Connection,
    *,
    kind: str,
    filename: str,
    pdf_bytes: bytes,
    order_id: int | None = None,
    rel_path: str = "",
) -> int | None:
    kind = (kind or "").strip().lower()
    filename = Path(filename or "").name
    if kind not in KINDS or not filename or not pdf_bytes or len(pdf_bytes) < 20:
        return None
    existing = conn.execute(
        """
        SELECT id, purged_at FROM doc_backup_jobs
        WHERE kind = ? AND filename = ?
        ORDER BY id DESC LIMIT 1
        """,
        (kind, filename),
    ).fetchone()
    rel = (rel_path or "").replace("\\", "/").lstrip("/")
    if existing and not existing["purged_at"]:
        acks = conn.execute(
            "SELECT 1 FROM doc_backup_acks WHERE job_id = ? LIMIT 1",
            (int(existing["id"]),),
        ).fetchone()
        if not acks:
            conn.execute(
                "UPDATE doc_backup_jobs SET pdf_blob = ?, rel_path = ? WHERE id = ?",
                (pdf_bytes, rel, int(existing["id"])),
            )
            return int(existing["id"])
    cur = conn.execute(
        """
        INSERT INTO doc_backup_jobs
            (kind, filename, rel_path, order_id, created_at, pdf_blob, purged_at)
        VALUES (?, ?, ?, ?, ?, ?, NULL)
        """,
        (kind, filename, rel, order_id, now_utc(), pdf_bytes),
    )
    return int(cur.lastrowid)


def enqueue_order_backup(
    conn: sqlite3.Connection,
    order_id: int,
    saved: dict[str, Path],
) -> list[int]:
    ids: list[int] = []
    docs_dir = (APP_DIR / "order_docs").resolve()
    for kind, path in saved.items():
        if kind not in ("lieferschein", "rechnung"):
            continue
        p = Path(path)
        if not p.is_file():
            continue
        data = p.read_bytes()
        try:
            rel = p.resolve().relative_to(APP_DIR.resolve()).as_posix()
        except ValueError:
            rel = f"order_docs/{p.name}"
        jid = enqueue_backup_bytes(
            conn,
            kind=kind,
            filename=p.name,
            pdf_bytes=data,
            order_id=int(order_id),
            rel_path=rel,
        )
        if jid:
            ids.append(jid)
        # Sofort vom Server-Disk loeschen (Blob reicht)
        try:
            resolved = p.resolve()
            if resolved.parent == docs_dir or "order_docs" in str(resolved):
                p.unlink()
        except OSError:
            pass
    return ids


def enqueue_inventory_backup(conn: sqlite3.Connection, pdf_path: Path) -> int | None:
    p = Path(pdf_path)
    if not p.is_file():
        return None
    data = p.read_bytes()
    try:
        rel = p.resolve().relative_to(APP_DIR.resolve()).as_posix()
    except ValueError:
        rel = f"monatsberichte/{p.name}"
    jid = enqueue_backup_bytes(
        conn,
        kind="lagerbestand",
        filename=p.name,
        pdf_bytes=data,
        order_id=None,
        rel_path=rel,
    )
    _unlink_quiet(p)
    return jid


def pending_for_client(
    conn: sqlite3.Connection,
    client_id: str,
    *,
    limit: int = 20,
) -> list[sqlite3.Row]:
    cid = (client_id or "default").strip()[:80] or "default"
    return conn.execute(
        """
        SELECT j.id, j.kind, j.filename, j.rel_path, j.order_id, j.created_at
        FROM doc_backup_jobs j
        WHERE j.purged_at IS NULL
          AND j.pdf_blob IS NOT NULL
          AND length(j.pdf_blob) > 20
          AND NOT EXISTS (
            SELECT 1 FROM doc_backup_acks a
            WHERE a.job_id = j.id AND a.client_id = ?
          )
        ORDER BY j.id ASC
        LIMIT ?
        """,
        (cid, max(1, min(int(limit), 50))),
    ).fetchall()


def ack_backup(
    conn: sqlite3.Connection,
    job_id: int,
    client_id: str,
) -> bool:
    row = conn.execute(
        "SELECT id FROM doc_backup_jobs WHERE id = ?", (int(job_id),)
    ).fetchone()
    if row is None:
        return False
    cid = (client_id or "default").strip().lower()[:80] or "default"
    # Normalisiere: windows-pc / hostname-win32 → pc, *-linux → raspi wenn passend
    if cid in ("windows-pc", "windows", "win32", "pc-backup"):
        cid = "pc"
    if cid in ("raspberry", "raspberrypi", "pi"):
        cid = "raspi"
    conn.execute(
        """
        INSERT OR IGNORE INTO doc_backup_acks (job_id, client_id, acked_at)
        VALUES (?, ?, ?)
        """,
        (int(job_id), cid, now_utc()),
    )
    maybe_purge_after_acks(conn, int(job_id))
    return True


def get_backup_job(conn: sqlite3.Connection, job_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM doc_backup_jobs WHERE id = ?", (int(job_id),)
    ).fetchone()


def get_job_pdf_bytes(conn: sqlite3.Connection, job_id: int) -> bytes | None:
    row = conn.execute(
        "SELECT pdf_blob, purged_at FROM doc_backup_jobs WHERE id = ?",
        (int(job_id),),
    ).fetchone()
    if row is None or row["purged_at"]:
        return None
    blob = row["pdf_blob"]
    if not blob or len(blob) < 20:
        return None
    return bytes(blob)


def wipe_server_pdf_dirs() -> int:
    """Alle PDF-Dateien in order_docs / monatsberichte loeschen."""
    n = 0
    for folder_name in ("order_docs", "monatsberichte", "monatsberichte"):
        folder = APP_DIR / folder_name
        if not folder.is_dir():
            continue
        for p in folder.glob("*.pdf"):
            try:
                p.unlink()
                n += 1
            except OSError:
                pass
    return n


def count_pending_jobs(conn: sqlite3.Connection) -> int:
    row = conn.execute(
        """
        SELECT COUNT(*) AS n FROM doc_backup_jobs
        WHERE purged_at IS NULL
          AND pdf_blob IS NOT NULL
          AND length(pdf_blob) > 20
        """
    ).fetchone()
    return int(row["n"] if row else 0)


def _parse_utc_ts(raw: str) -> datetime | None:
    text = (raw or "").replace(" UTC", "").strip()
    if not text:
        return None
    try:
        return datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def format_ago_de(raw: str) -> str:
    dt = _parse_utc_ts(raw)
    if dt is None:
        return "—"
    age = (datetime.now(timezone.utc) - dt).total_seconds()
    if age < 60:
        return "gerade eben"
    if age < 3600:
        mins = int(age // 60)
        return f"vor {mins} Min"
    if age < 86400:
        hrs = int(age // 3600)
        return f"vor {hrs} Std"
    days = int(age // 86400)
    return f"vor {days} Tag{'en' if days != 1 else ''}"


def format_short_de(raw: str) -> str:
    dt = _parse_utc_ts(raw)
    if dt is None:
        return (raw or "")[:16]
    local = dt.astimezone()
    return local.strftime("%d.%m. %H:%M")


def summarize_client_acks(conn: sqlite3.Connection) -> dict[str, dict]:
    """Letzter Ack pro Client (raspi / pc)."""
    out: dict[str, dict] = {}
    for cid in EXPECTED_CLIENTS:
        row = conn.execute(
            """
            SELECT a.acked_at, j.kind, j.filename
            FROM doc_backup_acks a
            JOIN doc_backup_jobs j ON j.id = a.job_id
            WHERE lower(a.client_id) = ?
            ORDER BY a.acked_at DESC
            LIMIT 1
            """,
            (cid,),
        ).fetchone()
        if row:
            out[cid] = {
                "last_at": row["acked_at"],
                "last_ago": format_ago_de(row["acked_at"]),
                "detail": f"{row['kind']}: {row['filename']}",
            }
        else:
            out[cid] = {"last_at": "", "last_ago": "noch nie", "detail": "—"}
    return out


def build_backup_summary(conn: sqlite3.Connection) -> dict:
    pending = count_pending_jobs(conn)
    acks = summarize_client_acks(conn)
    server_pdfs = 0
    for folder_name in ("order_docs", "monatsberichte"):
        folder = APP_DIR / folder_name
        if folder.is_dir():
            server_pdfs += len(list(folder.glob("*.pdf")))

    def client_ok(cid: str, max_age_sec: int = 3600) -> bool:
        last = acks.get(cid, {}).get("last_at") or ""
        dt = _parse_utc_ts(last)
        if dt is None:
            return pending == 0
        age = (datetime.now(timezone.utc) - dt).total_seconds()
        return age <= max_age_sec

    names = {
        "raspi": "Raspberry Pi (PatrickS)",
        "pc": "Windows-PC",
    }
    clients = {}
    for cid in sorted(EXPECTED_CLIENTS):
        info = acks.get(cid, {})
        clients[cid] = {
            "name": names.get(cid, cid),
            "ok": client_ok(cid),
            "last": info.get("last_ago") or "—",
            "detail": info.get("detail") or "—",
        }

    return {
        "updated": datetime.now().strftime("%d.%m.%Y %H:%M Uhr"),
        "raspi": clients.get("raspi", {"name": "Raspberry Pi", "ok": False, "last": "—", "detail": "—"}),
        "pc": clients.get("pc", {"name": "Windows-PC", "ok": False, "last": "—", "detail": "—"}),
        "queue_pending": pending,
        "server_empty": pending == 0 and server_pdfs == 0,
    }


def list_recent_backup_jobs(conn: sqlite3.Connection, *, limit: int = 50) -> list[dict]:
    rows = conn.execute(
        """
        SELECT j.id, j.kind, j.filename, j.created_at, j.purged_at
        FROM doc_backup_jobs j
        ORDER BY j.id DESC
        LIMIT ?
        """,
        (max(1, min(int(limit), 100)),),
    ).fetchall()
    out: list[dict] = []
    for row in rows:
        jid = int(row["id"])
        ack_rows = conn.execute(
            "SELECT client_id FROM doc_backup_acks WHERE job_id = ?",
            (jid,),
        ).fetchall()
        got = {str(r["client_id"]).strip().lower() for r in ack_rows}
        out.append(
            {
                "kind": row["kind"],
                "filename": row["filename"],
                "raspi": "raspi" in got,
                "pc": "pc" in got,
                "time": format_short_de(row["created_at"] or ""),
                "purged": bool(row["purged_at"]),
            }
        )
    return out
