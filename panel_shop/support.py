"""Kunden-Support (Tickets) — nur für registrierte Konten; Admin-Antworten."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

from flask import (
    Blueprint,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

support_bp = Blueprint("support", __name__)

STATUSES = ("open", "answered", "closed")
STATUS_LABEL_DE = {
    "open": "Offen",
    "answered": "Beantwortet",
    "closed": "Geschlossen",
}


def now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def init_support(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS support_tickets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            customer_id INTEGER NOT NULL,
            subject TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open',
            admin_unread INTEGER NOT NULL DEFAULT 1,
            customer_unread INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (customer_id) REFERENCES customers(id)
        );
        CREATE TABLE IF NOT EXISTS support_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ticket_id INTEGER NOT NULL,
            sender TEXT NOT NULL,
            body TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (ticket_id) REFERENCES support_tickets(id)
        );
        CREATE INDEX IF NOT EXISTS idx_support_tickets_customer
            ON support_tickets(customer_id, updated_at DESC);
        CREATE INDEX IF NOT EXISTS idx_support_tickets_status
            ON support_tickets(status, updated_at DESC);
        CREATE INDEX IF NOT EXISTS idx_support_messages_ticket
            ON support_messages(ticket_id, id);
        """
    )


def ticket_ref(ticket_id: int) -> str:
    return f"SUP{int(ticket_id):06d}"


def status_label(status: str) -> str:
    return STATUS_LABEL_DE.get((status or "").strip().lower(), status or "—")


def _get_db():
    from app import get_db

    return get_db()


def _current_customer():
    from app import current_customer

    return current_customer()


def _admin_required():
    if not session.get("admin_ok"):
        return redirect(url_for("admin_login", next=request.path))
    return None


def _require_customer():
    customer = _current_customer()
    if customer is None:
        flash("Support ist nur für registrierte Kunden.", "error")
        return None, redirect(url_for("konto_login", next=request.path))
    return customer, None


def count_admin_open(conn: sqlite3.Connection) -> int:
    row = conn.execute(
        """
        SELECT COUNT(*) AS n FROM support_tickets
        WHERE status != 'closed' AND admin_unread = 1
        """
    ).fetchone()
    return int(row["n"] if row else 0)


def count_customer_unread(conn: sqlite3.Connection, customer_id: int) -> int:
    row = conn.execute(
        """
        SELECT COUNT(*) AS n FROM support_tickets
        WHERE customer_id = ? AND customer_unread = 1 AND status != 'closed'
        """,
        (customer_id,),
    ).fetchone()
    return int(row["n"] if row else 0)


def _ticket_for_customer(conn, ticket_id: int, customer_id: int):
    return conn.execute(
        """
        SELECT t.*, c.name AS customer_name, c.email AS customer_email
        FROM support_tickets t
        JOIN customers c ON c.id = t.customer_id
        WHERE t.id = ? AND t.customer_id = ?
        """,
        (ticket_id, customer_id),
    ).fetchone()


def _ticket_admin(conn, ticket_id: int):
    return conn.execute(
        """
        SELECT t.*, c.name AS customer_name, c.email AS customer_email
        FROM support_tickets t
        JOIN customers c ON c.id = t.customer_id
        WHERE t.id = ?
        """,
        (ticket_id,),
    ).fetchone()


def _messages(conn, ticket_id: int):
    return conn.execute(
        """
        SELECT * FROM support_messages
        WHERE ticket_id = ?
        ORDER BY id ASC
        """,
        (ticket_id,),
    ).fetchall()


def _notify_shop(ticket_id: int, subject: str, customer_name: str, body: str) -> None:
    try:
        from app import LEGAL
        from mailer import send_html_mail

        to_addr = (LEGAL.get("email") or "").strip()
        if not to_addr:
            return
        ref = ticket_ref(ticket_id)
        text = (
            f"Neues Support-Ticket {ref}\n"
            f"Kunde: {customer_name}\n"
            f"Betreff: {subject}\n\n"
            f"{body}\n\n"
            f"Admin: https://a320-shop.ch/admin/support/{ticket_id}\n"
        )
        html = f"<pre>{text}</pre>"
        send_html_mail(to_addr, f"[Support] {ref}: {subject}", text, html)
    except Exception:
        pass


def _notify_customer(email: str, ticket_id: int, subject: str, body: str) -> None:
    try:
        from mailer import send_html_mail

        if not (email or "").strip():
            return
        ref = ticket_ref(ticket_id)
        text = (
            f"Antwort zu deinem Support-Ticket {ref}\n"
            f"Betreff: {subject}\n\n"
            f"{body}\n\n"
            f"Öffnen: https://a320-shop.ch/konto/support/{ticket_id}\n"
        )
        html = f"<pre>{text}</pre>"
        send_html_mail(email.strip(), f"Support {ref}: {subject}", text, html)
    except Exception:
        pass


# ——— Kunde ———


@support_bp.route("/konto/support")
def konto_support():
    customer, deny = _require_customer()
    if deny:
        return deny
    with _get_db() as conn:
        tickets = conn.execute(
            """
            SELECT * FROM support_tickets
            WHERE customer_id = ?
            ORDER BY updated_at DESC, id DESC
            """,
            (customer["id"],),
        ).fetchall()
    return render_template(
        "konto_support.html",
        customer=customer,
        tickets=tickets,
        ticket_ref=ticket_ref,
        status_label=status_label,
    )


@support_bp.route("/konto/support/neu", methods=["GET", "POST"])
def konto_support_new():
    customer, deny = _require_customer()
    if deny:
        return deny
    if request.method == "POST":
        subject = (request.form.get("subject") or "").strip()[:120]
        body = (request.form.get("body") or "").strip()[:5000]
        if not subject or not body:
            flash("Bitte Betreff und Nachricht ausfüllen.", "error")
            return render_template("konto_support_neu.html", customer=customer)
        created = now_utc()
        with _get_db() as conn:
            cur = conn.execute(
                """
                INSERT INTO support_tickets (
                    customer_id, subject, status, admin_unread, customer_unread,
                    created_at, updated_at
                ) VALUES (?, ?, 'open', 1, 0, ?, ?)
                """,
                (customer["id"], subject, created, created),
            )
            ticket_id = int(cur.lastrowid)
            conn.execute(
                """
                INSERT INTO support_messages (ticket_id, sender, body, created_at)
                VALUES (?, 'customer', ?, ?)
                """,
                (ticket_id, body, created),
            )
            conn.commit()
        _notify_shop(ticket_id, subject, customer["name"], body)
        flash(f"Ticket {ticket_ref(ticket_id)} wurde eröffnet.", "success")
        return redirect(url_for("support.konto_support_ticket", ticket_id=ticket_id))
    return render_template("konto_support_neu.html", customer=customer)


@support_bp.route("/konto/support/<int:ticket_id>", methods=["GET", "POST"])
def konto_support_ticket(ticket_id: int):
    customer, deny = _require_customer()
    if deny:
        return deny
    with _get_db() as conn:
        ticket = _ticket_for_customer(conn, ticket_id, customer["id"])
        if ticket is None:
            flash("Ticket nicht gefunden.", "error")
            return redirect(url_for("support.konto_support"))
        if request.method == "POST":
            action = (request.form.get("action") or "reply").strip()
            if action == "close":
                conn.execute(
                    """
                    UPDATE support_tickets
                    SET status = 'closed', updated_at = ?, customer_unread = 0
                    WHERE id = ?
                    """,
                    (now_utc(), ticket_id),
                )
                conn.commit()
                flash("Ticket geschlossen.", "success")
                return redirect(url_for("support.konto_support_ticket", ticket_id=ticket_id))
            body = (request.form.get("body") or "").strip()[:5000]
            if ticket["status"] == "closed":
                flash("Geschlossene Tickets können nicht mehr beantwortet werden.", "error")
                return redirect(url_for("support.konto_support_ticket", ticket_id=ticket_id))
            if not body:
                flash("Bitte eine Nachricht eingeben.", "error")
                return redirect(url_for("support.konto_support_ticket", ticket_id=ticket_id))
            created = now_utc()
            conn.execute(
                """
                INSERT INTO support_messages (ticket_id, sender, body, created_at)
                VALUES (?, 'customer', ?, ?)
                """,
                (ticket_id, body, created),
            )
            conn.execute(
                """
                UPDATE support_tickets
                SET status = 'open', admin_unread = 1, customer_unread = 0, updated_at = ?
                WHERE id = ?
                """,
                (created, ticket_id),
            )
            conn.commit()
            _notify_shop(ticket_id, ticket["subject"], customer["name"], body)
            flash("Nachricht gesendet.", "success")
            return redirect(url_for("support.konto_support_ticket", ticket_id=ticket_id))
        conn.execute(
            "UPDATE support_tickets SET customer_unread = 0 WHERE id = ?",
            (ticket_id,),
        )
        conn.commit()
        messages = _messages(conn, ticket_id)
        ticket = _ticket_for_customer(conn, ticket_id, customer["id"])
    return render_template(
        "konto_support_ticket.html",
        customer=customer,
        ticket=ticket,
        messages=messages,
        ticket_ref=ticket_ref,
        status_label=status_label,
    )


# ——— Admin ———


@support_bp.route("/admin/support")
def admin_support():
    deny = _admin_required()
    if deny:
        return deny
    status = (request.args.get("status") or "open").strip().lower()
    with _get_db() as conn:
        if status == "all":
            tickets = conn.execute(
                """
                SELECT t.*, c.name AS customer_name, c.email AS customer_email
                FROM support_tickets t
                JOIN customers c ON c.id = t.customer_id
                ORDER BY t.admin_unread DESC, t.updated_at DESC, t.id DESC
                LIMIT 200
                """
            ).fetchall()
        elif status == "closed":
            tickets = conn.execute(
                """
                SELECT t.*, c.name AS customer_name, c.email AS customer_email
                FROM support_tickets t
                JOIN customers c ON c.id = t.customer_id
                WHERE t.status = 'closed'
                ORDER BY t.updated_at DESC, t.id DESC
                LIMIT 200
                """
            ).fetchall()
        else:
            tickets = conn.execute(
                """
                SELECT t.*, c.name AS customer_name, c.email AS customer_email
                FROM support_tickets t
                JOIN customers c ON c.id = t.customer_id
                WHERE t.status != 'closed'
                ORDER BY t.admin_unread DESC, t.updated_at DESC, t.id DESC
                LIMIT 200
                """
            ).fetchall()
        open_n = conn.execute(
            "SELECT COUNT(*) AS n FROM support_tickets WHERE status != 'closed'"
        ).fetchone()["n"]
        unread_n = count_admin_open(conn)
    return render_template(
        "admin_support.html",
        tickets=tickets,
        filter_status=status,
        open_n=open_n,
        unread_n=unread_n,
        ticket_ref=ticket_ref,
        status_label=status_label,
    )


@support_bp.route("/admin/support/<int:ticket_id>", methods=["GET", "POST"])
def admin_support_ticket(ticket_id: int):
    deny = _admin_required()
    if deny:
        return deny
    with _get_db() as conn:
        ticket = _ticket_admin(conn, ticket_id)
        if ticket is None:
            flash("Ticket nicht gefunden.", "error")
            return redirect(url_for("support.admin_support"))
        if request.method == "POST":
            action = (request.form.get("action") or "reply").strip()
            if action == "close":
                conn.execute(
                    """
                    UPDATE support_tickets
                    SET status = 'closed', admin_unread = 0, updated_at = ?
                    WHERE id = ?
                    """,
                    (now_utc(), ticket_id),
                )
                conn.commit()
                flash("Ticket geschlossen.", "success")
                return redirect(url_for("support.admin_support_ticket", ticket_id=ticket_id))
            if action == "reopen":
                conn.execute(
                    """
                    UPDATE support_tickets
                    SET status = 'open', updated_at = ?
                    WHERE id = ?
                    """,
                    (now_utc(), ticket_id),
                )
                conn.commit()
                flash("Ticket wieder geöffnet.", "success")
                return redirect(url_for("support.admin_support_ticket", ticket_id=ticket_id))
            body = (request.form.get("body") or "").strip()[:5000]
            if not body:
                flash("Bitte eine Antwort eingeben.", "error")
                return redirect(url_for("support.admin_support_ticket", ticket_id=ticket_id))
            created = now_utc()
            conn.execute(
                """
                INSERT INTO support_messages (ticket_id, sender, body, created_at)
                VALUES (?, 'admin', ?, ?)
                """,
                (ticket_id, body, created),
            )
            conn.execute(
                """
                UPDATE support_tickets
                SET status = 'answered', admin_unread = 0, customer_unread = 1, updated_at = ?
                WHERE id = ?
                """,
                (created, ticket_id),
            )
            conn.commit()
            _notify_customer(ticket["customer_email"], ticket_id, ticket["subject"], body)
            flash("Antwort gesendet.", "success")
            return redirect(url_for("support.admin_support_ticket", ticket_id=ticket_id))
        conn.execute(
            "UPDATE support_tickets SET admin_unread = 0 WHERE id = ?",
            (ticket_id,),
        )
        conn.commit()
        messages = _messages(conn, ticket_id)
        ticket = _ticket_admin(conn, ticket_id)
    return render_template(
        "admin_support_ticket.html",
        ticket=ticket,
        messages=messages,
        ticket_ref=ticket_ref,
        status_label=status_label,
    )
