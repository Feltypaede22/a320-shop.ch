"""Kunden-Software-Downloads — Admin lädt Inno/EXE hoch, Kunden laden im Konto."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from flask import (
    Blueprint,
    flash,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
from werkzeug.utils import secure_filename

downloads_bp = Blueprint("downloads", __name__)

ALLOWED_EXT = {".exe", ".zip", ".msi", ".pdf"}
FIRMWARE_EXT = {".hex", ".uf2"}
MAX_SOFTWARE_BYTES = 10 * 1024 * 1024 * 1024  # 10 GB (Inno-Installer)
MAX_FIRMWARE_BYTES = 32 * 1024 * 1024  # 32 MB


def now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def software_dir() -> Path:
    from app import APP_DIR

    d = APP_DIR / "data" / "software"
    d.mkdir(parents=True, exist_ok=True)
    return d


def init_downloads(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS software_downloads (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            version TEXT NOT NULL DEFAULT '',
            stored_name TEXT NOT NULL,
            original_name TEXT NOT NULL DEFAULT '',
            file_size INTEGER NOT NULL DEFAULT 0,
            product_id INTEGER,
            active INTEGER NOT NULL DEFAULT 1,
            sort_order INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (product_id) REFERENCES products(id)
        );
        CREATE INDEX IF NOT EXISTS idx_software_downloads_active
            ON software_downloads(active, sort_order, id);
        """
    )
    cols = {r[1] for r in conn.execute("PRAGMA table_info(software_downloads)").fetchall()}
    if "category" not in cols:
        conn.execute(
            "ALTER TABLE software_downloads ADD COLUMN category TEXT NOT NULL DEFAULT 'software'"
        )
    if "firmware_slug" not in cols:
        conn.execute("ALTER TABLE software_downloads ADD COLUMN firmware_slug TEXT")
    if "file_sha256" not in cols:
        conn.execute("ALTER TABLE software_downloads ADD COLUMN file_sha256 TEXT")
    conn.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS idx_software_downloads_fw_slug
            ON software_downloads(firmware_slug)
            WHERE firmware_slug IS NOT NULL AND firmware_slug != ''
        """
    )


def _get_db():
    from app import get_db

    return get_db()


def _current_customer():
    from app import current_customer

    return current_customer()


def _admin_gate():
    if not session.get("admin_ok"):
        return redirect(url_for("admin_login", next=request.path))
    return None


def _require_customer():
    customer = _current_customer()
    if customer is None:
        flash("Downloads sind nur mit Kundenkonto.", "error")
        return None, redirect(url_for("konto_login", next=request.path))
    return customer, None


def _row_dict(row) -> dict:
    return dict(row) if row is not None else {}


def customer_owns_product(conn: sqlite3.Connection, customer_id: int, product_id: int) -> bool:
    if not product_id:
        return True
    row = conn.execute(
        """
        SELECT 1
        FROM orders o
        JOIN order_items oi ON oi.order_id = o.id
        WHERE o.customer_id = ?
          AND oi.product_id = ?
          AND o.payment_status = 'paid'
          AND COALESCE(o.status, '') NOT IN ('Storniert', 'Zahlung ausstehend')
        LIMIT 1
        """,
        (customer_id, product_id),
    ).fetchone()
    return row is not None


def customer_can_access(conn: sqlite3.Connection, customer_id: int, row: dict) -> bool:
    if not row or int(row.get("active") or 0) != 1:
        return False
    pid = row.get("product_id")
    if pid is None:
        return True
    try:
        return customer_owns_product(conn, customer_id, int(pid))
    except (TypeError, ValueError):
        return False


def firmware_dir() -> Path:
    from firmware_sync import firmware_storage_dir

    return firmware_storage_dir()


def list_for_customer(conn: sqlite3.Connection, customer_id: int) -> list[dict]:
    return _list_for_customer(conn, customer_id, category=None)


def list_for_customer_by_category(
    conn: sqlite3.Connection, customer_id: int, category: str
) -> list[dict]:
    return _list_for_customer(conn, customer_id, category=category)


def _list_for_customer(
    conn: sqlite3.Connection, customer_id: int, *, category: str | None
) -> list[dict]:
    if category:
        rows = conn.execute(
            """
            SELECT d.*, p.name AS product_name
            FROM software_downloads d
            LEFT JOIN products p ON p.id = d.product_id
            WHERE d.active = 1 AND COALESCE(d.category, 'software') = ?
            ORDER BY d.sort_order ASC, d.id DESC
            """,
            (category,),
        ).fetchall()
    else:
        rows = conn.execute(
            """
            SELECT d.*, p.name AS product_name
            FROM software_downloads d
            LEFT JOIN products p ON p.id = d.product_id
            WHERE d.active = 1
            ORDER BY d.sort_order ASC, d.id DESC
            """
        ).fetchall()
    out: list[dict] = []
    for row in rows:
        item = _row_dict(row)
        item["locked"] = not customer_can_access(conn, customer_id, item)
        if item.get("file_size"):
            fs = int(item["file_size"])
            if fs >= 1024 * 1024:
                item["size_mb"] = round(fs / (1024 * 1024), 1)
            else:
                item["size_kb"] = round(fs / 1024, 1)
        out.append(item)
    return out


def _file_path(item: dict) -> Path | None:
    stored_name = item.get("stored_name") or ""
    name = Path(stored_name).name
    if not name or name != stored_name:
        return None
    base = (
        firmware_dir()
        if (item.get("category") or "software") == "firmware"
        else software_dir()
    )
    path = base / name
    return path if path.is_file() else None


@downloads_bp.route("/konto/downloads")
def konto_downloads():
    customer, redir = _require_customer()
    if redir:
        return redir
    with _get_db() as conn:
        software_downloads = list_for_customer_by_category(conn, customer["id"], "software")
        firmware_downloads = list_for_customer_by_category(conn, customer["id"], "firmware")
    return render_template(
        "konto_downloads.html",
        customer=customer,
        software_downloads=software_downloads,
        firmware_downloads=firmware_downloads,
        downloads=software_downloads,
    )


@downloads_bp.route("/konto/downloads/<int:download_id>/file")
def konto_download_file(download_id: int):
    customer, redir = _require_customer()
    if redir:
        return redir
    with _get_db() as conn:
        row = conn.execute(
            "SELECT * FROM software_downloads WHERE id = ?",
            (download_id,),
        ).fetchone()
        if row is None:
            flash("Download nicht gefunden.", "error")
            return redirect(url_for("downloads.konto_downloads"))
        item = _row_dict(row)
        if not customer_can_access(conn, customer["id"], item):
            flash("Für diesen Download fehlt eine bezahlte Bestellung.", "error")
            return redirect(url_for("downloads.konto_downloads"))
    path = _file_path(item)
    if path is None:
        flash("Datei fehlt auf dem Server.", "error")
        return redirect(url_for("downloads.konto_downloads"))
    dl_name = (item.get("original_name") or path.name).strip() or path.name
    return send_file(
        path,
        as_attachment=True,
        download_name=dl_name,
        mimetype="application/octet-stream",
        max_age=0,
    )


@downloads_bp.route("/admin/downloads", methods=["GET", "POST"])
def admin_downloads():
    gate = _admin_gate()
    if gate:
        return gate

    if request.method == "POST":
        action = (request.form.get("action") or "upload").strip()
        if action == "sync_firmware":
            from firmware_sync import GITHUB_REPO, sync_firmware_from_github, sync_firmware_from_local

            with _get_db() as conn:
                try:
                    result = sync_firmware_from_github(conn)
                except Exception as exc:
                    try:
                        result = sync_firmware_from_local(conn)
                        flash(
                            f"GitHub ({GITHUB_REPO}) noch nicht erreichbar — "
                            f"lokal importiert: {len(result.get('synced') or [])} Panel(s). "
                            f"({exc})",
                            "success",
                        )
                    except Exception as exc2:
                        flash(f"Firmware-Sync fehlgeschlagen: {exc2}", "error")
                        return redirect(url_for("downloads.admin_downloads"))
                    else:
                        errs = result.get("errors") or []
                        if errs:
                            flash("Hinweise: " + "; ".join(errs[:3]), "error")
                        return redirect(url_for("downloads.admin_downloads"))
                synced = result.get("synced") or []
                errs = result.get("errors") or []
                msg = f"Firmware-Sync: {len(synced)} Panel(s) von GitHub."
                if errs:
                    msg += " Fehler: " + "; ".join(errs[:4])
                flash(msg, "success" if synced else "error")
            return redirect(url_for("downloads.admin_downloads"))

        if action == "delete":
            did = int(request.form.get("download_id") or 0)
            with _get_db() as conn:
                row = conn.execute(
                    "SELECT * FROM software_downloads WHERE id = ?",
                    (did,),
                ).fetchone()
                if row:
                    conn.execute("DELETE FROM software_downloads WHERE id = ?", (did,))
                    conn.commit()
                    p = _file_path(_row_dict(row))
                    if p:
                        try:
                            p.unlink()
                        except OSError:
                            pass
                    flash("Download gelöscht.", "success")
            return redirect(url_for("downloads.admin_downloads"))

        if action == "toggle":
            did = int(request.form.get("download_id") or 0)
            with _get_db() as conn:
                row = conn.execute(
                    "SELECT active FROM software_downloads WHERE id = ?",
                    (did,),
                ).fetchone()
                if row:
                    new_val = 0 if int(row["active"] or 0) else 1
                    conn.execute(
                        "UPDATE software_downloads SET active = ?, updated_at = ? WHERE id = ?",
                        (new_val, now_utc(), did),
                    )
                    conn.commit()
                    flash("Status aktualisiert.", "success")
            return redirect(url_for("downloads.admin_downloads"))

        # upload
        title = (request.form.get("title") or "").strip()
        description = (request.form.get("description") or "").strip()
        version = (request.form.get("version") or "").strip()
        product_raw = (request.form.get("product_id") or "").strip()
        product_id = int(product_raw) if product_raw.isdigit() else None
        sort_order = int((request.form.get("sort_order") or "0").strip() or "0")
        upload = request.files.get("file")
        if not title:
            flash("Bitte Titel angeben.", "error")
        elif not upload or not upload.filename:
            flash("Bitte eine Datei wählen (.exe / .zip / .msi).", "error")
        else:
            ext = Path(upload.filename).suffix.lower()
            if ext not in ALLOWED_EXT:
                flash("Nur .exe, .zip oder .msi erlaubt.", "error")
            else:
                upload.stream.seek(0, 2)
                size = upload.stream.tell()
                upload.stream.seek(0)
                if size <= 0:
                    flash("Datei ist leer.", "error")
                elif size > MAX_SOFTWARE_BYTES:
                    flash("Datei zu gross (max. 10 GB).", "error")
                else:
                    stem = secure_filename(Path(upload.filename).stem) or "setup"
                    stored = f"{stem}-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}{ext}"
                    dest = software_dir() / stored
                    upload.save(dest)
                    ts = now_utc()
                    with _get_db() as conn:
                        conn.execute(
                            """
                            INSERT INTO software_downloads (
                                title, description, version, stored_name, original_name,
                                file_size, product_id, active, sort_order,
                                category, created_at, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, 'software', ?, ?)
                            """,
                            (
                                title,
                                description,
                                version,
                                stored,
                                Path(upload.filename).name,
                                size,
                                product_id,
                                sort_order,
                                ts,
                                ts,
                            ),
                        )
                        conn.commit()
                    flash(f"«{title}» hochgeladen.", "success")
                    return redirect(url_for("downloads.admin_downloads"))

    with _get_db() as conn:
        rows = conn.execute(
            """
            SELECT d.*, p.name AS product_name
            FROM software_downloads d
            LEFT JOIN products p ON p.id = d.product_id
            ORDER BY d.sort_order ASC, d.id DESC
            """
        ).fetchall()
        products = conn.execute(
            "SELECT id, name FROM products ORDER BY name"
        ).fetchall()
    items = []
    software_items = []
    firmware_items = []
    for row in rows:
        item = _row_dict(row)
        if item.get("file_size"):
            fs = int(item["file_size"])
            if fs >= 1024 * 1024:
                item["size_mb"] = round(fs / (1024 * 1024), 1)
            else:
                item["size_kb"] = round(fs / 1024, 1)
        items.append(item)
        if (item.get("category") or "software") == "firmware":
            firmware_items.append(item)
        else:
            software_items.append(item)
    from firmware_sync import GITHUB_REPO

    return render_template(
        "admin_downloads.html",
        downloads=items,
        software_downloads=software_items,
        firmware_downloads=firmware_items,
        products=[dict(p) for p in products],
        max_gb=MAX_SOFTWARE_BYTES // (1024 * 1024 * 1024),
        firmware_github_repo=GITHUB_REPO,
    )
