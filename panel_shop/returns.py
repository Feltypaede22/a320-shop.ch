"""Kunden-Retouren-Anmeldungen — sichtbar im Admin."""
from __future__ import annotations

import re
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from werkzeug.utils import secure_filename

returns_bp = Blueprint("returns", __name__)

RETURN_STATUSES = ("pending", "seen", "awaiting_return", "resolved", "rejected")
RETURN_STATUS_DE = {
    "pending": "Neu / offen",
    "seen": "Gesehen",
    "awaiting_return": "Rücksendung erwartet",
    "resolved": "Erledigt",
    "rejected": "Abgelehnt",
}
OPEN_RETURN_STATUSES = frozenset({"pending", "seen", "awaiting_return"})
RETURN_REASONS = (
    ("defekt", "Defektes Teil"),
    ("falsch", "Falsch geliefert"),
    ("widerruf", "Widerruf / Rückgabe"),
    ("sonstiges", "Sonstiges"),
)
RETURN_ELIGIBLE_STATUSES = frozenset({"Versendet", "Retoure", "Verpackt"})
ALLOWED_PHOTO_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
MAX_RETURN_PHOTOS = 8
MIN_RETURN_PHOTOS = 1
MAX_PHOTO_BYTES = 8 * 1024 * 1024


def now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def returns_upload_dir() -> Path:
    from app import UPLOAD_DIR

    path = UPLOAD_DIR / "returns"
    path.mkdir(parents=True, exist_ok=True)
    return path


def init_returns(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS return_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id INTEGER NOT NULL,
            customer_id INTEGER,
            guest_email TEXT,
            reason TEXT NOT NULL,
            message TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending',
            admin_unread INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (order_id) REFERENCES orders(id)
        );
        CREATE TABLE IF NOT EXISTS return_request_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            request_id INTEGER NOT NULL,
            order_item_id INTEGER,
            product_id INTEGER NOT NULL,
            quantity INTEGER NOT NULL,
            name TEXT NOT NULL,
            FOREIGN KEY (request_id) REFERENCES return_requests(id)
        );
        CREATE TABLE IF NOT EXISTS return_request_photos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            request_id INTEGER NOT NULL,
            filename TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (request_id) REFERENCES return_requests(id)
        );
        CREATE INDEX IF NOT EXISTS idx_return_requests_order
            ON return_requests(order_id, created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_return_requests_status
            ON return_requests(status, admin_unread, updated_at DESC);
        CREATE INDEX IF NOT EXISTS idx_return_photos_request
            ON return_request_photos(request_id);
        """
    )
    cols = {r[1] for r in conn.execute("PRAGMA table_info(return_requests)").fetchall()}
    additions = {
        "pending_action": "TEXT",
        "pending_refund_chf": "REAL",
        "pending_stock_mode": "TEXT",
        "pending_note": "TEXT",
        "refund_released_at": "TEXT",
    }
    for name, col_type in additions.items():
        if name not in cols:
            conn.execute(f"ALTER TABLE return_requests ADD COLUMN {name} {col_type}")


def return_ref(request_id: int) -> str:
    return f"RET{int(request_id):06d}"


def status_label(status: str) -> str:
    return RETURN_STATUS_DE.get((status or "").strip().lower(), status or "—")


def _fmt_date_short(raw: str) -> str:
    text = (raw or "").replace(" UTC", "")[:10]
    if len(text) >= 10:
        try:
            dt = datetime.strptime(text, "%Y-%m-%d")
            return dt.strftime("%d.%m.")
        except ValueError:
            pass
    return text


def build_return_timeline(row: dict) -> dict:
    """Kunden-Timeline für Retouren-Fortschritt."""
    status = (row.get("status") or "pending").lower()
    steps_def = [
        ("pending", "Eingereicht"),
        ("seen", "Geprüft"),
        ("awaiting_return", "Ware senden"),
        ("received", "Angekommen"),
        ("resolved", "Erstattet"),
    ]
    order = ["pending", "seen", "awaiting_return", "resolved"]

    if status == "rejected":
        return {
            "steps": [
                {
                    "key": "rejected",
                    "label": "Abgelehnt",
                    "done": True,
                    "date": _fmt_date_short(row.get("updated_at")),
                }
            ],
            "next_hint": "Deine Retoure wurde abgelehnt. Bei Fragen kontaktiere uns über Support.",
        }

    idx = order.index(status) if status in order else 0
    received_done = status == "resolved" or bool(row.get("refund_released_at"))

    steps = []
    for key, label in steps_def:
        if key == "received":
            done = received_done
        elif key == "resolved":
            done = status == "resolved"
        elif key in order:
            done = order.index(key) <= idx
        else:
            done = False
        date = ""
        if done:
            if key == "pending":
                date = _fmt_date_short(row.get("created_at"))
            elif key in ("seen", "awaiting_return", "resolved", "received"):
                date = _fmt_date_short(row.get("updated_at"))
        steps.append({"key": key, "label": label, "done": done, "date": date})

    refund = float(row.get("pending_refund_chf") or 0)
    if status == "pending":
        hint = "Wir prüfen deine Anfrage — du erhältst eine E-Mail, sobald es Neuigkeiten gibt."
    elif status == "seen":
        hint = "Deine Anfrage wurde gesehen und wird bearbeitet."
    elif status == "awaiting_return":
        hint = (
            "<strong>Nächster Schritt:</strong> Bitte sende die Ware an SkyPanel (Adresse in der E-Mail)."
        )
        if refund > 0:
            hint += f" Erstattung vorgesehen: <strong>{refund:.2f} CHF</strong> nach Wareneingang."
    elif status == "resolved":
        hint = "Retoure abgeschlossen."
        if row.get("refund_released_at") and refund > 0:
            hint += f" Erstattung von {refund:.2f} CHF wurde ausgelöst."
    else:
        hint = ""

    return {"steps": steps, "next_hint": hint}


def _get_db():
    from app import get_db

    return get_db()


def count_admin_unread(conn: sqlite3.Connection) -> int:
    row = conn.execute(
        """
        SELECT COUNT(*) AS n FROM return_requests
        WHERE status IN ('pending', 'seen', 'awaiting_return') AND admin_unread = 1
        """
    ).fetchone()
    return int(row["n"] if row else 0)


def count_customer_returns(conn: sqlite3.Connection, customer_id: int, email: str) -> int:
    row = conn.execute(
        """
        SELECT COUNT(*) AS n FROM return_requests r
        WHERE (r.customer_id = ? OR lower(COALESCE(r.guest_email,'')) = lower(?))
          AND r.status IN ('pending', 'seen', 'awaiting_return')
        """,
        (int(customer_id), (email or "").strip()),
    ).fetchone()
    return int(row["n"] if row else 0)


def list_customer_returns(conn: sqlite3.Connection, customer_id: int, email: str) -> list[dict]:
    rows = conn.execute(
        """
        SELECT r.*, o.status AS order_status, o.ship_name
        FROM return_requests r
        JOIN orders o ON o.id = r.order_id
        WHERE r.customer_id = ? OR lower(COALESCE(r.guest_email,'')) = lower(?)
        ORDER BY r.created_at DESC
        LIMIT 100
        """,
        (int(customer_id), (email or "").strip()),
    ).fetchall()
    out: list[dict] = []
    from delivery_note import order_number as fmt_order_number

    for row in rows:
        d = dict(row)
        d["ref"] = return_ref(int(row["id"]))
        d["order_number"] = fmt_order_number(int(row["order_id"]))
        d["return_items"] = _items_for_request(conn, int(row["id"]))
        d["photos"] = _photos_for_request(conn, int(row["id"]))
        d["timeline"] = build_return_timeline(d)
        out.append(d)
    return out


def _current_customer():
    from app import current_customer

    return current_customer()


def _normalize_scan_code(raw: str) -> str:
    return re.sub(r"\s+", "", (raw or "")).upper()


def lookup_order_for_return(code: str) -> tuple[dict | None, str]:
    """Lieferschein-Scan: Kundennummer + Auftragsnummer (job_barcode)."""
    from app import get_order, parse_order_barcode
    from delivery_note import job_barcode, order_number

    clean = _normalize_scan_code(code)
    if not clean:
        return None, "Bitte den Code vom Lieferschein scannen oder eingeben."

    oid = parse_order_barcode(clean)
    if oid is None:
        return None, "Code nicht erkannt. Barcode auf dem Lieferschein scannen (Kunde + Auftrag)."

    order = get_order(int(oid))
    if order is None:
        return None, f"Auftrag {order_number(int(oid))} nicht gefunden."

    expected = job_barcode(order.get("customer_id"), int(oid)).upper()
    anr = (order.get("order_number") or order_number(int(oid))).upper()
    if clean.startswith("K") and clean != expected:
        return None, "Lieferschein-Code stimmt nicht — bitte den Barcode auf dem Lieferschein scannen."
    if not clean.startswith("K") and clean not in {expected, anr}:
        return None, "Code passt nicht zu dieser Bestellung."

    status = (order.get("status") or "").strip()
    if status not in RETURN_ELIGIBLE_STATUSES:
        return None, (
            f"Retoure für Status «{status}» noch nicht möglich "
            f"(erst nach Versand: {', '.join(sorted(RETURN_ELIGIBLE_STATUSES))})."
        )

    with _get_db() as conn:
        if not customer_may_request_return(order, conn):
            return None, "Für diese Bestellung liegt bereits eine offene Retoure vor."

    return order, ""


def _collect_return_lines(conn, order_id: int) -> tuple[list[tuple[int, int, int, str]], str | None]:
    from app import get_order_line_items

    items = get_order_line_items(conn, order_id)
    lines: list[tuple[int, int, int, str]] = []
    for item in items:
        iid = int(item.get("id") or 0)
        max_q = int(item.get("quantity") or 0)
        rq = request.form.get(f"return_qty_{iid}", type=int)
        if rq is None or rq <= 0:
            continue
        lines.append(
            (
                iid,
                int(item["product_id"]),
                min(rq, max_q),
                str(item.get("name") or ""),
            )
        )
    if not lines:
        return [], "Bitte mindestens ein Produkt mit Menge angeben."
    return lines, None


def _collect_return_photos() -> tuple[list[tuple[str, bytes]], str | None]:
    """Liest Pflicht-Fotos aus dem Upload (mind. 1)."""
    files = request.files.getlist("return_photos")
    photos: list[tuple[str, bytes]] = []
    for upload in files:
        if not upload or not upload.filename:
            continue
        ext = Path(upload.filename).suffix.lower()
        if ext not in ALLOWED_PHOTO_EXT:
            return [], f"Nur Bilder erlaubt ({', '.join(sorted(ALLOWED_PHOTO_EXT))})."
        data = upload.read()
        if not data:
            continue
        if len(data) > MAX_PHOTO_BYTES:
            return [], "Jedes Foto darf max. 8 MB gross sein."
        safe = secure_filename(Path(upload.filename).stem) or "foto"
        photos.append((f"{safe}{ext}", data))
    if len(photos) < MIN_RETURN_PHOTOS:
        return [], "Bitte mindestens 1 Foto vom Defekt / der Ware hochladen — ohne Foto keine Retoure."
    if len(photos) > MAX_RETURN_PHOTOS:
        return [], f"Maximal {MAX_RETURN_PHOTOS} Fotos erlaubt."
    return photos, None


def _save_return_photos(conn: sqlite3.Connection, request_id: int, photos: list[tuple[str, bytes]]) -> None:
    folder = returns_upload_dir()
    stamp = now_utc()
    for idx, (orig_name, data) in enumerate(photos, start=1):
        ext = Path(orig_name).suffix.lower() or ".jpg"
        filename = f"ret{int(request_id):06d}_{idx}_{uuid.uuid4().hex[:8]}{ext}"
        (folder / filename).write_bytes(data)
        conn.execute(
            """
            INSERT INTO return_request_photos (request_id, filename, created_at)
            VALUES (?, ?, ?)
            """,
            (int(request_id), filename, stamp),
        )


def _submit_return_for_order(order: dict) -> tuple[int | None, str | None]:
    reason = (request.form.get("return_reason") or "").strip()
    message = (request.form.get("return_message") or "").strip()
    valid_reasons = {k for k, _ in RETURN_REASONS}
    if reason not in valid_reasons:
        return None, "Bitte einen Grund wählen."
    if len(message) < 10:
        return None, "Bitte kurz beschreiben, was das Problem ist (mind. 10 Zeichen)."

    photos, photo_err = _collect_return_photos()
    if photo_err:
        return None, photo_err

    order_id = int(order["id"])
    with _get_db() as conn:
        if not customer_may_request_return(order, conn):
            return None, "Retoure für diese Bestellung gerade nicht möglich."
        lines, err = _collect_return_lines(conn, order_id)
        if err:
            return None, err
        rid = create_return_request(conn, order, reason, message, lines)
        _save_return_photos(conn, rid, photos)
        conn.commit()
    session.pop("return_scan_order_id", None)
    return rid, None


def _admin_required():
    if not session.get("admin_ok"):
        return redirect(url_for("admin_login", next=request.path))
    return None


def _items_for_request(conn, request_id: int) -> list:
    return conn.execute(
        """
        SELECT * FROM return_request_items
        WHERE request_id = ? ORDER BY id
        """,
        (request_id,),
    ).fetchall()


def _photos_for_request(conn, request_id: int) -> list[dict]:
    rows = conn.execute(
        """
        SELECT id, filename, created_at FROM return_request_photos
        WHERE request_id = ? ORDER BY id
        """,
        (request_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def get_open_request_for_order(conn, order_id: int):
    placeholders = ",".join("?" * len(OPEN_RETURN_STATUSES))
    return conn.execute(
        f"""
        SELECT * FROM return_requests
        WHERE order_id = ? AND status IN ({placeholders})
        ORDER BY id DESC LIMIT 1
        """,
        (order_id, *sorted(OPEN_RETURN_STATUSES)),
    ).fetchone()


def resolve_open_returns_for_order(conn: sqlite3.Connection, order_id: int) -> int:
    """Kunden-Retoure als erledigt markieren (ohne Erstattung)."""
    cur = conn.execute(
        """
        UPDATE return_requests
        SET status = 'resolved', admin_unread = 0, updated_at = ?
        WHERE order_id = ? AND status IN ('pending', 'seen', 'awaiting_return')
        """,
        (now_utc(), int(order_id)),
    )
    return int(cur.rowcount or 0)


def mark_awaiting_return(
    conn: sqlite3.Connection,
    order_id: int,
    *,
    action: str,
    refund_chf: float,
    stock_mode: str,
    note: str = "",
) -> int:
    """Erstattung freigeben, aber erst nach Rücksendung auslösen."""
    cur = conn.execute(
        """
        UPDATE return_requests
        SET status = 'awaiting_return',
            admin_unread = 0,
            pending_action = ?,
            pending_refund_chf = ?,
            pending_stock_mode = ?,
            pending_note = ?,
            updated_at = ?
        WHERE order_id = ? AND status IN ('pending', 'seen', 'awaiting_return')
        """,
        (
            action,
            float(refund_chf),
            stock_mode,
            (note or "").strip() or None,
            now_utc(),
            int(order_id),
        ),
    )
    return int(cur.rowcount or 0)


def customer_may_request_return(order: dict, conn: sqlite3.Connection | None = None) -> bool:
    if (order.get("status") or "") not in RETURN_ELIGIBLE_STATUSES:
        return False
    if conn is None:
        with _get_db() as db:
            return get_open_request_for_order(db, int(order["id"])) is None
    return get_open_request_for_order(conn, int(order["id"])) is None


def create_return_request(
    conn: sqlite3.Connection,
    order: dict,
    reason: str,
    message: str,
    lines: list[tuple[int, int, int, str]],
) -> int:
    stamp = now_utc()
    cur = conn.execute(
        """
        INSERT INTO return_requests (
            order_id, customer_id, guest_email, reason, message,
            status, admin_unread, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, 'pending', 1, ?, ?)
        """,
        (
            int(order["id"]),
            order.get("customer_id"),
            (order.get("guest_email") or order.get("customer_email") or "").strip() or None,
            reason,
            (message or "").strip(),
            stamp,
            stamp,
        ),
    )
    rid = int(cur.lastrowid)
    for order_item_id, product_id, qty, name in lines:
        conn.execute(
            """
            INSERT INTO return_request_items (
                request_id, order_item_id, product_id, quantity, name
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (rid, order_item_id or None, product_id, qty, name),
        )
    return rid


@returns_bp.route("/bestellung/<int:order_id>/retoure", methods=["POST"])
def customer_return_request(order_id: int):
    from app import (
        customer_may_see_order,
        get_order,
        remember_guest_order,
    )

    order = get_order(order_id)
    if order is None:
        flash("Bestellung nicht gefunden.", "error")
        return redirect(url_for("index"))
    remember_guest_order(order_id)
    if not customer_may_see_order(order):
        flash("Kein Zugriff auf diese Bestellung.", "error")
        return redirect(url_for("index"))

    rid, err = _submit_return_for_order(order)
    if err:
        flash(err, "error")
        return redirect(url_for("bestellung", order_id=order_id))

    flash(
        f"Retoure {return_ref(rid)} eingereicht — wir melden uns per E-Mail.",
        "success",
    )
    if session.get("customer_id"):
        return redirect(url_for("returns.konto_returns"))
    return redirect(url_for("bestellung", order_id=order_id))


def _render_konto_returns(draft_order=None, scan_code: str = ""):
    from warehouse import barcode_svg

    customer = _current_customer()
    requests: list[dict] = []
    if customer:
        with _get_db() as conn:
            requests = list_customer_returns(
                conn, int(customer["id"]), customer["email"] or ""
            )
    return render_template(
        "konto_retouren.html",
        requests=requests,
        draft_order=draft_order,
        scan_code=scan_code,
        status_labels=RETURN_STATUS_DE,
        return_reasons=dict(RETURN_REASONS),
        barcode_svg=barcode_svg,
    )


@returns_bp.route("/konto/retouren", methods=["GET"])
@returns_bp.route("/retouren", methods=["GET"])
def konto_returns():
    draft_order = None
    scan_code = (request.args.get("code") or "").strip()
    draft_id = session.get("return_scan_order_id")
    if draft_id:
        from app import get_order

        draft_order = get_order(int(draft_id))
        if draft_order is None:
            session.pop("return_scan_order_id", None)
    elif scan_code:
        order, err = lookup_order_for_return(scan_code)
        if order:
            session["return_scan_order_id"] = int(order["id"])
            draft_order = order
        elif err:
            flash(err, "error")
    return _render_konto_returns(draft_order=draft_order, scan_code=scan_code)


@returns_bp.route("/konto/retouren/scan", methods=["POST"])
@returns_bp.route("/retouren/scan", methods=["POST"])
def konto_returns_scan():
    code = (request.form.get("scan_code") or request.form.get("code") or "").strip()
    order, err = lookup_order_for_return(code)
    if order is None:
        flash(err or "Code ungültig.", "error")
        return redirect(url_for("returns.konto_returns"))
    session["return_scan_order_id"] = int(order["id"])
    from app import remember_guest_order

    remember_guest_order(int(order["id"]))
    return redirect(url_for("returns.konto_returns"))


@returns_bp.route("/konto/retouren/anlegen", methods=["POST"])
@returns_bp.route("/retouren/anlegen", methods=["POST"])
def konto_returns_submit():
    from app import get_order, remember_guest_order

    try:
        order_id = int(request.form.get("order_id") or 0)
    except (TypeError, ValueError):
        order_id = 0
    if order_id <= 0:
        flash("Bestellung fehlt.", "error")
        return redirect(url_for("returns.konto_returns"))

    allowed = int(session.get("return_scan_order_id") or 0) == order_id
    order = get_order(order_id)
    if order is None:
        flash("Bestellung nicht gefunden.", "error")
        return redirect(url_for("returns.konto_returns"))

    if not allowed:
        from app import customer_may_see_order

        if not customer_may_see_order(order):
            flash("Bitte zuerst den Lieferschein scannen.", "error")
            return redirect(url_for("returns.konto_returns"))

    remember_guest_order(order_id)
    rid, err = _submit_return_for_order(order)
    if err:
        flash(err, "error")
        return redirect(url_for("returns.konto_returns"))

    flash(
        f"Retoure {return_ref(rid)} eingereicht — wir melden uns per E-Mail.",
        "success",
    )
    return redirect(url_for("returns.konto_returns"))


@returns_bp.route("/admin/retouren/bestellung/<int:order_id>")
def admin_return_process(order_id: int):
    """Retoure bearbeiten — getrennt von «Heute fertigen»."""
    redir = _admin_required()
    if redir:
        return redir
    from app import (
        RETOURE_ACTIONS,
        RETOURE_REASONS,
        _order_refunded_chf,
        _order_total_chf,
        get_order,
    )
    from payments import paypal_ready

    order = get_order(order_id)
    if order is None:
        flash("Bestellung nicht gefunden.", "error")
        return redirect(url_for("returns.admin_returns"))
    if (order.get("status") or "") in ("Storniert", "Zahlung ausstehend"):
        flash("Retoure für diese Bestellung nicht möglich.", "error")
        return redirect(url_for("returns.admin_returns"))

    with _get_db() as conn:
        order_total = _order_total_chf(conn, order_id)
    refunded = _order_refunded_chf(order)
    refundable = max(order_total - refunded, 0.0)
    can_refund = (
        (order.get("payment_status") or "") in ("paid", "partial_refund")
        and bool((order.get("payment_capture") or "").strip())
    )

    pending_return = None
    return_qty_by_item: dict[int, int] = {}
    with _get_db() as conn:
        row = get_open_request_for_order(conn, order_id)
        if row:
            pending_return = dict(row)
            pending_return["return_items"] = _items_for_request(conn, int(row["id"]))
            pending_return["photos"] = _photos_for_request(conn, int(row["id"]))
            pending_return["ref"] = return_ref(int(row["id"]))
            pending_return["reason_label"] = dict(RETURN_REASONS).get(
                pending_return.get("reason"), pending_return.get("reason")
            )
            for ri in pending_return["return_items"]:
                oid = ri["order_item_id"]
                if oid:
                    return_qty_by_item[int(oid)] = int(ri["quantity"])

    return render_template(
        "admin_return_process.html",
        order=order,
        pending_return=pending_return,
        return_qty_by_item=return_qty_by_item,
        retoure_reasons=RETOURE_REASONS,
        retoure_actions=RETOURE_ACTIONS,
        return_reasons=dict(RETURN_REASONS),
        status_labels=RETURN_STATUS_DE,
        paypal_ready=paypal_ready(),
        order_total=order_total,
        refunded_chf=refunded,
        refundable_chf=refundable,
        can_refund=can_refund,
        line_unit_prices={
            int(i["id"]): float(i.get("unit_price_chf") or 0) for i in (order.get("lines") or [])
        },
        line_order_qty={
            int(i["id"]): int(i.get("quantity") or 0) for i in (order.get("lines") or [])
        },
    )


@returns_bp.route("/admin/retouren/<int:request_id>/erstattung", methods=["POST"])
def admin_return_release_refund(request_id: int):
    """Ware unterwegs / angekommen — jetzt PayPal-Erstattung auslösen."""
    redir = _admin_required()
    if redir:
        return redir
    from app import (
        LEGAL,
        RefundOutcome,
        get_order,
        notify_customer,
        refund_if_paid,
        restock_product_qty,
        utc_stamp,
    )

    with _get_db() as conn:
        row = conn.execute(
            "SELECT * FROM return_requests WHERE id = ?", (request_id,)
        ).fetchone()
        if row is None:
            flash("Retoure nicht gefunden.", "error")
            return redirect(url_for("returns.admin_returns"))
        if (row["status"] or "") != "awaiting_return":
            flash("Keine freigegebene Erstattung wartend — zuerst Retoure mit Geld zurück speichern.", "error")
            return redirect(url_for("returns.admin_return_process", order_id=int(row["order_id"])))

        order_id = int(row["order_id"])
        refund_chf = float(row["pending_refund_chf"] or 0)
        stock_mode = (row["pending_stock_mode"] or "ausschuss").strip()
        items = _items_for_request(conn, request_id)

    order = get_order(order_id)
    if order is None:
        flash("Bestellung nicht gefunden.", "error")
        return redirect(url_for("returns.admin_returns"))

    refund_outcome = RefundOutcome(False, "")
    if refund_chf > 0:
        refund_outcome = refund_if_paid(order, refund_chf)

    with _get_db() as conn:
        if stock_mode == "restock":
            for item in items:
                restock_product_qty(conn, int(item["product_id"]), int(item["quantity"]))
        stamp = utc_stamp()
        old_notes = (order.get("notes") or "").strip()
        entry = f"[Erstattung {stamp}] Ware unterwegs/angekommen — "
        if refund_outcome.ok:
            entry += (
                f"PayPal {refund_outcome.amount_chf:.2f} CHF "
                f"(Ref {refund_outcome.refund_id or '—'})."
            )
        else:
            entry += f"fehlgeschlagen: {refund_outcome.code or 'unbekannt'}."
        new_notes = f"{old_notes}\n{entry}".strip() if old_notes else entry
        conn.execute(
            "UPDATE orders SET notes = ? WHERE id = ?",
            (new_notes, order_id),
        )
        conn.execute(
            """
            UPDATE return_requests
            SET status = 'resolved', admin_unread = 0,
                refund_released_at = ?, updated_at = ?
            WHERE id = ?
            """,
            (now_utc(), now_utc(), request_id),
        )
        conn.commit()

    if refund_outcome.ok:
        detail = (
            f"Deine Rücksendung ist unterwegs / eingegangen. "
            f"Erstattung {refund_outcome.amount_chf:.2f} CHF wurde an PayPal ausgelöst "
            f"(Gutschrift in 3–5 Werktagen)."
        )
        notify_customer(
            order_id,
            "return",
            return_detail=detail,
            order=get_order(order_id),
            seller=LEGAL,
        )
        flash(
            f"PayPal-Erstattung ausgelöst: {refund_outcome.amount_chf:.2f} CHF.",
            "success",
        )
    else:
        flash(f"Erstattung fehlgeschlagen: {refund_outcome.code}", "error")

    return redirect(url_for("returns.admin_returns"))


@returns_bp.route("/admin/retouren")
def admin_returns():
    redir = _admin_required()
    if redir:
        return redir
    status = (request.args.get("status") or "").strip().lower()
    with _get_db() as conn:
        sql = """
            SELECT r.*, o.ship_name, o.status AS order_status,
                   c.email AS customer_email, c.name AS customer_name
            FROM return_requests r
            JOIN orders o ON o.id = r.order_id
            LEFT JOIN customers c ON c.id = r.customer_id
        """
        params: list = []
        if status in RETURN_STATUSES:
            sql += " WHERE r.status = ?"
            params.append(status)
        sql += " ORDER BY r.admin_unread DESC, r.created_at DESC LIMIT 200"
        rows = conn.execute(sql, params).fetchall()
        requests = []
        for row in rows:
            d = dict(row)
            d["ref"] = return_ref(int(row["id"]))
            d["return_items"] = _items_for_request(conn, int(row["id"]))
            d["photos"] = _photos_for_request(conn, int(row["id"]))
            from delivery_note import order_number as fmt_order_number

            d["order_number"] = fmt_order_number(int(row["order_id"]))
            requests.append(d)
        unread = count_admin_unread(conn)
    return render_template(
        "admin_retouren.html",
        requests=requests,
        unread=unread,
        statuses=RETURN_STATUSES,
        status_labels=RETURN_STATUS_DE,
        filter_status=status,
        return_reasons=dict(RETURN_REASONS),
    )


@returns_bp.route("/admin/retouren/<int:request_id>/status", methods=["POST"])
def admin_return_status(request_id: int):
    redir = _admin_required()
    if redir:
        return redir
    status = (request.form.get("status") or "").strip().lower()
    if status not in RETURN_STATUSES:
        flash("Ungültiger Status.", "error")
        return redirect(url_for("returns.admin_returns"))
    with _get_db() as conn:
        conn.execute(
            """
            UPDATE return_requests
            SET status = ?, admin_unread = 0, updated_at = ?
            WHERE id = ?
            """,
            (status, now_utc(), request_id),
        )
        conn.commit()
    flash("Retoure aktualisiert.", "success")
    nxt = (request.form.get("next") or "").strip()
    if nxt.startswith("/admin"):
        return redirect(nxt)
    return redirect(url_for("returns.admin_returns"))


@returns_bp.route("/admin/retouren/<int:request_id>/seen", methods=["POST"])
def admin_return_seen(request_id: int):
    redir = _admin_required()
    if redir:
        return redir
    with _get_db() as conn:
        conn.execute(
            """
            UPDATE return_requests
            SET admin_unread = 0, status = CASE WHEN status = 'pending' THEN 'seen' ELSE status END,
                updated_at = ?
            WHERE id = ?
            """,
            (now_utc(), request_id),
        )
        conn.commit()
    nxt = (request.form.get("next") or "").strip()
    if nxt.startswith("/admin"):
        return redirect(nxt)
    return redirect(url_for("returns.admin_returns"))
