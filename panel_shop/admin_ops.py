"""Live Admin: Dashboard + PDF-Backup Monitor."""
from __future__ import annotations

from flask import Blueprint, redirect, render_template, session, url_for

from admin_dashboard import build_backup_page_context, build_dashboard_context

admin_ops_bp = Blueprint("admin_ops", __name__)


@admin_ops_bp.before_request
def _admin_only():
    if not session.get("admin_ok"):
        return redirect(url_for("admin_login", next=url_for("admin_ops.dashboard")))


@admin_ops_bp.route("/admin/dashboard")
def dashboard():
    from app import get_db, today_stats

    with get_db() as conn:
        stats = today_stats(conn)
        ctx = build_dashboard_context(conn, stats)
    return render_template("admin_dashboard.html", ops_section="dashboard", **ctx)


@admin_ops_bp.route("/admin/backup")
def backup():
    from app import get_db

    with get_db() as conn:
        ctx = build_backup_page_context(conn)
    return render_template("admin_backup.html", ops_section="backup", **ctx)
