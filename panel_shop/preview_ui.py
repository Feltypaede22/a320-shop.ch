"""Alte Vorschau-URLs → Live-Seiten (Redirects)."""
from __future__ import annotations

from flask import Blueprint, redirect, session, url_for

preview_bp = Blueprint("preview", __name__, url_prefix="/admin/vorschau")


@preview_bp.before_request
def _preview_admin_only():
    if not session.get("admin_ok"):
        return redirect(url_for("admin_login", next=url_for("preview.hub")))


@preview_bp.route("/")
def hub():
    return redirect(url_for("admin_ops.dashboard"))


@preview_bp.route("/dashboard")
def dashboard():
    return redirect(url_for("admin_ops.dashboard"))


@preview_bp.route("/backup")
def backup_detail():
    return redirect(url_for("admin_ops.backup"))


@preview_bp.route("/shop/retouren")
def shop_returns():
    return redirect(url_for("returns.konto_returns"))


@preview_bp.route("/shop/faq")
def shop_faq():
    return redirect(url_for("konto_hilfe"))


@preview_bp.route("/shop/bestellung-finden")
def shop_guest_order():
    return redirect(url_for("bestellung_finden"))
