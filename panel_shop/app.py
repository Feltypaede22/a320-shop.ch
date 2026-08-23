"""Flight-Simulator Panel Shop — lokale Demo mit Flask + SQLite."""
from __future__ import annotations

import csv
import io
import os
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from dataclasses import dataclass
from functools import wraps
from pathlib import Path

from flask import (
    Flask,
    Response,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from markupsafe import Markup, escape
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

from stock_notify import ensure_stock_notify_table, notify_waitlist, pending_count, subscribe
from coupons import (
    create_coupon,
    ensure_coupon_tables,
    ensure_order_coupon_columns,
    list_coupons,
    normalize_code,
    redeem_coupon_for_order,
    set_coupon_active,
    validate_coupon,
)
from warehouse import (
    _request_scan_token_ok,
    _scan_token,
    barcode_svg,
    create_shop_warehouse_part,
    init_warehouse,
    lager_bp,
)
from support import (
    count_admin_open,
    count_customer_unread,
    init_support,
    support_bp,
)
from returns import (
    RETURN_REASONS as CUSTOMER_RETURN_REASONS,
    count_admin_unread as count_returns_unread,
    count_customer_returns,
    init_returns,
    returns_bp,
    customer_may_request_return,
    get_open_request_for_order,
)
from customer_downloads import downloads_bp, init_downloads
from preview_ui import preview_bp
from admin_ops import admin_ops_bp
from i18n import DETAILS_EN, LANGS, PRODUCT_EN, current_lang, product_en, status_label, t
from invoice_pdf import build_invoice_pdf, invoice_filename, invoice_kind
from delivery_note import (
    build_delivery_note_pdf,
    customer_number,
    job_barcode,
    order_number,
)
from customs_pdf import build_customs_pdf
from mailer import send_customer_mail, send_shop_delivery_note
from manufacture import (
    add_image as mfg_add_image,
    create_gallery as mfg_create_gallery,
    delete_gallery as mfg_delete_gallery,
    delete_image as mfg_delete_image,
    get_settings as mfg_get_settings,
    init_manufacture,
    list_galleries as mfg_list_galleries,
    localize_page as mfg_localize_page,
    save_settings as mfg_save_settings,
    update_gallery as mfg_update_gallery,
    update_image as mfg_update_image,
)
from automation import (
    ensure_mail_log,
    ensure_min_stock_column,
    ensure_shipped_at_column,
    is_abroad_country,
    maybe_alert_low_stock,
    post_tracking_url,
    utc_stamp,
)
from order_docs import (
    list_order_documents,
    refresh_customer_documents,
    resolve_doc,
    save_order_documents,
)
from payments import (
    capture_paypal_order,
    create_paypal_order,
    create_stripe_session,
    parse_stripe_webhook,
    paypal_ready,
    paypal_refund,
    stripe_ready,
    stripe_refund,
    stripe_session_paid,
)
from shipping import (
    COUNTRY_CHOICES,
    CUSTOMS_PRINTER_NAME,
    DELIVERY_ZONES,
    LABEL_PRINTER_NAME,
    apply_shipping_cost,
    apply_ship_address,
    build_post_handoff,
    confirm_post_shipment,
    create_customs_document,
    drucke_etikett,
    estimate_delivery,
    format_chf,
    get_order_line_items,
    is_switzerland,
    lookup_swiss_post_tracking,
    order_shipment_totals,
    process_new_order,
    shipping_chf_for,
    snapshot_customer_address_on_order,
)

APP_DIR = Path(__file__).resolve().parent
DB_PATH = APP_DIR / "shop.db"

SHOP_NAME = "A320 Pedestal"
SALES_OPEN = True
UNPAID_HOLD_MINUTES = 35
DEFAULT_STOCK = 5
PRODUCTION_DAYS = 5  # ca. Werktage Produktion (Fertigung)
SHIPPING_DAYS = 2  # Legacy-Fallback
PRODUCT_CUSTOMS_HS_CODE = "9504.5000"
PRODUCT_PRICE_CHF = 30.0
MIP_PRICE_CHF = 30.0
DEFAULT_COUNTRY = "Schweiz"

LEGAL = {
    "operator": "Patrick Schmid",
    "shop": "SkyPanel Store",
    "street": "Fuhrstrasse 5",
    "city": "8181 Höri",
    "country": "Schweiz",
    "email": "info@a320-shop.ch",
    "url": "https://a320-shop.ch",
}

# A320-Pedestal-Komponenten (Startbestand, Preis, Gewicht, deklarierter Zollwert)
CATALOG = [
    {
        "id": 1,
        "code": "RMP",
        "name": "RMP (Radio Management Panel)",
        "description": (
            "Pedestal Radio-Management-Panel für das A320-Pedestal. "
            "VHF/HF-Frequenzwahl und Funkbetrieb."
        ),
        "price_eur": 189.0,
        "stock": DEFAULT_STOCK,
        "customs_weight_kg": 0.90,
        "customs_value_chf": 189.0,
    },
    {
        "id": 2,
        "code": "TCAS",
        "name": "TCAS Panel",
        "description": (
            "TCAS-/ATC-Bedienpanel für das A320-Pedestal. "
            "Transponder-Modi und Traffic-Anzeige."
        ),
        "price_eur": 129.0,
        "stock": DEFAULT_STOCK,
        "customs_weight_kg": 0.45,
        "customs_value_chf": 129.0,
    },
    {
        "id": 3,
        "code": "ACP",
        "name": "ACP (Audio Control Panel)",
        "description": (
            "Audio Control Panel für Intercom, Funkkanäle und Lautstärke "
            "am A320-Pedestal."
        ),
        "price_eur": 159.0,
        "stock": DEFAULT_STOCK,
        "customs_weight_kg": 0.70,
        "customs_value_chf": 159.0,
    },
    {
        "id": 4,
        "code": "ECAM",
        "name": "ECAM / Switching Panel",
        "description": (
            "ECAM-Control- und Switching-Panel für Systemseiten "
            "und Display-Umschaltung am Pedestal."
        ),
        "price_eur": 179.0,
        "stock": DEFAULT_STOCK,
        "customs_weight_kg": 0.85,
        "customs_value_chf": 179.0,
    },
    {
        "id": 5,
        "code": "CDC",
        "name": "Cockpit Door Control Panel",
        "description": (
            "Cockpit-Door-Panel mit Verriegelung und Notöffnung "
            "für das A320-Pedestal."
        ),
        "price_eur": 99.0,
        "stock": DEFAULT_STOCK,
        "customs_weight_kg": 0.35,
        "customs_value_chf": 99.0,
    },
    {
        "id": 6,
        "code": "PARK",
        "name": "Parking Brake Panel",
        "description": (
            "Parking-Brake-Hebel und Statusanzeige für das A320-Pedestal."
        ),
        "price_eur": 89.0,
        "stock": DEFAULT_STOCK,
        "customs_weight_kg": 0.40,
        "customs_value_chf": 89.0,
    },
    {
        "id": 7,
        "code": "FLAPS",
        "name": "Flaps Control Unit",
        "description": (
            "Flap-Lever-Einheit mit Detents für das A320-Pedestal (Slats/Flaps)."
        ),
        "price_eur": 219.0,
        "stock": DEFAULT_STOCK,
        "customs_weight_kg": 1.10,
        "customs_value_chf": 219.0,
    },
    {
        "id": 8,
        "code": "SPDBRK",
        "name": "Speedbrake Unit",
        "description": (
            "Speedbrake-/Spoiler-Hebel für das A320-Pedestal, inkl. Armed-Detent."
        ),
        "price_eur": 169.0,
        "stock": DEFAULT_STOCK,
        "customs_weight_kg": 0.75,
        "customs_value_chf": 169.0,
        "category": "panel",
    },
    {
        "id": 9,
        "code": "3D-SB",
        "name": "Speedbrake Hebel (3D-Druck)",
        "description": (
            "3D-gedruckter Speedbrake-/Spoiler-Hebel fürs A320-Pedestal, "
            "inkl. Armed-Detent. PLA/PETG, Fenix-kompatibles Mass. "
            "Hardware (Lager, Dämpfer, Sensor, Wellen, Schrauben) musst du zusätzlich kaufen — "
            "Montageanleitung und Shop-Links stehen auf dieser Seite."
        ),
        "price_eur": 16.0,
        "stock": DEFAULT_STOCK,
        "customs_weight_kg": 0.18,
        "customs_value_chf": 16.0,
        "category": "3d",
        "image_file": "9_speedbrake.png",
    },
    {
        "id": 10,
        "code": "3D-FLP",
        "name": "Flaps Hebel (3D-Druck)",
        "description": (
            "3D-gedruckte Flap-Lever-Einheit mit Detents (Slats/Flaps) "
            "für das A320-Pedestal. Ohne Elektronik. "
            "Hardware musst du zusätzlich kaufen — Montageanleitung und Shop-Links stehen auf dieser Seite."
        ),
        "price_eur": 18.0,
        "stock": DEFAULT_STOCK,
        "customs_weight_kg": 0.22,
        "customs_value_chf": 18.0,
        "category": "3d",
        "image_file": "10_flaps.png",
    },
    {
        "id": 11,
        "code": "3D-LDG",
        "name": "Landing-Gear Hebel (3D-Druck)",
        "description": (
            "3D-gedruckter Fahrwerkshebel (Landing Gear) im A320-Look, "
            "mit mechanischem Rastpunkt. Für Pedestal / Center Pedestal."
        ),
        "price_eur": 16.0,
        "stock": DEFAULT_STOCK,
        "customs_weight_kg": 0.20,
        "customs_value_chf": 16.0,
        "category": "3d",
    },
    {
        "id": 12,
        "code": "3D-ECM",
        "name": "ECAM Knöpfe (3D-Druck)",
        "description": (
            "Satz 3D-gedruckter ECAM-/Switching-Drehknöpfe und Tastenkappen "
            "für die Systemseiten. Ohne Encoder, zum Aufstecken."
        ),
        "price_eur": 8.0,
        "stock": DEFAULT_STOCK,
        "customs_weight_kg": 0.06,
        "customs_value_chf": 8.0,
        "category": "3d",
    },
    {
        "id": 13,
        "code": "3D-BTN",
        "name": "Pedestal-Knöpfe (3D-Druck)",
        "description": (
            "Satz 3D-gedruckter Pedestal-Tastenkappen (Pushbuttons) "
            "für diverse A320-Panels. Mattschwarz, beschriftbar."
        ),
        "price_eur": 6.0,
        "stock": DEFAULT_STOCK,
        "customs_weight_kg": 0.05,
        "customs_value_chf": 6.0,
        "category": "3d",
    },
    {
        "id": 14,
        "code": "3D-RMP",
        "name": "RMP-Knöpfe (3D-Druck)",
        "description": (
            "3D-gedruckte RMP-Drehknöpfe (Frequenzwahl, dual-konzentrisch) "
            "für das Radio-Management-Panel. Satz für ein RMP."
        ),
        "price_eur": 9.0,
        "stock": DEFAULT_STOCK,
        "customs_weight_kg": 0.05,
        "customs_value_chf": 9.0,
        "category": "3d",
    },
    {
        "id": 15,
        "code": "MIP-CHR",
        "name": "Chrono",
        "description": (
            "MIP Chrono-Panel für den A320 Main Instrument Panel. "
            "Frontplatte für den Chronographen."
        ),
        "price_eur": 30.0,
        "stock": DEFAULT_STOCK,
        "customs_weight_kg": 0.35,
        "customs_value_chf": 30.0,
        "category": "mip",
    },
    {
        "id": 16,
        "code": "MIP-LDG",
        "name": "Landing Gear",
        "description": (
            "Landing-Gear-Panel für das A320 MIP. "
            "Frontplatte Fahrwerk — einmal, nicht Illumination."
        ),
        "price_eur": 30.0,
        "stock": DEFAULT_STOCK,
        "customs_weight_kg": 0.35,
        "customs_value_chf": 30.0,
        "category": "mip",
    },
    {
        "id": 17,
        "code": "MIP-ILC",
        "name": "Illu Captain",
        "description": (
            "Illumination Captain für das A320 MIP. "
            "Frontplatte Beleuchtung links (CPT)."
        ),
        "price_eur": 30.0,
        "stock": DEFAULT_STOCK,
        "customs_weight_kg": 0.30,
        "customs_value_chf": 30.0,
        "category": "mip",
    },
    {
        "id": 18,
        "code": "MIP-ABR",
        "name": "Autobrake",
        "description": (
            "Autobrake-Panel für das A320 MIP. "
            "Frontplatte automatische Bremsen."
        ),
        "price_eur": 30.0,
        "stock": DEFAULT_STOCK,
        "customs_weight_kg": 0.40,
        "customs_value_chf": 30.0,
        "category": "mip",
    },
    {
        "id": 19,
        "code": "ACC-DMP",
        "name": "Damper für Speedbrake und Flaps",
        "description": (
            "Rotationsdämpfer für die 3D-gedruckten Speedbrake- und Flaps-Hebel. "
            "1 Stück. Passend zum Mechanismus — Coming soon."
        ),
        "price_eur": 10.0,
        "stock": 20,
        "customs_weight_kg": 0.03,
        "customs_value_chf": 10.0,
        "category": "accessory",
        "image_file": "19_damper.png",
    },
    {
        "id": 20,
        "code": "MIP-ILF",
        "name": "Illu First Officer",
        "description": (
            "Illumination First Officer für das A320 MIP. "
            "Frontplatte Beleuchtung rechts (FO)."
        ),
        "price_eur": 30.0,
        "stock": DEFAULT_STOCK,
        "customs_weight_kg": 0.30,
        "customs_value_chf": 30.0,
        "category": "mip",
    },
    {
        "id": 21,
        "code": "PCB-RMP",
        "name": "RMP",
        "description": (
            "Leiterplatte (PCB) für das RMP (Radio Management Panel). "
            "Ohne Frontplatte."
        ),
        "price_eur": 30.0,
        "stock": DEFAULT_STOCK,
        "customs_weight_kg": 0.08,
        "customs_value_chf": 30.0,
        "category": "pcb",
    },
    {
        "id": 22,
        "code": "PCB-ACP",
        "name": "ACP",
        "description": (
            "Leiterplatte (PCB) für das ACP (Audio Control Panel). "
            "Ohne Frontplatte."
        ),
        "price_eur": 30.0,
        "stock": DEFAULT_STOCK,
        "customs_weight_kg": 0.08,
        "customs_value_chf": 30.0,
        "category": "pcb",
    },
    {
        "id": 23,
        "code": "PCB-TCS",
        "name": "TCAS Lights",
        "description": (
            "Leiterplatte (PCB) TCAS Lights für das A320-Pedestal. "
            "Ohne Frontplatte."
        ),
        "price_eur": 30.0,
        "stock": DEFAULT_STOCK,
        "customs_weight_kg": 0.08,
        "customs_value_chf": 30.0,
        "category": "pcb",
    },
    {
        "id": 24,
        "code": "3D-ACP-ENC",
        "name": "ACP Encoder (3D-Druck)",
        "description": (
            "3D-gedruckte Encoder-/Drehknöpfe für das ACP (Audio Control Panel). "
            "Im Set: 15 Dreh-Encoder für diesen Preis. "
            "Passend zum A320-Pedestal. Encoder-Elektronik nicht enthalten — nur die 3D-Teile."
        ),
        "price_eur": 8.0,
        "stock": 0,
        "customs_weight_kg": 0.04,
        "customs_value_chf": 8.0,
        "category": "3d",
    },
    {
        "id": 25,
        "code": "3D-WXR",
        "name": "Airbus Wetterradar-Knopf",
        "description": (
            "3D-gedruckter Knopf für das Airbus Wetterradar (Weather Radar). "
            "Verkauf einzeln — Preis pro Stück, Menge frei wählbar. "
            "Zum Aufstecken, ohne Elektronik."
        ),
        "price_eur": 8.0,
        "stock": 0,
        "customs_weight_kg": 0.05,
        "customs_value_chf": 8.0,
        "category": "3d",
    },
    {
        "id": 26,
        "code": "3D-ILLU-BTN",
        "name": "Airbus A320 Beleuchtungsknopf",
        "description": (
            "3D-gedruckte Beleuchtungsknöpfe für das Airbus A320 Cockpit. "
            "Im Set: 2 Stück für diesen Preis. Zum Aufstecken, ohne Elektronik."
        ),
        "price_eur": 6.0,
        "stock": 0,
        "customs_weight_kg": 0.03,
        "customs_value_chf": 6.0,
        "category": "3d",
    },
]
CATALOG_IDS = {item["id"] for item in CATALOG}
MIP_DISPLAY_ORDER = [16, 18, 17, 20, 15]
PCB_DISPLAY_ORDER = [21, 22, 23]
PCB_NAV = (
    (21, "RMP"),
    (22, "ACP"),
    (23, "TCAS Lights"),
)

PANEL_DETAILS = {
    1: {
        "dims": "ca. 146 × 56 mm (Frontplatte)",
        "compat": "Fenix A320 (MSFS) — Pedestal, Radio-Stack",
        "includes": "Frontplatte, Laserbeschriftung, Distanzhülsen",
    },
    2: {
        "dims": "ca. 96 × 56 mm (Frontplatte)",
        "compat": "Fenix A320 (MSFS) — Pedestal, ATC/TCAS",
        "includes": "Frontplatte, Laserbeschriftung, Distanzhülsen",
    },
    3: {
        "dims": "ca. 146 × 56 mm (Frontplatte)",
        "compat": "Fenix A320 (MSFS) — Pedestal, Audio",
        "includes": "Frontplatte, Laserbeschriftung, Distanzhülsen",
    },
    4: {
        "dims": "ca. 146 × 70 mm (Frontplatte)",
        "compat": "Fenix A320 (MSFS) — Pedestal / Switching",
        "includes": "Frontplatte, Laserbeschriftung, Distanzhülsen",
    },
    5: {
        "dims": "ca. 80 × 50 mm (Frontplatte)",
        "compat": "Fenix A320 (MSFS) — Pedestal, Cockpit Door",
        "includes": "Frontplatte, Laserbeschriftung, Distanzhülsen",
    },
    6: {
        "dims": "ca. 90 × 55 mm (Frontplatte)",
        "compat": "Fenix A320 (MSFS) — Pedestal, Parking Brake",
        "includes": "Frontplatte, Laserbeschriftung, Distanzhülsen",
    },
    7: {
        "dims": "ca. 180 × 80 mm (Hebel-Einheit)",
        "compat": "Fenix A320 (MSFS) — Pedestal, Flaps/Slats",
        "includes": "Hebel-Einheit, Detents, Befestigung",
    },
    8: {
        "dims": "ca. 160 × 70 mm (Hebel-Einheit)",
        "compat": "Fenix A320 (MSFS) — Pedestal, Speedbrake",
        "includes": "Hebel-Einheit, Armed-Detent, Befestigung",
    },
    9: {
        "dims": "ca. 160 × 70 mm (Hebel, 3D)",
        "compat": "Fenix A320 (MSFS) — Pedestal Speedbrake",
        "includes": "3D-Druck Speedbrake-Hebel. Sensorik, Lager, Dämpfer, Wellen und Schrauben nicht enthalten.",
    },
    10: {
        "dims": "ca. 180 × 80 mm (Hebel, 3D)",
        "compat": "Fenix A320 (MSFS) — Pedestal Flaps",
        "includes": "3D-Druck Flaps-Hebel mit Detents. Sensorik, Lager, Dämpfer, Wellen und Schrauben nicht enthalten.",
    },
    11: {
        "dims": "ca. 120 × 80 mm (Hebel, 3D)",
        "compat": "Fenix A320 (MSFS) — Landing Gear",
        "includes": "3D-Druck Fahrwerkshebel, ohne Sensorik",
    },
    12: {
        "dims": "Drehknöpfe / Kappen, Satz",
        "compat": "Fenix A320 (MSFS) — ECAM / Switching",
        "includes": "3D-gedruckte ECAM-Knöpfe, ohne Encoder",
    },
    13: {
        "dims": "Tastenkappen, Satz",
        "compat": "Fenix A320 (MSFS) — Pedestal",
        "includes": "3D-gedruckte Pushbutton-Kappen",
    },
    14: {
        "dims": "RMP-Drehknöpfe, Satz für 1 Panel",
        "compat": "Fenix A320 (MSFS) — RMP",
        "includes": "3D-gedruckte RMP-Knöpfe (Frequenzwahl)",
    },
    15: {
        "dims": "ca. 80 × 50 mm (Frontplatte)",
        "compat": "Fenix A320 (MSFS) — MIP Chrono",
        "includes": "Frontplatte, Beschriftung, Distanzhülsen",
    },
    16: {
        "dims": "ca. 90 × 50 mm (Frontplatte)",
        "compat": "Fenix A320 (MSFS) — MIP Landing Gear",
        "includes": "Frontplatte, Beschriftung, Distanzhülsen",
    },
    17: {
        "dims": "ca. 90 × 40 mm (Frontplatte)",
        "compat": "Fenix A320 (MSFS) — MIP Illu Captain",
        "includes": "Frontplatte, Beschriftung, Distanzhülsen",
    },
    18: {
        "dims": "ca. 120 × 50 mm (Frontplatte)",
        "compat": "Fenix A320 (MSFS) — MIP Autobrake",
        "includes": "Frontplatte, Beschriftung, Distanzhülsen",
    },
    19: {
        "dims": "Rotationsdämpfer, 1 Stück",
        "compat": "3D-Druck Speedbrake- und Flaps-Hebel",
        "includes": "1× Damper (ohne Hebel / ohne 3D-Druck)",
    },
    20: {
        "dims": "ca. 90 × 40 mm (Frontplatte)",
        "compat": "Fenix A320 (MSFS) — MIP Illu First Officer",
        "includes": "Frontplatte, Beschriftung, Distanzhülsen",
    },
    21: {
        "dims": "PCB RMP",
        "compat": "Fenix A320 (MSFS) — RMP Leiterplatte",
        "includes": "Leiterplatte, ohne Frontplatte",
    },
    22: {
        "dims": "PCB ACP",
        "compat": "Fenix A320 (MSFS) — ACP Leiterplatte",
        "includes": "Leiterplatte, ohne Frontplatte",
    },
    23: {
        "dims": "PCB TCAS Lights",
        "compat": "Fenix A320 (MSFS) — TCAS Lights Leiterplatte",
        "includes": "Leiterplatte, ohne Frontplatte",
    },
    24: {
        "dims": "3D-Druck Encoder-Knopf",
        "compat": "Fenix A320 (MSFS) — ACP Drehencoder",
        "includes": "3D-gedrucktes Encoder-Teil, ohne Elektronik",
    },
    25: {
        "dims": "Wetterradar-Knopf, einzeln",
        "compat": "Fenix A320 (MSFS) — Weather Radar",
        "includes": "1× 3D-gedruckter Knopf, ohne Elektronik",
    },
    26: {
        "dims": "Beleuchtungsknopf",
        "compat": "Fenix A320 (MSFS) — Illumination / Beleuchtung",
        "includes": "3D-gedruckter Knopf, ohne Elektronik",
    },
}

MOCKUP_STYLES = {
    "RMP": "linear-gradient(160deg,#1e3a5f,#0f172a)",
    "TCAS": "linear-gradient(160deg,#14532d,#0f172a)",
    "ACP": "linear-gradient(160deg,#4c1d95,#0f172a)",
    "ECAM": "linear-gradient(160deg,#7c2d12,#0f172a)",
    "CDC": "linear-gradient(160deg,#0e7490,#0f172a)",
    "PARK": "linear-gradient(160deg,#9a3412,#0f172a)",
    "FLAPS": "linear-gradient(160deg,#1e40af,#0f172a)",
    "SPDBRK": "linear-gradient(160deg,#be123c,#0f172a)",
    "3D-SB": "linear-gradient(160deg,#44403c,#1c1917)",
    "3D-FLP": "linear-gradient(160deg,#57534e,#1c1917)",
    "3D-LDG": "linear-gradient(160deg,#3f3f46,#18181b)",
    "3D-ECM": "linear-gradient(160deg,#78716c,#292524)",
    "3D-BTN": "linear-gradient(160deg,#52525b,#18181b)",
    "3D-RMP": "linear-gradient(160deg,#292524,#0c0a09)",
    "3D-ACP-ENC": "linear-gradient(160deg,#4c1d95,#1e1b4b)",
    "MIP-CHR": "linear-gradient(160deg,#0f766e,#0f172a)",
    "MIP-LDG": "linear-gradient(160deg,#1d4ed8,#0f172a)",
    "MIP-ILC": "linear-gradient(160deg,#0369a1,#0f172a)",
    "MIP-ABR": "linear-gradient(160deg,#b45309,#0f172a)",
    "MIP-ILF": "linear-gradient(160deg,#0e7490,#0f172a)",
    "ACC-DMP": "linear-gradient(160deg,#171717,#3f3f46)",
    "PCB-RMP": "linear-gradient(160deg,#166534,#0f172a)",
    "PCB-ACP": "linear-gradient(160deg,#6b21a8,#0f172a)",
    "PCB-TCS": "linear-gradient(160deg,#15803d,#0f172a)",
}

ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "skypanel")
IS_PRODUCTION = bool(os.environ.get("SHOP_SECRET_KEY"))
LOW_STOCK_THRESHOLD = 2

# Pedestal- und MIP-Panels einheitlich 30.- ; 3D-Teile behalten eigene Preise
for _item in CATALOG:
    _item.setdefault("category", "panel")
    if _item["category"] in ("panel", "mip"):
        price = MIP_PRICE_CHF if _item["category"] == "mip" else PRODUCT_PRICE_CHF
        _item["price_eur"] = price
        _item["customs_value_chf"] = price

ORDER_STATUSES = [
    "Zahlung ausstehend",
    "Bestätigt",
    "In Bearbeitung",
    "Verpackt",
    "Versendet",
    "Retoure",
    "Storniert",
]
TIMELINE_STATUSES = [s for s in ORDER_STATUSES if s not in ("Storniert", "Zahlung ausstehend")]
RETOURE_REASONS = (
    ("defekt", "Defektes Teil"),
    ("falsch", "Falsch geliefert"),
    ("widerruf", "Widerruf / Rückgabe"),
    ("sonstiges", "Sonstiges"),
)
RETOURE_ACTIONS = (
    ("ersatz", "Ersatz senden (keine Erstattung)"),
    ("erstattung_voll", "Geld zurück (voll)"),
    ("erstattung_teil", "Geld zurück (Teilbetrag)"),
    ("nur_lager", "Nur Lager buchen (keine Erstattung)"),
)
CANCELLABLE_STATUSES = {"Zahlung ausstehend", "Bestätigt", "In Bearbeitung"}
UPLOAD_DIR = APP_DIR / "static" / "uploads"
MFG_UPLOAD_DIR = UPLOAD_DIR / "herstellung"
ALLOWED_IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif"}

app = Flask(__name__)
app.secret_key = os.environ.get("SHOP_SECRET_KEY", "panel-shop-demo-local-only")
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024 * 1024
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
if IS_PRODUCTION:
    app.config["SESSION_COOKIE_SECURE"] = True
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    app.config["PREFERRED_URL_SCHEME"] = "https"

app.register_blueprint(lager_bp)
app.register_blueprint(support_bp)
app.register_blueprint(returns_bp)
app.register_blueprint(downloads_bp)
app.register_blueprint(admin_ops_bp)
app.register_blueprint(preview_bp)


@app.template_filter("chf")
def chf_filter(value) -> str:
    return format_chf(value)


@app.template_filter("locname")
def locname_filter(product) -> str:
    return localize_product(product)["name"]


@app.template_filter("versand")
def versand_filter(weight_kg, country=None) -> float:
    return shipping_chf_for(country, weight_kg)


_URL_RE = re.compile(r"(https?://[^\s<]+)")


@app.template_filter("linkify")
def linkify_filter(value) -> Markup:
    text = escape(value or "")
    return Markup(_URL_RE.sub(r'<a href="\1" target="_blank" rel="noopener noreferrer">\1</a>', str(text)))


def get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _migrate_products_columns(conn: sqlite3.Connection) -> None:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(products)").fetchall()}
    additions = {
        "code": "TEXT",
        "customs_weight_kg": "REAL",
        "customs_hs_code": "TEXT",
        "customs_value_chf": "REAL",
        "category": "TEXT",
        "image_file": "TEXT",
    }
    for name, col_type in additions.items():
        if name not in cols:
            conn.execute(f"ALTER TABLE products ADD COLUMN {name} {col_type}")


def _migrate_sold_per_piece_column(conn: sqlite3.Connection) -> None:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(products)").fetchall()}
    if "sold_per_piece" not in cols:
        conn.execute(
            "ALTER TABLE products ADD COLUMN sold_per_piece INTEGER NOT NULL DEFAULT 0"
        )
    conn.execute(
        """
        UPDATE products SET sold_per_piece = 1
        WHERE lower(trim(category)) = '3d'
           OR description LIKE '%pro Stück%'
           OR description LIKE '%pro stück%'
           OR description LIKE '%price per piece%'
        """
    )


def _seed_catalog(conn: sqlite3.Connection) -> None:
    """Pedestal-Katalog anlegen bzw. Stammdaten aktualisieren (Lager nur bei Neu-Insert)."""
    for item in CATALOG:
        row = conn.execute(
            "SELECT id FROM products WHERE id = ?", (item["id"],)
        ).fetchone()
        if row is None:
            conn.execute(
                """
                INSERT INTO products (
                    id, code, name, description, price_eur, stock,
                    customs_weight_kg, customs_hs_code, customs_value_chf, category, image_file
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item["id"],
                    item["code"],
                    item["name"],
                    item["description"],
                    item["price_eur"],
                    item["stock"],
                    item["customs_weight_kg"],
                    PRODUCT_CUSTOMS_HS_CODE,
                    item["customs_value_chf"],
                    item.get("category", "panel"),
                    item.get("image_file"),
                ),
            )
        else:
            # Name/Beschreibung/Preis/Lager kommen aus dem Admin — Katalog nur Code/Kategorie.
            conn.execute(
                """
                UPDATE products SET
                    code = ?, customs_hs_code = ?, category = ?
                WHERE id = ?
                """,
                (
                    item["code"],
                    PRODUCT_CUSTOMS_HS_CODE,
                    item.get("category", "panel"),
                    item["id"],
                ),
            )
            if item.get("image_file"):
                has_img = conn.execute(
                    "SELECT image_file FROM products WHERE id = ?", (item["id"],)
                ).fetchone()
                if has_img and not (has_img["image_file"] or "").strip():
                    conn.execute(
                        "UPDATE products SET image_file = ? WHERE id = ?",
                        (item["image_file"], item["id"]),
                    )
    conn.execute(
        "UPDATE products SET category = 'panel' WHERE category IS NULL OR category = ''"
    )


def _migrate_orders_columns(conn: sqlite3.Connection) -> None:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(orders)").fetchall()}
    additions = {
        "customer_id": "INTEGER",
        "tracking_number": "TEXT",
        "ship_name": "TEXT",
        "ship_street": "TEXT",
        "ship_city": "TEXT",
        "ship_country": "TEXT",
        "shipping_chf": "REAL",
        "notes": "TEXT",
        "payment_method": "TEXT",
        "guest_email": "TEXT",
        "payment_status": "TEXT",
        "payment_provider": "TEXT",
        "payment_ref": "TEXT",
        "payment_capture": "TEXT",
        "refunded_chf": "REAL DEFAULT 0",
        "last_refund_id": "TEXT",
    }
    for name, col_type in additions.items():
        if name not in cols:
            conn.execute(f"ALTER TABLE orders ADD COLUMN {name} {col_type}")


def _migrate_visible_column(conn: sqlite3.Connection) -> None:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(products)").fetchall()}
    if "visible" not in cols:
        conn.execute("ALTER TABLE products ADD COLUMN visible INTEGER NOT NULL DEFAULT 1")


def _migrate_coming_soon_column(conn: sqlite3.Connection) -> None:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(products)").fetchall()}
    if "coming_soon" not in cols:
        conn.execute(
            "ALTER TABLE products ADD COLUMN coming_soon INTEGER NOT NULL DEFAULT 0"
        )
        # Nur einmal bei Spalten-Anlage — danach steuert Admin «Coming Soon»
        conn.execute(
            "UPDATE products SET coming_soon = 1 WHERE id = 24"
        )


def _migrate_name_en_column(conn: sqlite3.Connection) -> None:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(products)").fetchall()}
    if "name_en" not in cols:
        conn.execute("ALTER TABLE products ADD COLUMN name_en TEXT")
    for item_id, extra in PRODUCT_EN.items():
        en_name = (extra.get("name") or "").strip()
        if not en_name:
            continue
        row = conn.execute(
            "SELECT name_en FROM products WHERE id = ?", (item_id,)
        ).fetchone()
        if row is None:
            continue
        if not (row["name_en"] or "").strip():
            conn.execute(
                "UPDATE products SET name_en = ? WHERE id = ?",
                (en_name, item_id),
            )


def _migrate_customer_password(conn: sqlite3.Connection) -> None:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(customers)").fetchall()}
    if "password_hash" not in cols:
        conn.execute("ALTER TABLE customers ADD COLUMN password_hash TEXT")


def _ensure_order_items(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS order_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id INTEGER NOT NULL,
            product_id INTEGER NOT NULL,
            quantity INTEGER NOT NULL DEFAULT 1,
            unit_price_chf REAL NOT NULL,
            weight_kg REAL NOT NULL,
            name TEXT NOT NULL,
            FOREIGN KEY (order_id) REFERENCES orders(id)
        )
        """
    )
    for row in conn.execute("SELECT id, product_id FROM orders").fetchall():
        n = conn.execute(
            "SELECT COUNT(*) FROM order_items WHERE order_id = ?", (row["id"],)
        ).fetchone()[0]
        if n:
            continue
        product = conn.execute(
            "SELECT name, price_eur, customs_weight_kg FROM products WHERE id = ?",
            (row["product_id"],),
        ).fetchone()
        if product is None:
            continue
        conn.execute(
            """
            INSERT INTO order_items (
                order_id, product_id, quantity, unit_price_chf, weight_kg, name
            ) VALUES (?, ?, 1, ?, ?, ?)
            """,
            (
                row["id"],
                row["product_id"],
                float(product["price_eur"] or PRODUCT_PRICE_CHF),
                float(product["customs_weight_kg"] or 1.0),
                product["name"],
            ),
        )


def init_db() -> None:
    with get_db() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS products (
                id INTEGER PRIMARY KEY,
                code TEXT,
                name TEXT NOT NULL,
                description TEXT NOT NULL,
                price_eur REAL NOT NULL,
                stock INTEGER NOT NULL DEFAULT 0,
                customs_weight_kg REAL DEFAULT 1.2,
                customs_hs_code TEXT DEFAULT '9504.5000',
                customs_value_chf REAL DEFAULT 250.0,
                visible INTEGER NOT NULL DEFAULT 1,
                coming_soon INTEGER NOT NULL DEFAULT 0,
                category TEXT DEFAULT 'panel',
                image_file TEXT
            );

            CREATE TABLE IF NOT EXISTS customers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                phone TEXT DEFAULT '',
                street TEXT DEFAULT '',
                city TEXT DEFAULT '',
                country TEXT DEFAULT 'Schweiz',
                password_hash TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                product_id INTEGER NOT NULL,
                customer_id INTEGER,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                tracking_number TEXT,
                ship_name TEXT,
                ship_street TEXT,
                ship_city TEXT,
                ship_country TEXT,
                shipping_chf REAL,
                notes TEXT,
                payment_method TEXT,
                guest_email TEXT,
                payment_status TEXT,
                payment_provider TEXT,
                payment_ref TEXT,
                payment_capture TEXT,
                FOREIGN KEY (product_id) REFERENCES products(id),
                FOREIGN KEY (customer_id) REFERENCES customers(id)
            );

            CREATE TABLE IF NOT EXISTS customs_documents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id INTEGER NOT NULL UNIQUE,
                form_type TEXT NOT NULL,
                recipient_name TEXT,
                recipient_street TEXT,
                recipient_city TEXT,
                recipient_country TEXT,
                item_description TEXT,
                item_value_eur REAL,
                item_weight_kg REAL,
                hs_code TEXT,
                content_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (order_id) REFERENCES orders(id)
            );

            CREATE TABLE IF NOT EXISTS order_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id INTEGER NOT NULL,
                product_id INTEGER NOT NULL,
                quantity INTEGER NOT NULL DEFAULT 1,
                unit_price_chf REAL NOT NULL,
                weight_kg REAL NOT NULL,
                name TEXT NOT NULL,
                FOREIGN KEY (order_id) REFERENCES orders(id)
            );

            CREATE TABLE IF NOT EXISTS shipping_labels (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id INTEGER NOT NULL,
                tracking_number TEXT NOT NULL,
                label_text TEXT NOT NULL,
                printed_at TEXT,
                print_file_path TEXT,
                trigger_reason TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY (order_id) REFERENCES orders(id)
            );
            """
        )
        _migrate_products_columns(conn)
        _migrate_sold_per_piece_column(conn)
        _migrate_visible_column(conn)
        _migrate_coming_soon_column(conn)
        _migrate_name_en_column(conn)
        _migrate_orders_columns(conn)
        ensure_shipped_at_column(conn)
        ensure_mail_log(conn)
        ensure_min_stock_column(conn)
        _migrate_customer_password(conn)
        _seed_catalog(conn)
        _ensure_order_items(conn)
        init_warehouse(conn)
        init_support(conn)
        init_returns(conn)
        init_downloads(conn)
        init_manufacture(conn)
        ensure_stock_notify_table(conn)
        ensure_coupon_tables(conn)
        ensure_order_coupon_columns(conn)
        conn.execute(
            "UPDATE customers SET country = 'Schweiz' "
            "WHERE lower(email) = 'schmid.patrick1993@gmail.com'"
        )
        conn.commit()


SHOP_CAT_LABELS = (
    ("panel", "Laser / Pedestal"),
    ("mip", "MIP"),
    ("3d", "3D-Druck"),
    ("accessory", "Zubehör"),
    ("pcb", "Leiterplatten"),
)
SHOP_CATEGORY_KEYS = frozenset(key for key, _ in SHOP_CAT_LABELS)


def grouped_shop_products(products) -> list[tuple[str, list]]:
    catalog_rank = {item["id"]: i for i, item in enumerate(CATALOG)}

    def _sort_key(p) -> tuple:
        pid = int(p["id"])
        cat = (p["category"] if p["category"] else "panel")
        if cat == "mip" and pid in MIP_DISPLAY_ORDER:
            return (MIP_DISPLAY_ORDER.index(pid), catalog_rank.get(pid, 999))
        if cat == "pcb" and pid in PCB_DISPLAY_ORDER:
            return (PCB_DISPLAY_ORDER.index(pid), catalog_rank.get(pid, 999))
        return (catalog_rank.get(pid, 999), pid)

    buckets: dict[str, list] = {key: [] for key, _ in SHOP_CAT_LABELS}
    other: list = []
    for product in products:
        cat = (product["category"] if product["category"] else "panel")
        if cat in buckets:
            buckets[cat].append(product)
        else:
            other.append(product)
    for key in buckets:
        buckets[key].sort(key=_sort_key)
    other.sort(key=_sort_key)
    groups = [(label, buckets[key]) for key, label in SHOP_CAT_LABELS if buckets[key]]
    if other:
        groups.append(("Weitere", other))
    return groups


def product_sold_per_piece(product) -> bool:
    """Einzelverkauf: Kunde wählt Menge, Preis gilt pro Stück."""
    if product is None:
        return False
    try:
        flag = product["sold_per_piece"]
        if flag is not None:
            return int(flag) == 1
    except (KeyError, TypeError, ValueError):
        pass
    return (product["category"] or "").strip().lower() == "3d"


def product_is_coming_soon(product) -> bool:
    if product is None:
        return True
    try:
        return int(product["coming_soon"] or 0) == 1
    except (KeyError, TypeError, ValueError):
        return False


def product_can_buy(product) -> bool:
    if product is None or not SALES_OPEN:
        return False
    if product_is_coming_soon(product):
        return False
    try:
        visible = int(product["visible"] if product["visible"] is not None else 1)
    except (KeyError, TypeError, ValueError):
        visible = 1
    if visible != 1:
        return False
    try:
        return int(product["stock"] or 0) > 0
    except (TypeError, ValueError):
        return False


def get_product(product_id: int) -> sqlite3.Row | None:
    with get_db() as conn:
        return conn.execute(
            "SELECT * FROM products WHERE id = ?", (product_id,)
        ).fetchone()


def product_in_shop(product_id: int) -> bool:
    with get_db() as conn:
        return (
            conn.execute(
                "SELECT 1 FROM products WHERE id = ?", (product_id,)
            ).fetchone()
            is not None
        )


def _auto_product_code(name: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "-", (name or "").strip()).strip("-").upper()
    return (slug[:24] if slug else "ART")


def get_products(include_hidden: bool = False) -> list[sqlite3.Row]:
    sql = "SELECT * FROM products"
    if not include_hidden:
        sql += " WHERE COALESCE(visible, 1) = 1"
    sql += " ORDER BY id"
    with get_db() as conn:
        return conn.execute(sql).fetchall()


def related_shop_products(product_id: int, category: str, *, limit: int = 4) -> list[dict]:
    """Andere kaufbare Artikel derselben Kategorie — «passt zu …» auf der Produktseite."""
    cat = (category or "panel").strip().lower()
    with get_db() as conn:
        rows = list(
            conn.execute(
                """
                SELECT * FROM products
                WHERE id != ?
                  AND COALESCE(visible, 1) = 1
                  AND COALESCE(coming_soon, 0) = 0
                  AND stock > 0
                  AND lower(trim(category)) = ?
                ORDER BY id
                LIMIT ?
                """,
                (product_id, cat, limit),
            ).fetchall()
        )
        if len(rows) < limit:
            seen = {int(r["id"]) for r in rows}
            seen.add(product_id)
            placeholders = ",".join("?" * len(seen))
            extra = conn.execute(
                f"""
                SELECT * FROM products
                WHERE id NOT IN ({placeholders})
                  AND COALESCE(visible, 1) = 1
                  AND COALESCE(coming_soon, 0) = 0
                  AND stock > 0
                ORDER BY id
                LIMIT ?
                """,
                (*seen, limit - len(rows)),
            ).fetchall()
            rows.extend(extra)
    return [localize_product(dict(r)) for r in rows[:limit]]


def mockup_style(code: str | None) -> str:
    return MOCKUP_STYLES.get(code or "", "linear-gradient(160deg,#1e293b,#0f172a)")


def panel_details(product_id: int) -> dict:
    if current_lang() == "en" and product_id in DETAILS_EN:
        return DETAILS_EN[product_id]
    return PANEL_DETAILS.get(
        product_id,
        {
            "dims": "siehe Produktbeschreibung",
            "compat": "Fenix A320 (MSFS)",
            "includes": "Frontplatte / Einheit, Laserbeschriftung",
        },
    )


def get_customer(customer_id: int) -> sqlite3.Row | None:
    with get_db() as conn:
        return conn.execute(
            "SELECT * FROM customers WHERE id = ?", (customer_id,)
        ).fetchone()


def _login_customer(cid: int, name: str) -> None:
    session["customer_id"] = cid
    session["customer_name"] = name


def _password_ok(password: str) -> bool:
    return len(password or "") >= 8


def address_complete(customer) -> bool:
    if customer is None:
        return False
    return all(
        [
            (customer["name"] or "").strip(),
            (customer["street"] or "").strip(),
            (customer["city"] or "").strip(),
            (customer["country"] or "").strip(),
        ]
    )


def current_customer() -> sqlite3.Row | None:
    cid = session.get("customer_id")
    if not cid:
        return None
    return get_customer(int(cid))


def cart_map() -> dict[int, int]:
    raw = session.get("cart") or {}
    out: dict[int, int] = {}
    for key, qty in raw.items():
        try:
            pid, n = int(key), int(qty)
        except (TypeError, ValueError):
            continue
        if product_in_shop(pid) and n > 0:
            out[pid] = n
    return out


def save_cart(mapping: dict[int, int]) -> None:
    session["cart"] = {str(k): v for k, v in mapping.items() if v > 0}
    session.modified = True


def applied_coupon_code() -> str:
    return normalize_code(str(session.get("coupon_code") or ""))


def set_applied_coupon(code: str | None) -> None:
    if code:
        session["coupon_code"] = normalize_code(code)
    else:
        session.pop("coupon_code", None)
    session.modified = True


def cart_count() -> int:
    return sum(cart_map().values())


def localize_product(product) -> dict:
    data = dict(product)
    if current_lang() == "en":
        db_en = (data.get("name_en") or "").strip()
        extra = product_en(int(data["id"]))
        if db_en:
            data["name"] = db_en
        elif extra and extra.get("name"):
            data["name"] = extra["name"]
        if extra and extra.get("description"):
            data["description"] = extra["description"]
    return data


def localize_products(rows) -> list[dict]:
    return [localize_product(p) for p in rows]


def cart_contents(country: str | None = None) -> dict:
    lines = []
    goods = 0.0
    weight = 0.0
    for pid, qty in cart_map().items():
        product = get_product(pid)
        if product is None:
            continue
        visible = 1
        try:
            visible = int(product["visible"] if product["visible"] is not None else 1)
        except (KeyError, TypeError, ValueError):
            visible = 1
        if visible != 1:
            continue
        if product_is_coming_soon(product):
            continue
        unit = float(product["price_eur"] or 0)
        w = float(product["customs_weight_kg"] or 1.0)
        goods += unit * qty
        weight += w * qty
        lines.append(
            {
                "product": product,
                "qty": qty,
                "line_chf": unit * qty,
                "weight_kg": w * qty,
                "mockup": mockup_style(product["code"]),
            }
        )
    ship = shipping_chf_for(country, weight or 1.0) if lines else 0.0
    if goods <= 0:
        ship = 0.0

    discount = 0.0
    coupon_code = applied_coupon_code()
    coupon_error = ""
    coupon_id = None
    if coupon_code and lines:
        with get_db() as conn:
            coupon_row, discount, coupon_error = validate_coupon(
                conn, coupon_code, lines, goods, lang=current_lang()
            )
            if coupon_row and not coupon_error:
                coupon_id = int(coupon_row["id"])
            else:
                discount = 0.0

    subtotal = max(0.0, goods - discount)
    return {
        "lines": lines,
        "goods_chf": goods,
        "weight_kg": weight,
        "shipping_chf": ship,
        "discount_chf": discount,
        "coupon_code": coupon_code if discount > 0 else "",
        "coupon_error": coupon_error,
        "coupon_id": coupon_id,
        "subtotal_chf": subtotal,
        "total_chf": subtotal + ship,
        "count": sum(i["qty"] for i in lines),
    }


def get_customs_document(order_id: int) -> sqlite3.Row | None:
    with get_db() as conn:
        return conn.execute(
            "SELECT * FROM customs_documents WHERE order_id = ?", (order_id,)
        ).fetchone()


def _order_as_dict(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    data = dict(row)
    totals = order_shipment_totals(conn, row["id"])
    data["product_name"] = totals["names"]
    data["price_eur"] = totals["value_chf"]
    data["lines"] = list(totals["items"])
    data["package_weight_kg"] = totals["weight_kg"]
    data["customer_number"] = customer_number(data.get("customer_id"))
    data["order_number"] = order_number(int(data["id"]))
    data["job_barcode"] = job_barcode(data.get("customer_id"), int(data["id"]))
    return data


def get_order(order_id: int) -> dict | None:
    with get_db() as conn:
        row = conn.execute(
            """
            SELECT o.id, o.status, o.created_at, o.customer_id, o.tracking_number,
                   o.ship_name, o.ship_street, o.ship_city, o.ship_country,
                   o.shipping_chf, o.notes, o.payment_method, o.guest_email,
                   o.payment_status, o.payment_provider, o.payment_ref, o.payment_capture,
                   o.refunded_chf, o.last_refund_id,
                   p.name AS product_name, p.price_eur,
                   c.name AS customer_name, c.email AS customer_email
            FROM orders o
            LEFT JOIN products p ON p.id = o.product_id
            LEFT JOIN customers c ON c.id = o.customer_id
            WHERE o.id = ?
            """,
            (order_id,),
        ).fetchone()
        if row is None:
            return None
        return _order_as_dict(conn, row)


def get_all_orders(status: str = "", q: str = "", abroad_only: bool = False) -> list[dict]:
    with get_db() as conn:
        sql = """
            SELECT o.id, o.status, o.created_at, o.customer_id, o.tracking_number,
                   o.ship_country, o.ship_name, o.shipping_chf, o.notes, o.payment_method,
                   o.payment_status,
                   p.name AS product_name, p.price_eur,
                   c.name AS customer_name, c.email AS customer_email,
                   cd.form_type AS customs_form,
                   (SELECT COUNT(*) FROM shipping_labels sl WHERE sl.order_id = o.id) AS label_count,
                   (SELECT print_file_path FROM shipping_labels sl
                    WHERE sl.order_id = o.id ORDER BY sl.id DESC LIMIT 1) AS last_print_path
            FROM orders o
            LEFT JOIN products p ON p.id = o.product_id
            LEFT JOIN customers c ON c.id = o.customer_id
            LEFT JOIN customs_documents cd ON cd.order_id = o.id
            WHERE 1=1
        """
        params: list = []
        if status:
            sql += " AND o.status = ?"
            params.append(status)
        if abroad_only:
            sql += """ AND LOWER(COALESCE(o.ship_country,'')) NOT IN
                ('','schweiz','switzerland','ch')"""
        if q:
            like = f"%{q.strip()}%"
            sql += """ AND (
                CAST(o.id AS TEXT) LIKE ?
                OR COALESCE(c.name,'') LIKE ?
                OR COALESCE(o.ship_name,'') LIKE ?
                OR COALESCE(o.tracking_number,'') LIKE ?
            )"""
            params.extend([like, like, like, like])
        sql += " ORDER BY o.id DESC"
        rows = conn.execute(sql, params).fetchall()
        return [_order_as_dict(conn, r) for r in rows]


def get_customer_orders(customer_id: int) -> list[dict]:
    with get_db() as conn:
        rows = conn.execute(
            """
            SELECT o.id, o.status, o.created_at, o.customer_id, o.tracking_number,
                   o.ship_name, o.ship_street, o.ship_city, o.ship_country,
                   o.shipping_chf, o.notes, o.payment_method, o.guest_email,
                   o.payment_status,
                   p.name AS product_name, p.price_eur,
                   c.name AS customer_name, c.email AS customer_email
            FROM orders o
            LEFT JOIN products p ON p.id = o.product_id
            LEFT JOIN customers c ON c.id = o.customer_id
            WHERE o.customer_id = ?
            ORDER BY o.id DESC
            """,
            (customer_id,),
        ).fetchall()
        return [_order_as_dict(conn, r) for r in rows]


def list_customers() -> list[dict]:
    with get_db() as conn:
        rows = conn.execute(
            """
            SELECT c.id, c.name, c.email, c.street, c.city, c.country,
                   c.password_hash,
                   COUNT(o.id) AS order_count,
                   SUM(CASE WHEN o.payment_status = 'paid' THEN 1 ELSE 0 END) AS paid_count
            FROM customers c
            LEFT JOIN orders o ON o.customer_id = c.id
            GROUP BY c.id
            ORDER BY c.id DESC
            """
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["is_guest"] = not bool((d.get("password_hash") or "").strip())
            d.pop("password_hash", None)
            out.append(d)
        return out


def sync_shop_order_documents(customer_id: int | None = None) -> int:
    """Shop-Bestellungen (Gast + Konto) → PDF-Archiv, exakt nach customer_id."""
    with get_db() as conn:
        if customer_id is None:
            rows = conn.execute(
                """
                SELECT id FROM orders
                WHERE customer_id IS NOT NULL
                  AND (
                    payment_status = 'paid'
                    OR status NOT IN ('Zahlung ausstehend')
                  )
                ORDER BY id ASC
                """
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT id FROM orders
                WHERE customer_id = ?
                  AND (
                    payment_status = 'paid'
                    OR status NOT IN ('Zahlung ausstehend')
                  )
                ORDER BY id ASC
                """,
                (int(customer_id),),
            ).fetchall()
    n = 0
    for row in rows:
        order = get_order(int(row["id"]))
        if not order:
            continue
        # Immer aktuelle Shop-Daten (Adresse, Name, Kunden-Nr.)
        save_order_documents(order, LEGAL)
        n += 1
    return n


def today_stats(conn: sqlite3.Connection) -> dict:
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    like = f"{today}%"
    ordered = conn.execute(
        "SELECT COUNT(*) FROM orders WHERE created_at LIKE ?", (like,)
    ).fetchone()[0]
    to_pack = conn.execute(
        "SELECT COUNT(*) FROM orders WHERE status IN ('Bestätigt','In Bearbeitung')"
    ).fetchone()[0]
    shipped = conn.execute(
        "SELECT COUNT(*) FROM orders WHERE status = 'Versendet' AND created_at LIKE ?",
        (like,),
    ).fetchone()[0]
    rows = conn.execute(
        """
        SELECT id, shipping_chf FROM orders
        WHERE created_at LIKE ? AND status NOT IN ('Storniert', 'Zahlung ausstehend')
        """,
        (like,),
    ).fetchall()
    revenue = 0.0
    for row in rows:
        totals = order_shipment_totals(conn, row["id"])
        revenue += totals["value_chf"] + float(row["shipping_chf"] or 0)
    return {
        "ordered": ordered,
        "to_pack": to_pack,
        "shipped": shipped,
        "revenue_chf": revenue,
        "date": today,
    }


def restock_order(conn: sqlite3.Connection, order_id: int) -> None:
    for item in get_order_line_items(conn, order_id):
        restock_product_qty(conn, int(item["product_id"]), int(item["quantity"]))


def restock_product_qty(conn: sqlite3.Connection, product_id: int, qty: int) -> None:
    if qty <= 0:
        return
    conn.execute(
        "UPDATE products SET stock = stock + ? WHERE id = ?",
        (qty, product_id),
    )
    conn.execute(
        """
        UPDATE warehouse_parts
        SET qty = qty + ?, updated_at = ?
        WHERE shop_product_id = ?
        """,
        (qty, utc_stamp(), product_id),
    )


def deduct_order_stock(conn: sqlite3.Connection, order_id: int) -> None:
    for item in get_order_line_items(conn, order_id):
        conn.execute(
            "UPDATE products SET stock = stock - ? WHERE id = ? AND stock >= ?",
            (int(item["quantity"]), int(item["product_id"]), int(item["quantity"])),
        )


def apply_status_side_effects(
    conn: sqlite3.Connection, order_id: int, old_status: str, new_status: str
) -> str | None:
    if new_status == old_status:
        return None
    if new_status == "Storniert" and old_status != "Storniert":
        restock_order(conn, order_id)
        return "cancelled"
    if old_status == "Storniert" and new_status != "Storniert":
        deduct_order_stock(conn, order_id)
    if new_status == "Versendet" and old_status != "Versendet":
        return "shipped"
    if new_status == "In Bearbeitung" and old_status != "In Bearbeitung":
        return "progress"
    return None


def _order_total_chf(conn: sqlite3.Connection, order_id: int) -> float:
    totals = order_shipment_totals(conn, order_id)
    row = conn.execute(
        "SELECT shipping_chf, discount_chf FROM orders WHERE id = ?", (order_id,)
    ).fetchone()
    discount = float((row["discount_chf"] if row else 0) or 0)
    goods = max(0.0, float(totals["value_chf"]) - discount)
    return goods + float((row["shipping_chf"] if row else 0) or 0)


def mark_order_paid(order_id: int, provider: str, ref: str, capture: str) -> bool:
    with get_db() as conn:
        row = conn.execute(
            "SELECT id, status, payment_status, customer_id FROM orders WHERE id = ?",
            (order_id,),
        ).fetchone()
        if row is None:
            return False
        if (row["payment_status"] or "") == "paid":
            return True
        if (row["status"] or "") == "Storniert":
            return False
        conn.execute(
            """
            UPDATE orders SET
                status = ?, payment_status = ?, payment_provider = ?,
                payment_ref = ?, payment_capture = ?
            WHERE id = ?
            """,
            ("Bestätigt", "paid", provider, ref or "", capture or "", order_id),
        )
        redeem_coupon_for_order(conn, order_id)
        process_new_order(conn, order_id, row["customer_id"])
        conn.commit()
    notify_customer(order_id, "confirm")
    # Immer Archiv + Backup-Queue (Gast und registriert)
    try:
        order = get_order(order_id)
        if order:
            save_order_documents(order, LEGAL)
    except Exception:
        pass
    try:
        issue_job_sheet(order_id)
    except Exception:
        pass
    try:
        from print_queue import enqueue_order_docs

        with get_db() as conn:
            enqueue_order_docs(conn, order_id)
            conn.commit()
    except Exception:
        pass
    return True


@dataclass
class RefundOutcome:
    ok: bool
    code: str
    refund_id: str = ""
    amount_chf: float = 0.0
    provider: str = ""
    detail: str = ""


def _order_refunded_chf(order: dict) -> float:
    try:
        return float(order.get("refunded_chf") or 0)
    except (TypeError, ValueError):
        return 0.0


def compute_return_refund_chf(
    conn: sqlite3.Connection,
    order_id: int,
    returned_lines: list[tuple[int, int, str, float]],
) -> float:
    """Erstattungsbetrag aus retournierten Positionen (+ Versand wenn komplette Retoure)."""
    items = get_order_line_items(conn, order_id)
    total = _order_total_chf(conn, order_id)
    row = conn.execute(
        "SELECT shipping_chf, refunded_chf FROM orders WHERE id = ?",
        (order_id,),
    ).fetchone()
    already = float(row["refunded_chf"] or 0) if row else 0.0
    remaining = max(total - already, 0.0)
    if remaining <= 0 or not returned_lines:
        return 0.0

    returned_qty: dict[int, int] = {}
    goods = 0.0
    for product_id, qty, _name, unit_price in returned_lines:
        returned_qty[int(product_id)] = returned_qty.get(int(product_id), 0) + int(qty)
        goods += float(unit_price or 0) * int(qty)

    complete = bool(items) and all(
        returned_qty.get(int(item["product_id"]), 0) >= int(item["quantity"] or 0)
        for item in items
    )
    target = remaining if complete else goods
    return min(max(target, 0.0), remaining)


def refund_if_paid(order: dict, amount_chf: float | None = None) -> RefundOutcome:
    status = (order.get("payment_status") or "")
    if status not in ("paid", "partial_refund"):
        return RefundOutcome(False, "unbezahlt")
    provider = (order.get("payment_provider") or "").strip()
    capture = (order.get("payment_capture") or "").strip()
    order_id = int(order["id"])
    if not capture:
        return RefundOutcome(False, "keine-referenz", provider=provider)
    try:
        with get_db() as conn:
            total = _order_total_chf(conn, order_id)
        already = _order_refunded_chf(order)
        remaining = max(total - already, 0.0)
        if remaining <= 0:
            return RefundOutcome(False, "bereits-erstattet", provider=provider)
        refund_chf = remaining if amount_chf is None else min(float(amount_chf), remaining)
        if refund_chf <= 0:
            return RefundOutcome(False, "betrag-0", provider=provider)

        refund_id = ""
        if provider == "stripe":
            refund_id = stripe_refund(capture, refund_chf)
        elif provider == "paypal":
            info = paypal_refund(capture, refund_chf)
            refund_id = info.get("id") or ""
        else:
            return RefundOutcome(False, "kein-anbieter", provider=provider)

        new_refunded = already + refund_chf
        new_pay = "refunded" if new_refunded >= total - 0.01 else "partial_refund"
        with get_db() as conn:
            conn.execute(
                """
                UPDATE orders SET payment_status = ?, refunded_chf = ?, last_refund_id = ?
                WHERE id = ?
                """,
                (new_pay, new_refunded, refund_id or None, order_id),
            )
            conn.commit()
        label = "PayPal" if provider == "paypal" else "Stripe"
        return RefundOutcome(
            True,
            "ok",
            refund_id=refund_id,
            amount_chf=refund_chf,
            provider=provider,
            detail=f"{label}: {refund_chf:.2f} CHF zurückerstattet",
        )
    except Exception as exc:  # noqa: BLE001
        return RefundOutcome(False, f"fehler: {exc}", provider=provider)


def refund_if_paid_code(order: dict, amount_chf: float | None = None) -> str:
    """Kurzer Status-Code für Erstattungen."""
    return refund_if_paid(order, amount_chf).code



def notify_customer(order_id: int, kind: str, **extra) -> tuple[Path | None, str]:
    order = get_order(order_id)
    if order is None:
        return None, "keine-bestellung"
    to_addr = (order.get("guest_email") or order.get("customer_email") or "").strip()
    if not to_addr or "@" not in to_addr:
        return None, "keine-email"
    country = order.get("ship_country") or order.get("customer_country") or ""
    abroad = is_abroad_country(country)
    customs_bytes = None
    if abroad and kind == "confirm":
        try:
            customs = get_customs_document(order_id)
            if customs:
                customs_bytes = build_customs_pdf(order, customs, LEGAL)
        except Exception:
            customs_bytes = None
    return send_customer_mail(
        order_id,
        to_addr,
        kind,
        names=order.get("product_name") or "Panel",
        names_en=_order_names_en(order),
        tracking=order.get("tracking_number") or "—",
        post_url=post_tracking_url(order.get("tracking_number")),
        order=extra.get("order") or order,
        seller=extra.get("seller") or LEGAL,
        abroad=abroad,
        country=country,
        customs_pdf=customs_bytes,
        return_detail=extra.get("return_detail") or "",
    )


def _order_names_en(order: dict) -> str:
    parts = []
    for item in order.get("lines") or []:
        extra = product_en(int(item["product_id"]))
        parts.append(f"{extra.get('name') or item['name']} ×{item['quantity']}")
    return ", ".join(parts) or (order.get("product_name") or "Panel")


def order_barcode(order_id: int) -> str:
    return order_number(order_id)


def parse_order_barcode(raw: str) -> int | None:
    code = re.sub(r"\s+", "", raw or "").upper()
    match = re.fullmatch(r"K0*\d+A0*([1-9]\d{0,8})", code)
    if match:
        return int(match.group(1))
    match = re.fullmatch(r"(?:ORD|A)-?0*([1-9]\d{0,8})", code)
    if match:
        return int(match.group(1))
    if re.fullmatch(r"[1-9]\d{0,4}", code):
        return int(code)
    return None


def lookup_guest_order(
    conn: sqlite3.Connection, email: str, code: str
) -> tuple[dict | None, str]:
    """Gast-Bestellung per E-Mail + Auftragsnummer/Barcode."""
    from delivery_note import order_number

    oid = parse_order_barcode(code)
    if oid is None:
        return None, "Auftragsnummer nicht erkannt — z. B. A000045 oder Barcode vom Lieferschein."

    order = get_order(int(oid))
    if order is None:
        return None, f"Bestellung {order_number(int(oid))} nicht gefunden."

    email_norm = (email or "").strip().lower()
    order_email = (
        order.get("guest_email") or order.get("customer_email") or ""
    ).strip().lower()
    if not order_email or order_email != email_norm:
        return None, "E-Mail passt nicht zu dieser Bestellung."

    return order, ""


def issue_job_sheet(order_id: int) -> tuple[Path | None, str]:
    order = get_order(order_id)
    if order is None:
        return None, "keine-bestellung"
    save_order_documents(order, LEGAL)
    pdf = build_delivery_note_pdf(order, LEGAL)
    customs = get_customs_document(order_id)
    zoll = build_customs_pdf(order, customs, LEGAL) if customs else None
    to_addr = (LEGAL.get("email") or "").strip()
    if not to_addr or "@" not in to_addr:
        from mailer import PRINT_DIR

        PRINT_DIR.mkdir(parents=True, exist_ok=True)
        path = PRINT_DIR / f"LS-{order['order_number']}.pdf"
        path.write_bytes(pdf)
        if zoll:
            (PRINT_DIR / f"CN-{order['order_number']}.pdf").write_bytes(zoll)
        return path, "datei"
    how = send_shop_delivery_note(to_addr, order, pdf, zoll)
    return None, how


def mark_order_started(order_id: int) -> tuple[bool, str, str]:
    with get_db() as conn:
        row = conn.execute(
            "SELECT id, status FROM orders WHERE id = ?", (order_id,)
        ).fetchone()
        if row is None:
            return False, "Bestellung nicht gefunden.", ""
        status = row["status"] or ""
        if status == "Storniert":
            return False, "Bestellung ist storniert.", ""
        if status in ("Verpackt", "Versendet"):
            return False, f"#{order_id} ist schon {status} — Fertigung nicht mehr nötig.", ""
        if status == "In Bearbeitung":
            return True, "already", ""
        if status not in ("Bestätigt", "Zahlung ausstehend"):
            return False, f"Status «{status}» kann nicht auf Fertigung gesetzt werden.", ""
        mail_kind = apply_status_side_effects(conn, order_id, status, "In Bearbeitung")
        conn.execute(
            "UPDATE orders SET status = ? WHERE id = ?",
            ("In Bearbeitung", order_id),
        )
        conn.commit()
    mail_how = ""
    if mail_kind:
        _, mail_how = notify_customer(order_id, mail_kind)
    return True, "started", mail_how


def mark_order_packed(order_id: int) -> tuple[bool, str, str]:
    with get_db() as conn:
        row = conn.execute(
            "SELECT id, status FROM orders WHERE id = ?", (order_id,)
        ).fetchone()
        if row is None:
            return False, "Bestellung nicht gefunden.", ""
        status = row["status"] or ""
        if status == "Storniert":
            return False, "Bestellung ist storniert.", ""
        if status == "Verpackt":
            return True, "already", ""
        if status == "Versendet":
            return False, "Ist schon versendet.", ""
        if status == "Bestätigt":
            apply_status_side_effects(conn, order_id, status, "In Bearbeitung")
            conn.execute(
                "UPDATE orders SET status = ? WHERE id = ?",
                ("In Bearbeitung", order_id),
            )
            status = "In Bearbeitung"
        if status != "In Bearbeitung":
            return False, "Erst Fertigung starten (In Bearbeitung), dann Verpackt.", ""
        apply_status_side_effects(conn, order_id, status, "Verpackt")
        try:
            from label_queue import enqueue_label_for_packed

            enqueue_label_for_packed(conn, order_id, reason="verpackt")
        except Exception:
            # Fallback: alte Datei-Simulation
            try:
                drucke_etikett(conn, order_id, reason="verpackt")
            except Exception:
                pass
        conn.execute(
            "UPDATE orders SET status = ? WHERE id = ?",
            ("Verpackt", order_id),
        )
        conn.commit()
    return True, "packed", ""


def mark_order_shipped(order_id: int, tracking: str) -> tuple[bool, str, str]:
    tracking = re.sub(r"\s+", "", tracking or "").strip()
    if len(tracking) < 6:
        return False, "Sendungsnummer zu kurz (mindestens 6 Zeichen).", ""
    if parse_order_barcode(tracking) is not None and tracking.upper()[:1] in "OKA":
        if tracking.upper().startswith(("ORD", "K", "A")):
            return False, "Das ist ein Auftrags-Barcode, keine Post-Sendungsnummer.", ""
    post_state = lookup_swiss_post_tracking(tracking)
    with get_db() as conn:
        taken = conn.execute(
            """
            SELECT id FROM orders
            WHERE tracking_number = ? AND id != ? AND COALESCE(status, '') != 'Storniert'
            """,
            (tracking, order_id),
        ).fetchone()
        if taken:
            return False, f"Sendungsnummer schon bei Auftrag #{taken['id']} gespeichert.", ""
        row = conn.execute(
            "SELECT id, status FROM orders WHERE id = ?", (order_id,)
        ).fetchone()
        if row is None:
            return False, "Bestellung nicht gefunden.", ""
        if (row["status"] or "") == "Storniert":
            return False, "Bestellung ist storniert.", ""
        if post_state == "active" and (row["status"] or "") != "Versendet":
            return (
                False,
                "Diese Nummer ist bei der Post schon einer Sendung zugeordnet "
                "(Track & Trace hat einen Treffer). Bitte das neue Etikett vom Schalter scannen.",
                "",
            )
        old_status = row["status"]
        mail_kind = apply_status_side_effects(conn, order_id, old_status, "Versendet")
        ensure_shipped_at_column(conn)
        conn.execute(
            "UPDATE orders SET status = ?, tracking_number = ?, shipped_at = ? WHERE id = ?",
            ("Versendet", tracking, utc_stamp(), order_id),
        )
        conn.commit()
    mail_how = ""
    if mail_kind:
        _, mail_how = notify_customer(order_id, mail_kind)
    return True, tracking, mail_how


def customer_may_cancel(order: dict) -> bool:
    if order.get("status") not in CANCELLABLE_STATUSES:
        return False
    oid = order.get("customer_id")
    cid = session.get("customer_id")
    if cid and oid and int(oid) == int(cid):
        return True
    guest_ids = session.get("guest_order_ids") or []
    return int(order["id"]) in {int(x) for x in guest_ids}


def customer_may_see_order(order: dict) -> bool:
    if session.get("admin_ok"):
        return True
    oid = order.get("customer_id")
    cid = session.get("customer_id")
    if cid and oid and int(oid) == int(cid):
        return True
    guest_ids = session.get("guest_order_ids") or []
    return int(order["id"]) in {int(x) for x in guest_ids}


def remember_guest_order(order_id: int) -> None:
    ids = [int(x) for x in (session.get("guest_order_ids") or [])]
    if int(order_id) not in ids:
        ids.append(int(order_id))
    session["guest_order_ids"] = ids[-40:]


def sync_open_orders_for_customer(conn: sqlite3.Connection, customer_id: int) -> None:
    """Adresse auf offene Bestellungen übernehmen und Zoll prüfen."""
    orders = conn.execute(
        """
        SELECT id FROM orders
        WHERE customer_id = ? AND status NOT IN ('Versendet', 'Storniert')
        """,
        (customer_id,),
    ).fetchall()
    for row in orders:
        snapshot_customer_address_on_order(conn, row["id"], customer_id)
        apply_shipping_cost(conn, row["id"])
        create_customs_document(conn, row["id"], replace=True)


def ensure_shop_customer(
    conn: sqlite3.Connection,
    email: str,
    name: str,
    street: str,
    city: str,
    country: str,
) -> int:
    """Gast oder Konto: immer dasselbe Kundenkonto pro E-Mail (Shop-Sync)."""
    email = (email or "").strip().lower()
    row = conn.execute(
        "SELECT id, password_hash FROM customers WHERE email = ?",
        (email,),
    ).fetchone()
    if row:
        # Adresse aktualisieren — Passwort (falls vorhanden) bleibt
        conn.execute(
            "UPDATE customers SET name = ?, street = ?, city = ?, country = ? WHERE id = ?",
            (name, street, city, country, row["id"]),
        )
        return int(row["id"])
    created = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    cur = conn.execute(
        "INSERT INTO customers (email, name, password_hash, street, city, country, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (email, name, None, street, city, country, created),
    )
    return int(cur.lastrowid)


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("admin_ok"):
            return redirect(url_for("admin_login", next=request.path))
        return view(*args, **kwargs)

    return wrapped


def admin_or_scan_token(view):
    """Admin-Login oder Montage-/Versand-Scanner-Token (Hintergrund-Helper)."""

    @wraps(view)
    def wrapped(*args, **kwargs):
        if session.get("admin_ok") or _request_scan_token_ok():
            return view(*args, **kwargs)
        wants_json = request.is_json or "application/json" in (request.headers.get("Accept") or "")
        if wants_json:
            return {"ok": False, "error": "Nicht angemeldet."}, 401
        return redirect(url_for("admin_login", next=request.path))

    return wrapped


@app.before_request
def pick_lang():
    lang = (request.args.get("lang") or "").lower()
    if lang in LANGS:
        session["lang"] = lang
    stored = session.get("lang")
    g.lang = stored if stored in LANGS else "de"


@app.route("/lang/<code>")
def set_language(code: str):
    if code in LANGS:
        session["lang"] = code
    nxt = request.referrer or url_for("index")
    return redirect(nxt)


@app.context_processor
def inject_globals():
    customer = current_customer()
    order_count = 0
    support_unread = 0
    admin_support_unread = 0
    customer_returns_count = 0
    admin_returns_unread = 0
    with get_db() as conn:
        if customer:
            order_count = conn.execute(
                "SELECT COUNT(*) FROM orders WHERE customer_id = ?",
                (customer["id"],),
            ).fetchone()[0]
            support_unread = count_customer_unread(conn, int(customer["id"]))
            customer_returns_count = count_customer_returns(
                conn, int(customer["id"]), (customer["email"] or "")
            )
        if session.get("admin_ok"):
            admin_support_unread = count_admin_open(conn)
            admin_returns_unread = count_returns_unread(conn)
    return {
        "current_customer": customer,
        "customer_order_count": order_count,
        "support_unread": support_unread,
        "customer_returns_count": customer_returns_count,
        "admin_support_unread": admin_support_unread,
        "admin_returns_unread": admin_returns_unread,
        "cart_count": cart_count(),
        "product_name": SHOP_NAME,
        "production_days": PRODUCTION_DAYS,
        "shipping_days": SHIPPING_DAYS,
        "delivery_zones": DELIVERY_ZONES,
        "country_choices": COUNTRY_CHOICES,
        "product_price_chf": PRODUCT_PRICE_CHF,
        "admin_logged_in": bool(session.get("admin_ok")),
        "mockup_styles": MOCKUP_STYLES,
        "t": t,
        "lang": current_lang(),
        "status_label": status_label,
        "product_en": product_en,
        "catalog_kind": "panel",
        "legal": LEGAL,
        "stripe_ready": stripe_ready(),
        "paypal_ready": paypal_ready(),
        "pcb_nav": PCB_NAV,
        "sales_open": SALES_OPEN,
        "product_can_buy": product_can_buy,
        "product_is_coming_soon": product_is_coming_soon,
        "product_sold_per_piece": product_sold_per_piece,
        "address_complete": address_complete(customer),
        "order_barcode": order_barcode,
        "job_barcode": job_barcode,
        "customer_number": customer_number,
        "order_number": order_number,
        "barcode_svg": barcode_svg,
        "post_tracking_url": post_tracking_url,
    }


@app.route("/robots.txt")
def robots_txt():
    return Response(
        "User-agent: *\nDisallow: /admin\nDisallow: /admin/\n",
        mimetype="text/plain",
    )


@app.route("/api/lieferzeit")
def api_lieferzeit():
    country = request.args.get("country", "")
    cart = cart_contents(country)
    weight = cart["weight_kg"] if cart["lines"] else 1.0
    data = estimate_delivery(country, weight)
    data["product_price_chf"] = PRODUCT_PRICE_CHF
    data["product_price_text"] = f"{format_chf(PRODUCT_PRICE_CHF)} CHF"
    by_product = {}
    for product in get_products():
        w = float(product["customs_weight_kg"] or 1.0)
        ship = shipping_chf_for(country, w)
        total = float(product["price_eur"] or 0) + ship
        by_product[str(product["id"])] = {
            "shipping_chf": ship,
            "shipping_text": f"{format_chf(ship)} CHF",
            "total_chf": total,
            "total_text": f"{format_chf(total)} CHF",
        }
    data["by_product"] = by_product
    data["cart_shipping_chf"] = cart["shipping_chf"]
    data["cart_shipping_text"] = f"{format_chf(cart['shipping_chf'])} CHF"
    data["cart_discount_chf"] = cart.get("discount_chf") or 0
    data["cart_discount_text"] = f"-{format_chf(cart['discount_chf'])} CHF" if cart.get("discount_chf") else ""
    data["cart_total_chf"] = cart["total_chf"]
    data["cart_total_text"] = f"{format_chf(cart['total_chf'])} CHF"
    data["cart_weight_kg"] = cart["weight_kg"]
    data["total_chf"] = PRODUCT_PRICE_CHF + float(data["shipping_chf"])
    data["total_text"] = f"{format_chf(data['total_chf'])} CHF"
    data["cart_pkg_text"] = t("cart_pkg", text=data["cart_shipping_text"])
    return jsonify(data)


def _shop_country() -> str:
    customer = current_customer()
    return (customer["country"] if customer else DEFAULT_COUNTRY) or DEFAULT_COUNTRY


@app.route("/")
def index():
    return _catalog_page("panel")


@app.route("/mip")
@app.route("/mip-panel")
def shop_mip():
    return _catalog_page("mip")


@app.route("/3d")
@app.route("/3d-druck")
def shop_3d():
    return _catalog_page("3d")


@app.route("/zubehoer")
@app.route("/zubehoer-shop")
def shop_zubehoer():
    return _catalog_page("accessory")


@app.route("/pcb")
@app.route("/leiterplatten")
def shop_pcb():
    return _catalog_page("pcb")


@app.route("/herstellung")
@app.route("/manufacturing")
def shop_herstellung():
    with get_db() as conn:
        settings = mfg_get_settings(conn)
        galleries = mfg_list_galleries(conn, visible_only=True)
    page, galleries_loc = mfg_localize_page(settings, galleries, current_lang())
    return render_template(
        "herstellung.html",
        page=page,
        galleries=galleries_loc,
        catalog_kind="herstellung",
    )


def _sort_catalog(products: list, order: list[int]) -> list:
    rank = {pid: i for i, pid in enumerate(order)}
    return sorted(products, key=lambda p: rank.get(p["id"], 999))


def _catalog_page(kind: str):
    q = (request.args.get("q") or "").strip().lower()
    products = localize_products(get_products())
    if q:
        products = [
            p
            for p in products
            if q in (p["name"] or "").lower()
            or q in (p["code"] or "").lower()
            or q in (p["description"] or "").lower()
        ]

    def _cat(p) -> str:
        return (p.get("category") or "panel")

    panel_products = []
    mip_products = []
    print_products = []
    accessory_products = []
    pcb_products = []
    if kind == "3d":
        print_products = [p for p in products if _cat(p) == "3d"]
    elif kind == "mip":
        mip_products = _sort_catalog(
            [p for p in products if _cat(p) == "mip"], MIP_DISPLAY_ORDER
        )
    elif kind == "accessory":
        accessory_products = [p for p in products if _cat(p) == "accessory"]
    elif kind == "pcb":
        pcb_products = _sort_catalog(
            [p for p in products if _cat(p) == "pcb"], PCB_DISPLAY_ORDER
        )
    else:
        panel_products = [p for p in products if _cat(p) == "panel"]
    customer = current_customer()
    default_country = _shop_country()
    delivery = estimate_delivery(default_country)
    return render_template(
        "index.html",
        products=products,
        panel_products=panel_products,
        mip_products=mip_products,
        print_products=print_products,
        accessory_products=accessory_products,
        pcb_products=pcb_products,
        catalog_kind=kind,
        delivery=delivery,
        default_country=default_country,
        delivery_zones=DELIVERY_ZONES,
        customs_hs_code=PRODUCT_CUSTOMS_HS_CODE,
        search_q=request.args.get("q") or "",
        mockup_style=mockup_style,
    )


@app.route("/produkt/<int:product_id>")
def produkt(product_id: int):
    product = get_product(product_id)
    if product is None:
        flash(t("flash_notfound"), "error")
        return redirect(url_for("index"))
    if int(product["visible"] or 1) != 1:
        flash(t("flash_hidden"), "error")
        return redirect(url_for("index"))
    cat = (dict(product).get("category") or "panel")
    product = localize_product(product)
    default_country = _shop_country()
    ship = shipping_chf_for(default_country, float(product["customs_weight_kg"] or 1.0))
    delivery = estimate_delivery(default_country, float(product["customs_weight_kg"] or 1.0))
    with get_db() as conn:
        notify_count = pending_count(conn, product_id)
    back = (
        "shop_3d"
        if cat == "3d"
        else "shop_mip"
        if cat == "mip"
        else "shop_zubehoer"
        if cat == "accessory"
        else "shop_pcb"
        if cat == "pcb"
        else "index"
    )
    return render_template(
        "produkt.html",
        product=product,
        details=panel_details(product_id),
        mockup=mockup_style(product["code"]),
        default_country=default_country,
        ship=ship,
        delivery=delivery,
        related_products=related_shop_products(product_id, cat),
        notify_count=notify_count,
        customs_hs_code=PRODUCT_CUSTOMS_HS_CODE,
        back_catalog=back,
        assembly=assembly_guide(product_id),
    )


@app.route("/produkt/<int:product_id>/benachrichtigen", methods=["POST"])
def produkt_stock_notify(product_id: int):
    product = get_product(product_id)
    if product is None or int(product["visible"] or 1) != 1:
        flash(t("flash_notfound"), "error")
        return redirect(url_for("index"))
    email = (request.form.get("email") or "").strip()
    if not email and current_customer():
        email = (current_customer()["email"] or "").strip()
    with get_db() as conn:
        ok, code = subscribe(conn, product_id, email, lang=current_lang())
        conn.commit()
    if not ok:
        flash(t("notify_invalid"), "error")
    else:
        flash(t("notify_ok"), "success")
    return redirect(url_for("produkt", product_id=product_id))


@app.route("/warenkorb")
def warenkorb():
    country = request.args.get("country") or _shop_country()
    cart = cart_contents(country)
    delivery = estimate_delivery(country, cart["weight_kg"] or 1.0)
    return render_template(
        "warenkorb.html",
        cart=cart,
        default_country=country,
        delivery=delivery,
    )


def _sales_closed_redirect():
    flash(t("sales_soon"), "error")
    return redirect(request.referrer or url_for("index"))


@app.route("/warenkorb/add", methods=["POST"])
def warenkorb_add():
    if not SALES_OPEN:
        return _sales_closed_redirect()
    product_id = request.form.get("product_id", type=int)
    qty = request.form.get("qty", type=int) or 1
    if not product_in_shop(product_id) or qty < 1:
        flash(t("flash_invalid"), "error")
        return redirect(url_for("index"))
    product = get_product(product_id)
    if product is None or int(product["visible"] or 1) != 1:
        flash(t("flash_notfound"), "error")
        return redirect(url_for("index"))
    if product_is_coming_soon(product):
        flash(t("coming_soon"), "error")
        return redirect(request.referrer or url_for("index"))
    if product["stock"] <= 0:
        flash(t("flash_sold", name=localize_product(product)["name"]), "error")
        return redirect(url_for("index"))
    mapping = cart_map()
    mapping[product_id] = min(mapping.get(product_id, 0) + qty, int(product["stock"]))
    save_cart(mapping)
    flash(t("flash_added", name=localize_product(product)["name"]), "success")
    next_url = request.form.get("next") or url_for("warenkorb")
    return redirect(next_url)


@app.route("/warenkorb/coupon", methods=["POST"])
def warenkorb_apply_coupon():
    code = normalize_code(request.form.get("coupon_code") or "")
    country = request.form.get("country") or _shop_country()
    set_applied_coupon(None)
    cart = cart_contents(country)
    if not code:
        flash(t("coupon_removed"), "info")
        return redirect(url_for("warenkorb", country=country))
    if not cart["lines"]:
        flash(t("flash_empty"), "error")
        return redirect(url_for("warenkorb"))
    with get_db() as conn:
        _, discount, err = validate_coupon(conn, code, cart["lines"], cart["goods_chf"])
    if err:
        flash(t(err), "error")
    else:
        set_applied_coupon(code)
        flash(t("coupon_applied", code=code, amount=format_chf(discount)), "success")
    return redirect(url_for("warenkorb", country=country))


@app.route("/warenkorb/coupon/remove", methods=["POST"])
def warenkorb_remove_coupon():
    set_applied_coupon(None)
    flash(t("coupon_removed"), "info")
    return redirect(url_for("warenkorb"))


@app.route("/warenkorb/update", methods=["POST"])
def warenkorb_update():
    mapping = cart_map()
    product_id = request.form.get("product_id", type=int)
    qty = request.form.get("qty", type=int)
    if product_id not in mapping:
        return redirect(url_for("warenkorb"))
    if qty is None or qty <= 0:
        mapping.pop(product_id, None)
    else:
        product = get_product(product_id)
        stock = int(product["stock"]) if product else qty
        mapping[product_id] = min(qty, max(stock, 0))
    save_cart(mapping)
    return redirect(url_for("warenkorb"))


@app.route("/kaufen", methods=["POST"])
def kaufen():
    """Kompatibilität: einzeln kaufen legt ins Warenkorb und geht zum Checkout."""
    if not SALES_OPEN:
        return _sales_closed_redirect()
    product_id = request.form.get("product_id", type=int)
    if not product_in_shop(product_id):
        flash("Ungültiges Produkt.", "error")
        return redirect(url_for("index"))
    mapping = cart_map()
    product = get_product(product_id)
    if product is None or int(product["visible"] or 1) != 1 or int(product["stock"] or 0) <= 0 or product_is_coming_soon(product):
        flash(t("flash_sold", name=localize_product(product)["name"] if product else "") if product and not product_is_coming_soon(product) else t("coming_soon"), "error")
        return redirect(url_for("index"))
    mapping[product_id] = min(mapping.get(product_id, 0) + 1, int(product["stock"]))
    save_cart(mapping)
    return redirect(url_for("checkout"))


def _start_provider_payment(order_id: int, payment: str, email: str, description: str):
    with get_db() as conn:
        total = _order_total_chf(conn, order_id)
    if total <= 0:
        raise RuntimeError("Betrag 0")
    if payment == "paypal":
        url, paypal_id = create_paypal_order(order_id, total, description)
        with get_db() as conn:
            conn.execute(
                """
                UPDATE orders SET payment_provider = ?, payment_ref = ?, payment_status = ?
                WHERE id = ?
                """,
                ("paypal", paypal_id, "pending", order_id),
            )
            conn.commit()
        return url
    url, session_id, intent = create_stripe_session(order_id, total, email, description)
    with get_db() as conn:
        conn.execute(
            """
            UPDATE orders SET payment_provider = ?, payment_ref = ?, payment_capture = ?,
                payment_status = ?
            WHERE id = ?
            """,
            ("stripe", session_id, intent or "", "pending", order_id),
        )
        conn.commit()
    return url


@app.route("/checkout", methods=["GET", "POST"])
def checkout():
    if not SALES_OPEN:
        return _sales_closed_redirect()
    expire_stale_unpaid_orders()
    customer = current_customer()
    default_country = _shop_country()
    if request.method == "POST":
        name = (request.form.get("name") or "").strip()
        email = (request.form.get("email") or "").strip().lower()
        street = (request.form.get("street") or "").strip()
        city = (request.form.get("city") or "").strip()
        country = (request.form.get("country") or "").strip()
        payment = (request.form.get("payment") or "").strip()
        cart = cart_contents(country)
        if not cart["lines"]:
            flash(t("flash_empty"), "error")
            return redirect(url_for("warenkorb"))
        if cart.get("coupon_error"):
            flash(t(cart["coupon_error"]), "error")
            set_applied_coupon(None)
            return redirect(url_for("warenkorb", country=country))
        if not name or not street or not city or not country:
            flash(t("flash_addr"), "error")
            return redirect(url_for("checkout"))
        if not email or "@" not in email:
            flash(t("flash_email_need"), "error")
            return redirect(url_for("checkout"))
        if request.form.get("accept_agb") != "1":
            flash(t("flash_agb"), "error")
            return redirect(url_for("checkout"))
        if payment not in ("paypal", "gratis"):
            flash(t("flash_pay_fail"), "error")
            return redirect(url_for("checkout"))
        if payment == "gratis" and float(cart["total_chf"] or 0) > 0:
            flash(t("flash_pay_fail"), "error")
            return redirect(url_for("checkout"))
        if payment == "paypal" and not paypal_ready():
            flash(t("flash_pay_fail"), "error")
            return redirect(url_for("checkout"))

        with get_db() as conn:
            for line in cart["lines"]:
                p = conn.execute(
                    "SELECT id, name, stock, coming_soon FROM products WHERE id = ?",
                    (line["product"]["id"],),
                ).fetchone()
                if p is None or int(p["coming_soon"] or 0) == 1 or p["stock"] < line["qty"]:
                    flash(
                        t("coming_soon")
                        if p is not None and int(p["coming_soon"] or 0) == 1
                        else f"Nicht genug Lager für «{line['product']['name']}».",
                        "error",
                    )
                    return redirect(url_for("warenkorb"))

            customer_id = session.get("customer_id")
            if not customer_id:
                customer_id = ensure_shop_customer(conn, email, name, street, city, country)
            else:
                conn.execute(
                    """
                    UPDATE customers SET name=?, street=?, city=?, country=?
                    WHERE id=?
                    """,
                    (name, street, city, country, customer_id),
                )

            first_pid = cart["lines"][0]["product"]["id"]
            created = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
            pay_label = "PayPal" if payment == "paypal" else (
                "Gratis / Test" if payment == "gratis" else "Visa / Mastercard"
            )
            cur = conn.execute(
                """
                INSERT INTO orders (
                    product_id, customer_id, status, created_at,
                    payment_method, guest_email, payment_status
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    first_pid,
                    customer_id,
                    "Zahlung ausstehend",
                    created,
                    pay_label,
                    email,
                    "pending",
                ),
            )
            order_id = cur.lastrowid
            for line in cart["lines"]:
                pid = line["product"]["id"]
                qty = line["qty"]
                conn.execute(
                    """
                    INSERT INTO order_items (
                        order_id, product_id, quantity, unit_price_chf, weight_kg, name
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        order_id,
                        pid,
                        qty,
                        float(line["product"]["price_eur"]),
                        float(line["product"]["customs_weight_kg"] or 1.0),
                        line["product"]["name"],
                    ),
                )
            apply_ship_address(conn, order_id, name, street, city, country)
            apply_shipping_cost(conn, order_id)
            if cart.get("coupon_code") and cart.get("discount_chf"):
                conn.execute(
                    """
                    UPDATE orders SET coupon_code = ?, discount_chf = ?
                    WHERE id = ?
                    """,
                    (
                        cart["coupon_code"],
                        float(cart["discount_chf"]),
                        order_id,
                    ),
                )
            for line in cart["lines"]:
                cur = conn.execute(
                    """
                    UPDATE products SET stock = stock - ?
                    WHERE id = ? AND stock >= ?
                    """,
                    (int(line["qty"]), int(line["product"]["id"]), int(line["qty"])),
                )
                if cur.rowcount != 1:
                    conn.rollback()
                    flash(f"Nicht genug Lager für «{line['product']['name']}».", "error")
                    return redirect(url_for("warenkorb"))
            conn.commit()

        remember_guest_order(order_id)
        if payment == "gratis":
            mark_order_paid(order_id, "test", "gratis", "")
            save_cart({})
            flash("Bestellung im Auftragseingang. Status noch nicht in Bearbeitung.", "success")
            return redirect(url_for("bestellung", order_id=order_id))
        names = ", ".join(
            f"{line['product']['name']} ×{line['qty']}" for line in cart["lines"]
        )
        try:
            pay_url = _start_provider_payment(order_id, payment, email, names)
        except Exception:  # noqa: BLE001
            _cancel_unpaid_order(order_id)
            flash(t("flash_pay_fail"), "error")
            return redirect(url_for("checkout"))
        return redirect(pay_url)

    cart = cart_contents(default_country)
    if not cart["lines"]:
        flash("Warenkorb ist leer.", "error")
        return redirect(url_for("warenkorb"))
    for line in cart["lines"]:
        if int(line["product"]["stock"] or 0) < int(line["qty"]):
            flash(f"Nicht genug Lager für «{line['product']['name']}».", "error")
            return redirect(url_for("warenkorb"))
    return render_template(
        "checkout.html",
        cart=cart,
        customer=customer,
        default_country=default_country,
        delivery=estimate_delivery(default_country, cart["weight_kg"] or 1.0),
        customs_hs_code=PRODUCT_CUSTOMS_HS_CODE,
    )


@app.route("/checkout/fertig")
def checkout_fertig():
    if not SALES_OPEN:
        return _sales_closed_redirect()
    provider = (request.args.get("provider") or "").strip()
    order_id = request.args.get("order", type=int) or 0
    try:
        if provider == "stripe":
            sid = (request.args.get("session_id") or "").strip()
            if not sid:
                raise RuntimeError("session")
            info = stripe_session_paid(sid)
            if not info.get("paid"):
                flash(t("pay_awaiting"), "error")
                return redirect(url_for("warenkorb"))
            order_id = int(info["order_id"] or order_id)
            ok = mark_order_paid(
                order_id, "stripe", info.get("session_id") or sid, info.get("payment_intent") or ""
            )
        elif provider == "paypal":
            token = (request.args.get("token") or "").strip()
            if not token:
                raise RuntimeError("token")
            info = capture_paypal_order(token)
            if not info.get("paid"):
                flash(t("pay_awaiting"), "error")
                return redirect(url_for("warenkorb"))
            order_id = int(info.get("order_id") or order_id)
            ok = mark_order_paid(
                order_id,
                "paypal",
                info.get("paypal_order_id") or token,
                info.get("capture_id") or "",
            )
        else:
            flash(t("flash_pay_fail"), "error")
            return redirect(url_for("warenkorb"))
    except Exception:  # noqa: BLE001
        flash(t("flash_pay_fail"), "error")
        return redirect(url_for("warenkorb"))
    if not ok or not order_id:
        flash(t("flash_pay_fail"), "error")
        return redirect(url_for("warenkorb"))
    remember_guest_order(order_id)
    save_cart({})
    flash(t("order_ok", id=order_id, mail=t("mail_sent")), "success")
    return redirect(url_for("bestellung", order_id=order_id))


def _cancel_unpaid_order(order_id: int) -> None:
    with get_db() as conn:
        row = conn.execute(
            "SELECT status, payment_status FROM orders WHERE id = ?",
            (order_id,),
        ).fetchone()
        if row is None:
            return
        if (row["payment_status"] or "") == "paid":
            return
        if (row["status"] or "") == "Storniert":
            return
        apply_status_side_effects(conn, order_id, row["status"], "Storniert")
        conn.execute(
            "UPDATE orders SET status = ?, payment_status = ? WHERE id = ?",
            ("Storniert", "cancelled", order_id),
        )
        conn.commit()


def expire_stale_unpaid_orders() -> None:
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=UNPAID_HOLD_MINUTES)
    with get_db() as conn:
        rows = conn.execute(
            """
            SELECT id, created_at FROM orders
            WHERE status = 'Zahlung ausstehend'
              AND COALESCE(payment_status, '') != 'paid'
            """
        ).fetchall()
    for row in rows:
        raw = (row["created_at"] or "").replace(" UTC", "").strip()
        try:
            created = datetime.strptime(raw, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        if created < cutoff:
            _cancel_unpaid_order(int(row["id"]))


@app.route("/checkout/abbruch")
def checkout_abbruch():
    order_id = request.args.get("order", type=int)
    if order_id:
        _cancel_unpaid_order(order_id)
    flash(t("flash_pay_cancel"), "error")
    return redirect(url_for("warenkorb"))


@app.route("/webhooks/stripe", methods=["POST"])
def stripe_webhook():
    payload = request.get_data()
    sig = request.headers.get("Stripe-Signature", "")
    try:
        info = parse_stripe_webhook(payload, sig)
    except Exception:  # noqa: BLE001
        return "invalid", 400
    if not info:
        return "", 200
    mark_order_paid(
        int(info["order_id"]),
        "stripe",
        info.get("session_id") or "",
        info.get("payment_intent") or "",
    )
    return "", 200


@app.route("/bestellung/<int:order_id>")
def bestellung(order_id: int):
    order = get_order(order_id)
    if order is None:
        flash(f"Bestellung #{order_id} wurde nicht gefunden.", "error")
        return redirect(url_for("index"))
    customs = get_customs_document(order_id)
    if order["status"] in TIMELINE_STATUSES:
        status_index = TIMELINE_STATUSES.index(order["status"])
    else:
        status_index = -1
    ship_country = order["ship_country"] or DEFAULT_COUNTRY
    delivery = estimate_delivery(ship_country, order.get("package_weight_kg") or 1.0)
    remember_guest_order(order_id)
    open_return = None
    can_return = False
    with get_db() as conn:
        row = get_open_request_for_order(conn, order_id)
        if row:
            open_return = dict(row)
            open_return["return_items"] = conn.execute(
                "SELECT * FROM return_request_items WHERE request_id = ? ORDER BY id",
                (int(open_return["id"]),),
            ).fetchall()
            from returns import return_ref

            open_return["ref"] = return_ref(int(open_return["id"]))
        can_return = customer_may_request_return(order, conn) and customer_may_see_order(order)
    return render_template(
        "bestellung.html",
        order=order,
        customs=customs,
        delivery=delivery,
        statuses=TIMELINE_STATUSES,
        status_index=status_index,
        can_cancel=customer_may_cancel(order),
        can_invoice=True,
        can_return=can_return,
        open_return=open_return,
        return_reasons=CUSTOMER_RETURN_REASONS,
        post_url=post_tracking_url(order.get("tracking_number")),
    )


@app.route("/bestellung/<int:order_id>/zoll.pdf")
def bestellung_zoll_pdf(order_id: int):
    order = get_order(order_id)
    if order is None:
        flash("Bestellung nicht gefunden.", "error")
        return redirect(url_for("index"))
    customs = get_customs_document(order_id)
    pdf = build_customs_pdf(order, customs, LEGAL)
    if not pdf:
        flash("Für diese Sendung gibt es kein Zollformular (Schweiz).", "error")
        return redirect(url_for("bestellung", order_id=order_id))
    anr = order.get("order_number") or order_number(order_id)
    kind = customs["form_type"] if customs else "CN22"
    return Response(
        pdf,
        mimetype="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{kind}-{anr}.pdf"'},
    )


@app.route("/bestellung/<int:order_id>/stornieren", methods=["POST"])
def bestellung_stornieren(order_id: int):
    order = get_order(order_id)
    if order is None:
        flash("Bestellung nicht gefunden.", "error")
        return redirect(url_for("index"))
    if not customer_may_cancel(order):
        flash("Diese Bestellung kann nicht mehr storniert werden.", "error")
        return redirect(url_for("bestellung", order_id=order_id))
    with get_db() as conn:
        apply_status_side_effects(conn, order_id, order["status"], "Storniert")
        conn.execute("UPDATE orders SET status = ? WHERE id = ?", ("Storniert", order_id))
        conn.commit()
    refund_outcome = refund_if_paid(order)
    _, how = notify_customer(order_id, "cancelled")
    msg = f"Bestellung #{order_id} storniert. Mail: {how}."
    if refund_outcome.ok:
        msg += " " + t("flash_refund")
    elif refund_outcome.code not in ("", "unbezahlt"):
        msg += f" Rückerstattung: {refund_outcome.code}."
    flash(msg, "success")
    nxt = (request.form.get("next") or "").strip()
    if nxt.startswith("/konto"):
        return redirect(nxt)
    return redirect(url_for("bestellung", order_id=order_id))


@app.route("/admin/bestellung/<int:order_id>/stornieren", methods=["POST"])
@admin_required
def admin_order_stornieren(order_id: int):
    order = get_order(order_id)
    if order is None:
        flash("Bestellung nicht gefunden.", "error")
        return redirect(url_for("admin_auftraege"))
    if (order.get("status") or "") == "Storniert":
        flash("Ist bereits storniert.", "error")
        return _admin_order_redirect(order_id)
    with get_db() as conn:
        apply_status_side_effects(conn, order_id, order["status"], "Storniert")
        conn.execute("UPDATE orders SET status = ? WHERE id = ?", ("Storniert", order_id))
        conn.commit()
    refund_outcome = refund_if_paid(order)
    _, how = notify_customer(order_id, "cancelled")
    msg = f"Bestellung {order.get('order_number') or '#' + str(order_id)} storniert. Mail: {how}."
    if refund_outcome.ok:
        msg += f" Rückerstattung: {refund_outcome.detail or 'ausgelöst'}."
    flash(msg, "success")
    nxt = (request.form.get("next") or "").strip()
    if nxt.startswith("/admin"):
        return redirect(nxt)
    return redirect(url_for("admin_auftraege"))


@app.route("/admin/bestellung/<int:order_id>/retoure", methods=["POST"])
@admin_required
def admin_order_retoure(order_id: int):
    order = get_order(order_id)
    if order is None:
        flash("Bestellung nicht gefunden.", "error")
        return redirect(url_for("admin_auftraege"))
    if (order.get("status") or "") in ("Storniert", "Zahlung ausstehend"):
        flash("Retoure für diese Bestellung nicht möglich.", "error")
        return _admin_order_redirect(order_id)

    reason = (request.form.get("return_reason") or "").strip()
    action = (request.form.get("return_action") or "").strip()
    stock_mode = (request.form.get("stock_mode") or "ausschuss").strip()
    note = (request.form.get("return_note") or "").strip()
    refund_amount = request.form.get("refund_amount", type=float)

    valid_reasons = {k for k, _ in RETOURE_REASONS}
    valid_actions = {k for k, _ in RETOURE_ACTIONS}
    if reason not in valid_reasons or action not in valid_actions:
        flash("Bitte Grund und Aktion wählen.", "error")
        return _admin_order_redirect(order_id)

    returned_lines: list[tuple[int, int, str, float]] = []
    with get_db() as conn:
        items = get_order_line_items(conn, order_id)
        for item in items:
            iid = int(item["id"])
            max_q = int(item["quantity"] or 0)
            rq = request.form.get(f"return_qty_{iid}", type=int)
            if rq is None or rq <= 0:
                continue
            rq = min(rq, max_q)
            returned_lines.append(
                (
                    int(item["product_id"]),
                    rq,
                    str(item["name"] or ""),
                    float(item["unit_price_chf"] or 0),
                )
            )

    if not returned_lines:
        flash("Bitte mindestens eine Position mit Retouren-Menge angeben.", "error")
        return _admin_order_redirect(order_id)

    if action == "erstattung_teil" and (refund_amount is None or refund_amount <= 0):
        flash("Bitte einen Teilbetrag in CHF angeben.", "error")
        return _admin_order_redirect(order_id)

    reason_label = dict(RETOURE_REASONS).get(reason, reason)
    action_label = dict(RETOURE_ACTIONS).get(action, action)
    lines_txt = ", ".join(f"{name} ×{qty}" for _, qty, name, _ in returned_lines)

    # Geld zurück: erst freigeben, PayPal erst wenn Ware unterwegs/angekommen
    deferred_refund = action in ("erstattung_voll", "erstattung_teil")
    planned_refund_chf = 0.0
    if action == "erstattung_voll":
        with get_db() as conn:
            planned_refund_chf = compute_return_refund_chf(conn, order_id, returned_lines)
    elif action == "erstattung_teil":
        planned_refund_chf = float(refund_amount or 0)

    with get_db() as conn:
        # Lager erst bei Erstattung (Ware angekommen) — ausser kein Geld zurück
        if not deferred_refund and stock_mode == "restock":
            for product_id, qty, _, _ in returned_lines:
                restock_product_qty(conn, product_id, qty)
        stamp = utc_stamp()
        old_notes = (order.get("notes") or "").strip()
        entry = (
            f"[Retoure {stamp}] {reason_label} — {action_label}. "
            f"Positionen: {lines_txt}."
        )
        if deferred_refund:
            entry += (
                f" Erstattung geplant: {planned_refund_chf:.2f} CHF — "
                f"warte auf Rücksendung (noch kein PayPal)."
            )
            entry += f" Lager später: {stock_mode}."
        elif stock_mode == "ausschuss":
            entry += " Lager: Ausschuss (nicht wieder verkaufbar)."
        elif stock_mode == "restock":
            entry += " Lager: zurückgebucht."
        if note:
            entry += f" Notiz: {note}"
        new_notes = f"{old_notes}\n{entry}".strip() if old_notes else entry
        conn.execute(
            "UPDATE orders SET status = ?, notes = ? WHERE id = ?",
            ("Retoure", new_notes, order_id),
        )
        from returns import mark_awaiting_return, resolve_open_returns_for_order

        if deferred_refund:
            mark_awaiting_return(
                conn,
                order_id,
                action=action,
                refund_chf=planned_refund_chf,
                stock_mode=stock_mode,
                note=note,
            )
        else:
            resolve_open_returns_for_order(conn, order_id)
        conn.commit()

    detail_de = f"Grund: {reason_label}. Aktion: {action_label}. Artikel: {lines_txt}."
    if action == "ersatz":
        detail_de += " Wir senden dir ein Ersatzteil."
    elif deferred_refund:
        detail_de += (
            f" Erstattung {planned_refund_chf:.2f} CHF ist freigegeben — "
            f"bitte die Ware zurücksenden. Das Geld geht erst zurück, "
            f"sobald die Rücksendung unterwegs / bei uns ist."
        )
    if note:
        detail_de += f" ({note})"

    _, how = notify_customer(
        order_id,
        "return",
        return_detail=detail_de,
        order=get_order(order_id),
        seller=LEGAL,
    )

    msg = f"Retoure gespeichert für {order.get('order_number') or '#' + str(order_id)}. Mail: {how}."
    if deferred_refund:
        msg += (
            f" Erstattung {planned_refund_chf:.2f} CHF wartet auf Rücksendung "
            f"(noch kein PayPal)."
        )
    flash(msg, "success")
    nxt = (request.form.get("next") or "").strip()
    if nxt.startswith("/admin"):
        return redirect(nxt)
    return redirect(url_for("returns.admin_returns"))


@app.route("/bestellung/<int:order_id>/rechnung")
def bestellung_rechnung(order_id: int):
    order = get_order(order_id)
    if order is None:
        flash(t("invoice_denied"), "error")
        return redirect(url_for("index"))
    # Gast und Konto: Tracking-Link aus der Mail reicht (wie Bestellseite)
    remember_guest_order(order_id)
    return render_template(
        "rechnung.html",
        order=order,
        kind=invoice_kind(order),
        seller=LEGAL,
        back_url=url_for("bestellung", order_id=order_id),
        pdf_url=url_for("bestellung_rechnung_pdf", order_id=order_id),
    )


@app.route("/bestellung/<int:order_id>/rechnung.pdf")
def bestellung_rechnung_pdf(order_id: int):
    order = get_order(order_id)
    if order is None:
        flash(t("invoice_denied"), "error")
        return redirect(url_for("index"))
    remember_guest_order(order_id)
    kind = invoice_kind(order)
    data = build_invoice_pdf(order, LEGAL, kind)
    return Response(
        data,
        mimetype="application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="{invoice_filename(order_id, kind, order)}"'
        },
    )


@app.route("/konto")
def konto():
    customer = current_customer()
    if customer is None:
        return redirect(url_for("konto_login"))
    orders = get_customer_orders(customer["id"])
    country = customer["country"] or DEFAULT_COUNTRY
    return render_template(
        "konto_dashboard.html",
        customer=customer,
        orders=orders[:5],
        delivery=estimate_delivery(country),
        default_country=country,
    )


@app.route("/konto/bestellungen")
def konto_bestellungen():
    customer = current_customer()
    if customer is None:
        return redirect(url_for("konto_login"))
    orders = get_customer_orders(customer["id"])
    return render_template("konto_bestellungen.html", customer=customer, orders=orders)


@app.route("/konto/hilfe")
def konto_hilfe():
    from faq_content import FAQ_ITEMS

    return render_template("konto_hilfe.html", faq_items=FAQ_ITEMS)


@app.route("/bestellung-finden", methods=["GET", "POST"])
def bestellung_finden():
    email = (request.form.get("email") or request.args.get("email") or "").strip()
    order_code = (request.form.get("order_code") or request.args.get("order_code") or "").strip()

    if request.method == "POST":
        if not email or "@" not in email:
            flash("Bitte eine gültige E-Mail eingeben.", "error")
        elif not order_code:
            flash("Bitte Auftragsnummer oder Barcode eingeben.", "error")
        else:
            with get_db() as conn:
                order, err = lookup_guest_order(conn, email, order_code)
            if order is None:
                flash(err or "Bestellung nicht gefunden.", "error")
            else:
                remember_guest_order(int(order["id"]))
                flash("Bestellung gefunden.", "success")
                return redirect(url_for("bestellung", order_id=int(order["id"])))
        return render_template(
            "bestellung_finden.html",
            email=email,
            order_code=order_code,
        )

    return render_template("bestellung_finden.html", email=email, order_code=order_code)


@app.route("/impressum")
def impressum():
    return render_template("legal.html", legal_page="impressum")


@app.route("/agb")
def agb():
    return render_template("legal.html", legal_page="agb")


@app.route("/datenschutz")
def datenschutz():
    return render_template("legal.html", legal_page="datenschutz")


@app.route("/konto/profil", methods=["GET", "POST"])
def konto_profil():
    customer = current_customer()
    if customer is None:
        return redirect(url_for("konto_login"))

    if request.method == "POST":
        name = (request.form.get("name") or "").strip()
        phone = (request.form.get("phone") or "").strip()
        street = (request.form.get("street") or "").strip()
        city = (request.form.get("city") or "").strip()
        country = (request.form.get("country") or "").strip()
        if not name or not street or not city or not country:
            flash(t("flash_addr_need"), "error")
        elif request.form.get("confirm_details") != "1":
            flash(t("flash_confirm_need"), "error")
        else:
            with get_db() as conn:
                conn.execute(
                    """
                    UPDATE customers SET name=?, phone=?, street=?, city=?, country=?
                    WHERE id=?
                    """,
                    (name, phone, street, city, country, customer["id"]),
                )
                new_pw = request.form.get("password") or ""
                new_pw2 = request.form.get("password2") or ""
                if new_pw or new_pw2:
                    if not _password_ok(new_pw):
                        flash(t("flash_pw_short"), "error")
                        return render_template("konto_profil.html", customer=customer)
                    if new_pw != new_pw2:
                        flash(t("flash_pw_mismatch"), "error")
                        return render_template("konto_profil.html", customer=customer)
                    conn.execute(
                        "UPDATE customers SET password_hash = ? WHERE id = ?",
                        (generate_password_hash(new_pw), customer["id"]),
                    )
                sync_open_orders_for_customer(conn, customer["id"])
                conn.commit()
            session["customer_name"] = name
            if not is_switzerland(country):
                flash(
                    f"Profil gespeichert. CN22/CN23-Zolldokument für Ausland ({country}) "
                    "wurde für offene Bestellungen vorbereitet.",
                    "success",
                )
            else:
                flash(t("details_saved"), "success")
            return redirect(url_for("konto"))
        customer = get_customer(customer["id"])

    return render_template("konto_profil.html", customer=customer)


@app.route("/konto/login", methods=["GET", "POST"])
def konto_login():
    nxt = (request.values.get("next") or "").strip()
    if nxt and not nxt.startswith("/"):
        nxt = ""
    if current_customer() and request.method == "GET":
        return redirect(nxt or url_for("konto"))

    if request.method == "POST":
        email = (request.form.get("email") or "").strip().lower()
        password = request.form.get("password") or ""
        if not email or "@" not in email or not password:
            flash(t("flash_login_bad"), "error")
        else:
            with get_db() as conn:
                row = conn.execute(
                    "SELECT id, name, password_hash FROM customers WHERE email = ?",
                    (email,),
                ).fetchone()
            if row is None:
                flash(t("flash_login_bad"), "error")
            elif not row["password_hash"]:
                flash(t("flash_guest_claim"), "error")
            elif not check_password_hash(row["password_hash"], password):
                flash(t("flash_login_bad"), "error")
            else:
                _login_customer(row["id"], row["name"])
                flash(t("flash_welcome", name=row["name"].split()[0]), "success")
                return redirect(nxt or url_for("konto"))

    return render_template("konto_login.html", next=nxt)


@app.route("/konto/registrieren", methods=["GET", "POST"])
def konto_register():
    nxt = (request.values.get("next") or "").strip()
    if nxt and not nxt.startswith("/"):
        nxt = ""
    if current_customer() and request.method == "GET":
        return redirect(nxt or url_for("konto"))

    if request.method == "POST":
        email = (request.form.get("email") or "").strip().lower()
        name = (request.form.get("name") or "").strip()
        password = request.form.get("password") or ""
        password2 = request.form.get("password2") or ""
        country = (request.form.get("country") or "").strip()
        if not email or "@" not in email or not name:
            flash(t("flash_addr"), "error")
        elif not country:
            flash(t("flash_country"), "error")
        elif not _password_ok(password):
            flash(t("flash_pw_short"), "error")
        elif password != password2:
            flash(t("flash_pw_mismatch"), "error")
        else:
            pw_hash = generate_password_hash(password)
            created = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
            with get_db() as conn:
                row = conn.execute(
                    "SELECT id, name, password_hash FROM customers WHERE email = ?",
                    (email,),
                ).fetchone()
                if row and row["password_hash"]:
                    flash(t("flash_email_taken"), "error")
                elif row:
                    conn.execute(
                        "UPDATE customers SET name = ?, password_hash = ?, country = ? WHERE id = ?",
                        (name, pw_hash, country, row["id"]),
                    )
                    conn.commit()
                    _login_customer(row["id"], name)
                    flash(t("flash_registered", name=name.split()[0]), "success")
                    return redirect(nxt or url_for("konto_profil"))
                else:
                    cur = conn.execute(
                        """
                        INSERT INTO customers (email, name, password_hash, country, created_at)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (email, name, pw_hash, country, created),
                    )
                    conn.commit()
                    _login_customer(cur.lastrowid, name)
                    flash(t("flash_registered", name=name.split()[0]), "success")
                    return redirect(nxt or url_for("konto_profil"))

    return render_template("konto_register.html", next=nxt)


@app.route("/konto/logout")
def konto_logout():
    session.pop("customer_id", None)
    session.pop("customer_name", None)
    flash("Du bist abgemeldet.", "success")
    return redirect(url_for("index"))


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    if session.get("admin_ok") and request.method == "GET":
        return redirect(url_for("admin_ops.dashboard"))
    if request.method == "POST":
        password = request.form.get("password") or ""
        if password == ADMIN_PASSWORD:
            session["admin_ok"] = True
            flash("Angemeldet im Admin.", "success")
            nxt = request.args.get("next") or url_for("admin_ops.dashboard")
            if not str(nxt).startswith("/admin"):
                nxt = url_for("admin")
            return redirect(nxt)
        flash("Falsches Passwort.", "error")
    return render_template("admin_login.html", is_production=IS_PRODUCTION)


@app.route("/admin/logout")
def admin_logout():
    session.pop("admin_ok", None)
    flash("Admin abgemeldet.", "success")
    return redirect(url_for("admin_login"))


@app.route("/admin")
@admin_required
def admin():
    products = get_products(include_hidden=True)
    with get_db() as conn:
        stats = today_stats(conn)
        total_stock = conn.execute(
            "SELECT COALESCE(SUM(stock), 0) FROM products"
        ).fetchone()[0]
    return render_template(
        "admin.html",
        product_groups=grouped_shop_products(products),
        shop_categories=SHOP_CAT_LABELS,
        stats=stats,
        total_stock=total_stock,
    )


@app.route("/admin/coupons")
@admin_required
def admin_coupons():
    with get_db() as conn:
        ensure_coupon_tables(conn)
        rows = list_coupons(conn)
    return render_template(
        "admin_coupons.html",
        coupons=rows,
        products=get_products(include_hidden=True),
        categories=SHOP_CAT_LABELS,
    )


@app.route("/admin/coupons/create", methods=["POST"])
@admin_required
def admin_coupons_create():
    try:
        payload = dict(request.form)
        if payload.get("valid_from"):
            payload["valid_from"] = payload["valid_from"].replace("T", " ") + ":00 UTC"
        if payload.get("valid_until"):
            payload["valid_until"] = payload["valid_until"].replace("T", " ") + ":00 UTC"
        with get_db() as conn:
            create_coupon(conn, payload)
            conn.commit()
        flash("Gutschein angelegt.", "success")
    except sqlite3.IntegrityError:
        flash("Code existiert bereits.", "error")
    except ValueError as exc:
        flash(f"Ungültige Eingabe: {exc}", "error")
    return redirect(url_for("admin_coupons"))


@app.route("/admin/coupons/<int:coupon_id>/toggle", methods=["POST"])
@admin_required
def admin_coupons_toggle(coupon_id: int):
    with get_db() as conn:
        row = conn.execute(
            "SELECT active FROM coupons WHERE id = ?", (coupon_id,)
        ).fetchone()
        if row is None:
            flash("Gutschein nicht gefunden.", "error")
        else:
            set_coupon_active(conn, coupon_id, int(row["active"] or 0) != 1)
            conn.commit()
            flash("Gutschein aktualisiert.", "success")
    return redirect(url_for("admin_coupons"))


@app.route("/admin/coming-soon")
@admin_required
def admin_coming_soon():
    products = get_products(include_hidden=True)
    return render_template(
        "admin_coming_soon.html",
        product_groups=grouped_shop_products(products),
    )


@app.route("/admin/herstellung", methods=["GET", "POST"])
@admin_required
def admin_herstellung():
    MFG_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    with get_db() as conn:
        if request.method == "POST":
            action = (request.form.get("action") or "").strip()
            if action == "save_intro":
                mfg_save_settings(
                    conn,
                    request.form.get("title_de") or "",
                    request.form.get("title_en") or "",
                    request.form.get("intro_de") or "",
                    request.form.get("intro_en") or "",
                )
                conn.commit()
                flash("Infotext gespeichert.", "success")
            elif action == "create_gallery":
                title = (request.form.get("title_de") or "").strip()
                if not title:
                    flash("Galerie braucht einen Namen.", "error")
                else:
                    gid = mfg_create_gallery(
                        conn,
                        title,
                        request.form.get("title_en") or "",
                        request.form.get("description_de") or "",
                        request.form.get("description_en") or "",
                    )
                    conn.commit()
                    flash(f"Galerie «{title}» erstellt (#{gid}).", "success")
            elif action == "update_gallery":
                gid = request.form.get("gallery_id", type=int)
                if gid:
                    mfg_update_gallery(
                        conn,
                        gid,
                        request.form.get("title_de") or "",
                        request.form.get("title_en") or "",
                        request.form.get("description_de") or "",
                        request.form.get("description_en") or "",
                        1 if request.form.get("visible") == "1" else 0,
                        request.form.get("sort_order", type=int) or 0,
                    )
                    conn.commit()
                    flash("Galerie aktualisiert.", "success")
            elif action == "delete_gallery":
                gid = request.form.get("gallery_id", type=int)
                if gid:
                    mfg_delete_gallery(conn, gid, UPLOAD_DIR)
                    conn.commit()
                    flash("Galerie gelöscht.", "success")
            elif action == "upload_images":
                gid = request.form.get("gallery_id", type=int)
                files = request.files.getlist("images")
                if not gid:
                    flash("Galerie fehlt.", "error")
                elif not files or not any(f.filename for f in files):
                    flash("Keine Dateien gewählt.", "error")
                else:
                    n = 0
                    for upload in files:
                        if not upload or not upload.filename:
                            continue
                        ext = Path(upload.filename).suffix.lower()
                        if ext not in ALLOWED_IMAGE_EXT:
                            continue
                        safe = secure_filename(Path(upload.filename).stem) or "foto"
                        name = f"g{gid}_{int(datetime.now(timezone.utc).timestamp())}_{n}_{safe}{ext}"
                        dest = MFG_UPLOAD_DIR / name
                        upload.save(dest)
                        mfg_add_image(
                            conn,
                            gid,
                            f"herstellung/{name}",
                            request.form.get("caption_de") or "",
                            request.form.get("caption_en") or "",
                        )
                        n += 1
                    conn.commit()
                    flash(f"{n} Foto(s) hochgeladen.", "success" if n else "error")
            elif action == "update_image":
                iid = request.form.get("image_id", type=int)
                if iid:
                    mfg_update_image(
                        conn,
                        iid,
                        request.form.get("caption_de") or "",
                        request.form.get("caption_en") or "",
                        request.form.get("sort_order", type=int) or 0,
                    )
                    conn.commit()
                    flash("Bild gespeichert.", "success")
            elif action == "delete_image":
                iid = request.form.get("image_id", type=int)
                if iid:
                    mfg_delete_image(conn, iid, UPLOAD_DIR)
                    conn.commit()
                    flash("Bild gelöscht.", "success")
            return redirect(url_for("admin_herstellung"))

        settings = mfg_get_settings(conn)
        galleries = mfg_list_galleries(conn, visible_only=False)
    return render_template(
        "admin_herstellung.html",
        settings=settings,
        galleries=galleries,
    )


@app.route("/admin/coming-soon/<int:product_id>", methods=["POST"])
@admin_required
def admin_coming_soon_toggle(product_id: int):
    if not product_in_shop(product_id):
        flash("Ungültiges Produkt.", "error")
        return redirect(url_for("admin_coming_soon"))
    flag = 1 if request.form.get("coming_soon") == "1" else 0
    with get_db() as conn:
        row = conn.execute(
            "SELECT name, stock FROM products WHERE id = ?", (product_id,)
        ).fetchone()
        old_stock = int(row["stock"] or 0) if row else 0
        conn.execute(
            "UPDATE products SET coming_soon = ? WHERE id = ?",
            (flag, product_id),
        )
        conn.commit()
        mailed = 0
        if flag == 0:
            mailed = notify_waitlist(conn, product_id)
            conn.commit()
    name = row["name"] if row else f"#{product_id}"
    if flag:
        flash(f"«{name}» ist jetzt Coming soon (nicht kaufbar).", "success")
    else:
        extra = f" {mailed} Wieder-verfügbar-Mail(s) gesendet." if mailed else ""
        flash(f"«{name}» ist wieder im Verkauf (wenn Stück > 0).{extra}", "success")
    return redirect(url_for("admin_coming_soon"))


@app.route("/admin/kunden")
@admin_required
def admin_kunden():
    return render_template("admin_kunden.html", customers=list_customers())


@app.route("/admin/kunde/<int:customer_id>")
@admin_required
def admin_kunde(customer_id: int):
    customer = get_customer(customer_id)
    if customer is None:
        flash("Kunde nicht gefunden.", "error")
        return redirect(url_for("admin_kunden"))
    orders = get_customer_orders(customer_id)
    sync_shop_order_documents(customer_id)
    docs = refresh_customer_documents(customer_id, [dict(o) for o in orders], LEGAL)
    from datetime import datetime as _dt

    for d in docs:
        d["mtime_label"] = _dt.utcfromtimestamp(d["mtime"]).strftime("%Y-%m-%d %H:%M UTC")
        d["size_kb"] = max(1, int(round(d["size"] / 1024)))
    cust = dict(customer)
    cust["is_guest"] = not bool((cust.get("password_hash") or "").strip())
    return render_template(
        "admin_kunde.html",
        customer=cust,
        orders=orders,
        docs=docs,
        statuses=ORDER_STATUSES,
    )


@app.route("/admin/api/kunde/<int:customer_id>")
@admin_required
def admin_kunde_api(customer_id: int):
    customer = get_customer(customer_id)
    if customer is None:
        return jsonify({"error": "nicht gefunden"}), 404
    cust = dict(customer)
    orders = get_customer_orders(customer_id)
    payload = []
    for o in orders:
        payload.append(
            {
                "id": o["id"],
                "status": o["status"],
                "created_at": o["created_at"],
                "product_name": o["product_name"],
                "total_chf": float(o.get("price_eur") or 0) + float(o.get("shipping_chf") or 0),
                "lines": [
                    {"name": i["name"], "quantity": int(i["quantity"])}
                    for i in (o.get("lines") or [])
                ],
                "can_cancel": (o.get("status") or "") != "Storniert",
            }
        )
    return jsonify(
        {
            "id": cust["id"],
            "name": cust["name"],
            "email": cust["email"],
            "street": cust.get("street") or "",
            "city": cust.get("city") or "",
            "country": cust.get("country") or "",
            "orders": payload,
        }
    )


@app.route("/admin/bestellung/<int:order_id>")
@admin_required
def admin_order(order_id: int):
    order = get_order(order_id)
    if order is None:
        flash(f"Bestellung #{order_id} nicht gefunden.", "error")
        return redirect(url_for("admin"))
    customs = get_customs_document(order_id)
    try:
        with get_db() as conn:
            handoff = build_post_handoff(conn, order_id)
    except Exception:
        handoff = None
    customer = get_customer(order["customer_id"]) if order.get("customer_id") else None
    return render_template(
        "admin_order.html",
        order=order,
        customs=customs,
        handoff=handoff,
        customer=customer,
        statuses=ORDER_STATUSES,
        label_printer=LABEL_PRINTER_NAME,
        customs_printer=CUSTOMS_PRINTER_NAME,
    )


@app.route("/admin/order/<int:order_id>/post-anmelden", methods=["POST"])
@admin_required
def admin_post_anmelden(order_id: int):
    with get_db() as conn:
        row = conn.execute("SELECT id FROM orders WHERE id = ?", (order_id,)).fetchone()
        if row is None:
            flash(f"Bestellung #{order_id} nicht gefunden.", "error")
            return redirect(url_for("admin"))
        result = confirm_post_shipment(conn, order_id)
        conn.commit()
    if not result:
        flash("Sendung konnte nicht erfasst werden.", "error")
        return redirect(url_for("admin_order", order_id=order_id))
    api_msg = (result.get("api") or {}).get("message") or ""
    extra = ""
    if result.get("has_customs"):
        extra = f" · Zoll: {result['customs_path']}"
    flash(
        f"Post bestätigt (Demo). Sendung {result['tracking']}. "
        f"Etikett → {LABEL_PRINTER_NAME} ({result['label_print']}: {result['label_path']})"
        f"{extra} · {CUSTOMS_PRINTER_NAME}: {result['customs_print']}. {api_msg}",
        "success",
    )
    return redirect(url_for("admin_order", order_id=order_id))


@app.route("/admin/product/new", methods=["POST"])
@admin_required
def admin_product_create():
    category = (request.form.get("category") or "").strip().lower()
    if category not in SHOP_CATEGORY_KEYS:
        flash("Bitte eine Shop-Kategorie wählen (Reiter im Shop).", "error")
        return redirect(url_for("admin"))
    name = (request.form.get("name") or "").strip()
    name_en = (request.form.get("name_en") or "").strip()
    description = (request.form.get("description") or "").strip() or name
    code = (request.form.get("code") or "").strip().upper()
    price = request.form.get("price", type=float)
    weight = request.form.get("weight", type=float)
    stock = request.form.get("stock", type=int)
    min_stock = request.form.get("min_stock", type=int)
    if min_stock is None:
        min_stock = 5
    min_stock = max(0, min_stock)
    visible = 1 if request.form.get("visible") == "1" else 0
    sold_per_piece = 1 if request.form.get("sold_per_piece") == "1" else 0
    if stock is not None and stock > 0:
        visible = 1
    if not name:
        flash("Bitte einen Artikelnamen eingeben.", "error")
        return redirect(url_for("admin"))
    if price is None or price < 0 or weight is None or weight <= 0 or stock is None or stock < 0:
        flash("Bitte gültige Werte für Preis, Gewicht und Lager eingeben.", "error")
        return redirect(url_for("admin"))
    if not code:
        code = _auto_product_code(name)
    image_name = None
    upload = request.files.get("image")
    with get_db() as conn:
        ensure_min_stock_column(conn)
        if conn.execute(
            "SELECT 1 FROM products WHERE upper(trim(code)) = upper(trim(?))", (code,)
        ).fetchone():
            flash(f"Artikel-Code «{code}» existiert bereits — bitte anderen Code wählen.", "error")
            return redirect(url_for("admin"))
        next_id = int(
            conn.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM products").fetchone()[0]
        )
        if upload and upload.filename:
            ext = Path(upload.filename).suffix.lower()
            if ext not in ALLOWED_IMAGE_EXT:
                flash("Bild: bitte PNG, JPG, WebP oder GIF.", "error")
                return redirect(url_for("admin"))
            UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
            safe = secure_filename(Path(upload.filename).stem) or "foto"
            image_name = f"{next_id}_{safe}{ext}"
            upload.save(UPLOAD_DIR / image_name)
        conn.execute(
            """
            INSERT INTO products (
                id, code, name, name_en, description, price_eur, stock,
                customs_weight_kg, customs_hs_code, customs_value_chf,
                visible, min_stock, category, image_file, sold_per_piece
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                next_id,
                code,
                name,
                name_en or None,
                description,
                price,
                stock,
                weight,
                PRODUCT_CUSTOMS_HS_CODE,
                price,
                visible,
                min_stock,
                category,
                image_name,
                sold_per_piece,
            ),
        )
        create_shop_warehouse_part(conn, next_id, name, category, stock)
        maybe_alert_low_stock(conn, [next_id])
        conn.commit()
    tab_label = dict(SHOP_CAT_LABELS).get(category, category)
    try:
        from inventory_monthly_pdf import refresh_inventory_backup

        refresh_inventory_backup(reason="product_create")
    except Exception:
        pass
    flash(
        f"Artikel «{name}» (#{next_id}) angelegt — erscheint im Shop unter «{tab_label}».",
        "success",
    )
    return redirect(url_for("admin"))


@app.route("/admin/product/<int:product_id>", methods=["POST"])
@admin_required
def admin_product_update(product_id: int):
    if not product_in_shop(product_id):
        flash("Ungültiges Produkt.", "error")
        return redirect(url_for("admin"))
    name = (request.form.get("name") or "").strip()
    name_en = (request.form.get("name_en") or "").strip()
    description = (request.form.get("description") or "").strip() or name
    price = request.form.get("price", type=float)
    weight = request.form.get("weight", type=float)
    stock = request.form.get("stock", type=int)
    min_stock = request.form.get("min_stock", type=int)
    if min_stock is None:
        min_stock = 5
    min_stock = max(0, min_stock)
    visible = 1 if request.form.get("visible") == "1" else 0
    sold_per_piece = 1 if request.form.get("sold_per_piece") == "1" else 0
    if stock is not None and stock > 0:
        visible = 1
    if not name:
        flash("Bitte einen Artikelnamen eingeben.", "error")
        return redirect(url_for("admin"))
    if price is None or price < 0 or weight is None or weight <= 0 or stock is None or stock < 0:
        flash("Bitte gültige Werte für Preis, Gewicht und Lager eingeben.", "error")
        return redirect(url_for("admin"))
    image_name = None
    upload = request.files.get("image")
    if upload and upload.filename:
        ext = Path(upload.filename).suffix.lower()
        if ext not in ALLOWED_IMAGE_EXT:
            flash("Bild: bitte PNG, JPG, WebP oder GIF.", "error")
            return redirect(url_for("admin"))
        UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
        safe = secure_filename(Path(upload.filename).stem) or "foto"
        image_name = f"{product_id}_{safe}{ext}"
        dest = UPLOAD_DIR / image_name
        upload.save(dest)
    with get_db() as conn:
        ensure_min_stock_column(conn)
        prev = conn.execute(
            "SELECT stock, coming_soon FROM products WHERE id = ?", (product_id,)
        ).fetchone()
        old_stock = int(prev["stock"] or 0) if prev else 0
        if image_name:
            old = conn.execute(
                "SELECT image_file FROM products WHERE id = ?", (product_id,)
            ).fetchone()
            conn.execute(
                """
                UPDATE products SET
                    name = ?, name_en = ?, description = ?,
                    price_eur = ?, customs_value_chf = ?, customs_weight_kg = ?,
                    stock = ?, min_stock = ?, visible = ?, image_file = ?,
                    sold_per_piece = ?
                WHERE id = ?
                """,
                (
                    name,
                    name_en or None,
                    description,
                    price,
                    price,
                    weight,
                    stock,
                    min_stock,
                    visible,
                    image_name,
                    sold_per_piece,
                    product_id,
                ),
            )
            if old and old["image_file"] and old["image_file"] != image_name:
                old_path = UPLOAD_DIR / old["image_file"]
                if old_path.is_file():
                    old_path.unlink(missing_ok=True)
        else:
            conn.execute(
                """
                UPDATE products SET
                    name = ?, name_en = ?, description = ?,
                    price_eur = ?, customs_value_chf = ?, customs_weight_kg = ?,
                    stock = ?, min_stock = ?, visible = ?,
                    sold_per_piece = ?
                WHERE id = ?
                """,
                (
                    name,
                    name_en or None,
                    description,
                    price,
                    price,
                    weight,
                    stock,
                    min_stock,
                    visible,
                    sold_per_piece,
                    product_id,
                ),
            )
        conn.execute(
            """
            UPDATE warehouse_parts
            SET qty = ?, name = ?, updated_at = ?
            WHERE shop_product_id = ?
            """,
            (stock, name, utc_stamp(), product_id),
        )
        maybe_alert_low_stock(conn, [product_id])
        mailed = 0
        if (
            stock > 0
            and old_stock <= 0
            and prev
            and int(prev["coming_soon"] or 0) == 0
            and visible == 1
        ):
            mailed = notify_waitlist(conn, product_id)
        conn.commit()
    try:
        from inventory_monthly_pdf import refresh_inventory_backup

        refresh_inventory_backup(reason="product_update")
    except Exception:
        pass
    msg = "Produkt gespeichert." + (" Bild aktualisiert." if image_name else "")
    if mailed:
        msg += f" {mailed} Wieder-verfügbar-Mail(s) gesendet."
    flash(msg, "success")
    return redirect(url_for("admin"))


@app.route("/admin/restock", methods=["POST"])
@admin_required
def admin_restock():
    product_id = request.form.get("product_id", type=int)
    stock = request.form.get("stock", type=int)
    if not product_in_shop(product_id):
        flash("Ungültiges Produkt.", "error")
        return redirect(url_for("admin"))
    if stock is None or stock < 0:
        flash("Bitte eine gültige Stückzahl eingeben (0 oder mehr).", "error")
        return redirect(url_for("admin"))

    with get_db() as conn:
        row = conn.execute(
            "SELECT name, stock, coming_soon FROM products WHERE id = ?", (product_id,)
        ).fetchone()
        old_stock = int(row["stock"] or 0) if row else 0
        conn.execute(
            "UPDATE products SET stock = ?, visible = CASE WHEN ? > 0 THEN 1 ELSE visible END WHERE id = ?",
            (stock, stock, product_id),
        )
        mailed = 0
        if stock > 0 and old_stock <= 0 and int(row["coming_soon"] or 0) == 0:
            mailed = notify_waitlist(conn, product_id)
        conn.commit()

    name = row["name"] if row else f"#{product_id}"
    extra = " Shop wieder aktiv (sichtbar)." if stock > 0 else " Ausverkauft / Coming soon im Shop."
    if mailed:
        extra += f" {mailed} Wieder-verfügbar-Mail(s) gesendet."
    try:
        from inventory_monthly_pdf import refresh_inventory_backup

        refresh_inventory_backup(reason="admin_restock")
    except Exception:
        pass
    flash(f"Lagerbestand «{name}» auf {stock} Stück gesetzt.{extra}", "success")
    return redirect(url_for("admin"))


@app.route("/admin/order/<int:order_id>/status", methods=["POST"])
@admin_required
def admin_order_status(order_id: int):
    status = (request.form.get("status") or "").strip()
    if status not in ORDER_STATUSES:
        flash("Ungültiger Status.", "error")
        return redirect(url_for("admin"))

    with get_db() as conn:
        row = conn.execute(
            "SELECT id, status FROM orders WHERE id = ?", (order_id,)
        ).fetchone()
        if row is None:
            flash(f"Bestellung #{order_id} nicht gefunden.", "error")
            return redirect(url_for("admin"))

        old_status = row["status"]
        mail_kind = apply_status_side_effects(conn, order_id, old_status, status)
        ensure_shipped_at_column(conn)
        if status == "Versendet" and old_status != "Versendet":
            conn.execute(
                "UPDATE orders SET status = ?, shipped_at = COALESCE(shipped_at, ?) WHERE id = ?",
                (status, utc_stamp(), order_id),
            )
        else:
            conn.execute(
                "UPDATE orders SET status = ? WHERE id = ?",
                (status, order_id),
            )

        print_path = None
        if status == "Verpackt" and old_status != "Verpackt" and status != "Storniert":
            print_path = drucke_etikett(conn, order_id, reason="verpackt")

        conn.commit()

    if status == "Storniert" and old_status != "Storniert":
        refund_outcome = refund_if_paid(get_order(order_id) or {})
    else:
        refund_outcome = RefundOutcome(False, "")

    msg = f"Bestellung #{order_id}: Status → «{status}»"
    if print_path:
        msg += f" · Etikett simuliert: {print_path}"
    if mail_kind:
        _, how = notify_customer(order_id, mail_kind)
        msg += f" · Mail ({mail_kind}): {how}"
    if refund_outcome.ok:
        msg += f" · Rückerstattung: {refund_outcome.amount_chf:.2f} CHF"
    elif refund_outcome.code not in ("", "unbezahlt"):
        msg += f" · Rückerstattung: {refund_outcome.code}"
    flash(msg, "success")
    return _admin_order_redirect(order_id)


def _admin_order_redirect(order_id: int):
    nxt = (request.form.get("next") or "").strip()
    if nxt.startswith("/admin"):
        return redirect(nxt)
    return redirect(url_for("admin_order", order_id=order_id))


@app.route("/admin/order/<int:order_id>/meta", methods=["POST"])
@admin_required
def admin_order_meta(order_id: int):
    notes = (request.form.get("notes") or "").strip()
    tracking = (request.form.get("tracking_number") or "").strip()
    do_ship = (request.form.get("ship") or "") == "1"
    with get_db() as conn:
        row = conn.execute("SELECT id FROM orders WHERE id = ?", (order_id,)).fetchone()
        if row is None:
            flash(f"Bestellung #{order_id} nicht gefunden.", "error")
            return redirect(url_for("admin"))
        conn.execute(
            "UPDATE orders SET notes = ? WHERE id = ?",
            (notes, order_id),
        )
        conn.commit()
    if do_ship and tracking:
        ok, detail, mail_how = mark_order_shipped(order_id, tracking)
        if ok:
            msg = f"Versendet · Sendung {detail}. Kunde sieht sie im Konto."
            if mail_how:
                msg += f" Mail: {mail_how}"
            flash(msg, "success")
        else:
            flash(detail, "error")
    elif tracking:
        with get_db() as conn:
            conn.execute(
                "UPDATE orders SET tracking_number = ? WHERE id = ?",
                (tracking, order_id),
            )
            conn.commit()
        flash("Sendungsnummer gespeichert.", "success")
    else:
        flash("Notiz gespeichert.", "success")
    return _admin_order_redirect(order_id)


@app.route("/admin/order/<int:order_id>/print", methods=["POST"])
@admin_required
def admin_order_print(order_id: int):
    with get_db() as conn:
        row = conn.execute(
            "SELECT id FROM orders WHERE id = ?", (order_id,)
        ).fetchone()
        if row is None:
            flash(f"Bestellung #{order_id} nicht gefunden.", "error")
            return redirect(url_for("admin"))
        print_path = drucke_etikett(conn, order_id, reason="admin_manuell")
        conn.commit()

    flash(f"Etikett für Bestellung #{order_id} simuliert gedruckt: {print_path}", "success")
    return _admin_order_redirect(order_id)


@app.route("/admin/order/<int:order_id>/pack")
@admin_required
def admin_order_pack(order_id: int):
    order = get_order(order_id)
    if order is None:
        flash(f"Bestellung #{order_id} nicht gefunden.", "error")
        return redirect(url_for("admin"))
    customs = get_customs_document(order_id)
    label_text = ""
    with get_db() as conn:
        lab = conn.execute(
            """
            SELECT label_text FROM shipping_labels
            WHERE order_id = ? ORDER BY id DESC LIMIT 1
            """,
            (order_id,),
        ).fetchone()
        if lab:
            label_text = lab["label_text"]
    return render_template(
        "admin_pack.html",
        order=order,
        customs=customs,
        label_text=label_text,
        pack_barcode=job_barcode(order.get("customer_id"), order_id),
        pack_barcode_svg=barcode_svg(
            job_barcode(order.get("customer_id"), order_id), height=48, module=1.05
        ),
    )


@app.route("/admin/auftraege")
@admin_required
def admin_auftraege():
    all_orders = get_all_orders()
    neu = [o for o in all_orders if o.get("status") == "Bestätigt"]
    arbeit = [o for o in all_orders if o.get("status") == "In Bearbeitung"]
    paket = [o for o in all_orders if o.get("status") in ("Verpackt",)]
    post = [
        o
        for o in all_orders
        if o.get("status") == "Versendet"
        and (o.get("shipped_at") or o.get("created_at") or "").startswith(
            datetime.now(timezone.utc).strftime("%Y-%m-%d")
        )
    ]
    pending_id = session.get("versand_pending_id")
    pending = get_order(pending_id) if pending_id else None
    if pending_id and pending is None:
        session.pop("versand_pending_id", None)
    return render_template(
        "admin_auftraege.html",
        neu=neu,
        arbeit=arbeit,
        paket=paket,
        post=post,
        pending=pending,
        pending_code=(pending.get("job_barcode") if pending else ""),
    )


@app.route("/admin/fertigung")
@admin_required
def admin_fertigung():
    """Alias: Fertigungs-Board = Aufträge-Board."""
    return redirect(url_for("admin_auftraege"))


@app.route("/admin/order/<int:order_id>/advance", methods=["POST"])
@admin_required
def admin_order_advance(order_id: int):
    """Einen Schritt weiter: Bestätigt → Fertigung → Verpackt."""
    nxt = (request.form.get("to") or "").strip()
    if nxt == "fertigung":
        ok, detail, mail_how = mark_order_started(order_id)
        if ok:
            msg = "In Fertigung — Kunde sieht «In Bearbeitung»."
            if mail_how:
                msg += f" Mail: {mail_how}"
            flash(msg, "success")
        else:
            flash(detail, "error")
    elif nxt == "verpackt":
        ok, detail, _ = mark_order_packed(order_id)
        if ok:
            flash("Verpackt — jetzt Post-Sendungsnummer scannen/eintragen.", "success")
        else:
            flash(detail, "error")
    else:
        flash("Unbekannter Schritt.", "error")
    return redirect(url_for("admin_auftraege"))


@app.route("/admin/versand")
@admin_required
def admin_versand():
    return redirect(url_for("admin_auftraege") + "#paket")


@app.route("/admin/versand/reset", methods=["POST"])
@admin_required
def admin_versand_reset():
    session.pop("versand_pending_id", None)
    flash("Scan zurückgesetzt. Zuerst Packzettel / ORD-Barcode scannen.", "success")
    return redirect(url_for("admin_auftraege") + "#paket")


@app.route("/admin/versand/scanner-token")
@admin_required
def admin_versand_scanner_token():
    token = _scan_token()
    if not token:
        return {"ok": False, "error": "Kein Scanner-Token auf dem Server."}, 503
    return {
        "ok": True,
        "token": token,
        "scan_url": "https://a320-shop.ch/admin/versand/scan",
        "shop_url": "https://a320-shop.ch",
    }


@app.route("/admin/versand/scan", methods=["POST"])
@admin_or_scan_token
def admin_versand_scan():
    payload = request.get_json(silent=True) if request.is_json else None
    if payload:
        code = str(payload.get("code") or payload.get("barcode") or "")
    else:
        code = request.form.get("code") or request.form.get("barcode") or ""
    code = re.sub(r"\s+", "", code).strip()
    wants_json = bool(payload) or "application/json" in (request.headers.get("Accept") or "")

    def _out(data, status=200):
        if wants_json:
            return data, status
        if data.get("ok"):
            flash(data.get("message") or "OK", "success")
        else:
            flash(data.get("error") or "Scan fehlgeschlagen", "error")
        return redirect(url_for("admin_auftraege") + "#paket")

    if len(code) < 3:
        return _out({"ok": False, "error": "Code zu kurz."}, 400)

    oid = parse_order_barcode(code)
    pending_id = session.get("versand_pending_id")
    if payload and payload.get("pending_id") not in (None, ""):
        try:
            pending_id = int(payload.get("pending_id"))
        except (TypeError, ValueError):
            pending_id = None

    if oid is not None and (
        code.upper().startswith(("ORD", "K", "A")) or pending_id is None
    ):
        order = get_order(oid)
        if order is None:
            return _out({"ok": False, "error": f"Bestellung #{oid} nicht gefunden."}, 404)
        if order.get("status") == "Storniert":
            return _out({"ok": False, "error": f"#{oid} ist storniert."}, 400)
        session["versand_pending_id"] = oid
        name = order.get("ship_name") or order.get("customer_name") or "Kunde"
        return _out(
            {
                "ok": True,
                "step": "need_tracking",
                "order_id": oid,
                "order_code": job_barcode(order.get("customer_id"), oid),
                "customer_number": customer_number(order.get("customer_id")),
                "order_number": order_number(oid),
                "customer": name,
                "email": order.get("guest_email") or order.get("customer_email") or "",
                "status": order.get("status"),
                "message": f"Bestellung #{oid} ({name}) — jetzt Post-Strichcode auf dem Paket scannen.",
            }
        )

    if not pending_id:
        return _out(
            {
                "ok": False,
                "error": "Zuerst Packzettel scannen (ORD…). Dann den Post-Strichcode.",
            },
            400,
        )

    ok, detail, mail_how = mark_order_shipped(int(pending_id), code)
    if not ok:
        return _out({"ok": False, "error": detail}, 400)
    session.pop("versand_pending_id", None)
    order = get_order(int(pending_id))
    msg = (
        f"#{pending_id} versendet an {order.get('ship_name') if order else ''} "
        f"· Sendung {detail}"
    )
    if mail_how:
        msg += f" · Mail: {mail_how}"
    return _out(
        {
            "ok": True,
            "step": "shipped",
            "order_id": int(pending_id),
            "tracking": detail,
            "mail": mail_how,
            "message": msg,
        }
    )


@app.route("/admin/fertigung/scan", methods=["POST"])
@admin_or_scan_token
def admin_fertigung_scan():
    payload = request.get_json(silent=True) if request.is_json else None
    if payload:
        code = str(payload.get("code") or payload.get("barcode") or "")
    else:
        code = request.form.get("code") or request.form.get("barcode") or ""
    code = re.sub(r"\s+", "", code).strip()
    oid = parse_order_barcode(code)
    if oid is None:
        return {"ok": False, "error": "Kein Auftrags-Barcode (K…A… / A…)."}, 400
    order = get_order(oid)
    if order is None:
        return {"ok": False, "error": f"Auftrag {order_number(oid)} nicht gefunden."}, 404
    status = order.get("status") or ""
    knr = customer_number(order.get("customer_id"))
    anr = order_number(oid)
    name = order.get("ship_name") or order.get("customer_name") or "Kunde"
    if status == "In Bearbeitung":
        ok, detail, _mail = mark_order_packed(oid)
        if not ok:
            return {"ok": False, "error": detail}, 400
        return {
            "ok": True,
            "step": "packed",
            "order_id": oid,
            "customer_number": knr,
            "order_number": anr,
            "message": f"{anr} / {knr} ({name}) — Verpackt. Versandetikett in Warteschlange (Absender/Empfänger). Als Nächstes Post-Strichcode scannen.",
        }
    if status == "Verpackt":
        return {
            "ok": True,
            "step": "packed",
            "already": True,
            "order_id": oid,
            "customer_number": knr,
            "order_number": anr,
            "message": f"{anr} ist schon verpackt — jetzt Post-Strichcode scannen.",
        }
    ok, detail, mail_how = mark_order_started(oid)
    if not ok:
        return {"ok": False, "error": detail}, 400
    if detail == "already":
        msg = f"{anr} / {knr} ({name}) ist bereits in Bearbeitung."
    else:
        msg = f"{anr} / {knr} ({name}) — Kunde sieht jetzt «In Bearbeitung»."
        if mail_how:
            msg += f" · Mail: {mail_how}"
    return {
        "ok": True,
        "step": "in_progress",
        "order_id": oid,
        "customer_number": knr,
        "order_number": anr,
        "already": detail == "already",
        "mail": mail_how,
        "message": msg,
    }


@app.route("/admin/order/<int:order_id>/lieferschein.pdf")
@admin_required
def admin_order_lieferschein(order_id: int):
    order = get_order(order_id)
    if order is None:
        flash(f"Bestellung #{order_id} nicht gefunden.", "error")
        return redirect(url_for("admin"))
    from order_docs import named_pdf_filename

    saved = save_order_documents(order, LEGAL)
    pdf_path = saved.get("lieferschein")
    pdf = pdf_path.read_bytes() if pdf_path and pdf_path.is_file() else build_delivery_note_pdf(order, LEGAL)
    fname = named_pdf_filename("Lieferschein", order)
    return Response(
        pdf,
        mimetype="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{fname}"'},
    )


@app.route("/admin/order/<int:order_id>/zoll.pdf")
@admin_required
def admin_order_zoll_pdf(order_id: int):
    order = get_order(order_id)
    if order is None:
        flash(f"Bestellung #{order_id} nicht gefunden.", "error")
        return redirect(url_for("admin"))
    customs = get_customs_document(order_id)
    pdf = build_customs_pdf(order, customs, LEGAL)
    if not pdf:
        flash("Kein Zollformular (Inland Schweiz).", "error")
        return redirect(url_for("admin_order", order_id=order_id))
    anr = order.get("order_number") or order_number(order_id)
    kind = customs["form_type"] if customs else "CN22"
    return Response(
        pdf,
        mimetype="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{kind}-{anr}.pdf"'},
    )


@app.route("/admin/auftragseingang")
@admin_required
def admin_auftragseingang():
    return redirect(url_for("admin_auftraege"))


@app.route("/admin/fertigung/start/<int:order_id>", methods=["POST"])
@admin_required
def admin_fertigung_start(order_id: int):
    ok, detail, mail_how = mark_order_started(order_id)
    if not ok:
        flash(detail, "error")
    elif detail == "already":
        flash("War schon in Bearbeitung.", "success")
    else:
        msg = "Fertigung gestartet — Kunde sieht «In Bearbeitung»."
        if mail_how:
            msg += f" Mail: {mail_how}"
        flash(msg, "success")
    nxt = (request.form.get("next") or "").strip()
    if nxt.startswith("/admin"):
        return redirect(nxt)
    return redirect(url_for("admin_auftraege"))


@app.route("/admin/order/<int:order_id>/rechnung")
@admin_required
def admin_order_rechnung(order_id: int):
    order = get_order(order_id)
    if order is None:
        flash(f"Bestellung #{order_id} nicht gefunden.", "error")
        return redirect(url_for("admin"))
    return render_template(
        "rechnung.html",
        order=order,
        kind=invoice_kind(order),
        seller=LEGAL,
        back_url=url_for("admin_order", order_id=order_id),
        pdf_url=url_for("admin_order_rechnung_pdf", order_id=order_id),
    )


@app.route("/admin/order/<int:order_id>/rechnung.pdf")
@admin_required
def admin_order_rechnung_pdf(order_id: int):
    order = get_order(order_id)
    if order is None:
        flash(f"Bestellung #{order_id} nicht gefunden.", "error")
        return redirect(url_for("admin"))
    kind = invoice_kind(order)
    save_order_documents(order, LEGAL)
    data = build_invoice_pdf(order, LEGAL, kind)
    return Response(
        data,
        mimetype="application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="{invoice_filename(order_id, kind, order)}"'
        },
    )


@app.route("/admin/dokumente")
@admin_required
def admin_dokumente():
    # Volle Sync: alle bezahlten Shop-Bestellungen (inkl. Gast) → PDFs am Kundenkonto
    sync_shop_order_documents()
    customers = [c for c in list_customers() if int(c.get("order_count") or 0) > 0]
    return render_template(
        "admin_dokumente.html",
        customers=customers,
    )


@app.route("/admin/dokumente/kunde/<int:customer_id>")
@admin_required
def admin_dokumente_kunde(customer_id: int):
    from datetime import datetime as _dt

    customer = get_customer(customer_id)
    if customer is None:
        flash("Kunde nicht gefunden.", "error")
        return redirect(url_for("admin_dokumente"))
    # Sync nur dieses Kundenkontos mit dem Shop
    sync_shop_order_documents(customer_id)
    orders = get_customer_orders(customer_id)
    docs = refresh_customer_documents(customer_id, [dict(o) for o in orders], LEGAL)
    for d in docs:
        d["mtime_label"] = _dt.utcfromtimestamp(d["mtime"]).strftime("%Y-%m-%d %H:%M UTC")
        d["size_kb"] = max(1, int(round(d["size"] / 1024)))
    cust = dict(customer)
    cust["is_guest"] = not bool((cust.get("password_hash") or "").strip())
    return render_template(
        "admin_dokumente_kunde.html",
        customer=cust,
        orders=orders,
        docs=docs,
    )


@app.route("/admin/dokumente/datei/<path:filename>")
@admin_required
def admin_dokument_file(filename: str):
    from order_docs import build_pdf_bytes_for_filename, resolve_doc

    path = resolve_doc(filename)
    if path is not None and path.is_file():
        data = path.read_bytes()
    else:
        data = build_pdf_bytes_for_filename(filename, LEGAL, get_order)
    if not data:
        flash("Dokument nicht gefunden.", "error")
        return redirect(url_for("admin_dokumente"))
    safe_name = Path(filename).name
    return Response(
        data,
        mimetype="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{safe_name}"'},
    )


@app.route("/admin/dokumente/test", methods=["POST"])
@admin_required
def admin_dokumente_test():
    flash("Bitte zuerst einen Kunden wählen.", "success")
    return redirect(url_for("admin_dokumente"))


@app.route("/admin/export.csv")
@admin_required
def admin_export_csv():
    orders = get_all_orders()
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    writer.writerow(
        [
            "id",
            "datum",
            "status",
            "positionen",
            "waren_chf",
            "versand_chf",
            "land",
            "kunde",
            "tracking",
            "zahlung",
            "notiz",
        ]
    )
    for o in orders:
        writer.writerow(
            [
                o["id"],
                o["created_at"],
                o["status"],
                o["product_name"],
                f"{o['price_eur']:.2f}",
                f"{float(o['shipping_chf'] or 0):.2f}",
                o["ship_country"] or "",
                o.get("customer_name") or o.get("ship_name") or "",
                o["tracking_number"] or "",
                o.get("payment_method") or "",
                o.get("notes") or "",
            ]
        )
    data = buf.getvalue().encode("utf-8-sig")
    return Response(
        data,
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=bestellungen.csv"},
    )


@app.route("/admin/order/<int:order_id>/zoll")
@admin_required
def admin_order_customs(order_id: int):
    order = get_order(order_id)
    if order is None:
        flash(f"Bestellung #{order_id} nicht gefunden.", "error")
        return redirect(url_for("admin"))
    customs = get_customs_document(order_id)
    if customs is None:
        flash("Kein Zolldokument (Inland Schweiz oder keine Adresse).", "error")
        return redirect(url_for("admin"))
    return render_template(
        "admin_customs.html",
        order=order,
        customs=customs,
    )


init_db()


if __name__ == "__main__":
    init_db()
    print("Panel Shop: http://127.0.0.1:5000")
    print("Konto:      http://127.0.0.1:5000/konto")
    print("Admin:      http://127.0.0.1:5000/admin")
    print("Lager:      http://127.0.0.1:5000/admin/lager")
    print("Druck-Logs: panel_shop/print_output/")
    app.run(debug=True, host="127.0.0.1", port=5000)
