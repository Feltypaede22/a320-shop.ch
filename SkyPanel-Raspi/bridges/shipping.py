"""Versandlabel-Druck (Simulation), Lieferzeiten und CN22/CN23-Zolldokumente."""
from __future__ import annotations

import json
import os
import random
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
PRINT_DIR = APP_DIR / "print_output"

CH_COUNTRY_ALIASES = frozenset(
    {"schweiz", "switzerland", "ch", "suisse", "svizzera", "swiss"}
)

UK_COUNTRY_ALIASES = frozenset(
    {
        "uk",
        "gb",
        "england",
        "united kingdom",
        "großbritannien",
        "grossbritannien",
        "great britain",
        "vereinigtes königreich",
        "vereinigtes koenigreich",
    }
)

EU_COUNTRY_ALIASES = frozenset(
    {
        "deutschland",
        "germany",
        "de",
        "österreich",
        "osterreich",
        "austria",
        "at",
        "frankreich",
        "france",
        "fr",
        "italien",
        "italy",
        "it",
        "niederlande",
        "netherlands",
        "nl",
        "belgien",
        "belgium",
        "be",
        "luxemburg",
        "luxembourg",
        "lu",
        "spanien",
        "spain",
        "es",
        "portugal",
        "pt",
        "polen",
        "poland",
        "pl",
        "tschechien",
        "czech",
        "cz",
        "dänemark",
        "danemark",
        "denmark",
        "dk",
        "schweden",
        "sweden",
        "se",
        "finnland",
        "finland",
        "fi",
        "irland",
        "ireland",
        "ie",
        "ungarn",
        "hungary",
        "hu",
        "rumänien",
        "rumanien",
        "romania",
        "ro",
        "slowakei",
        "slovakia",
        "sk",
        "slowenien",
        "slovenia",
        "si",
        "kroatien",
        "croatia",
        "hr",
        "griechenland",
        "greece",
        "gr",
        "bulgarien",
        "bulgaria",
        "bg",
        "estland",
        "estonia",
        "ee",
        "lettland",
        "latvia",
        "lv",
        "litauen",
        "lithuania",
        "lt",
        "malta",
        "mt",
        "zypern",
        "cyprus",
        "cy",
    }
)

# post.ch Begleitpapiere Kleinwaren International: CN 22 bis CHF 1000, darüber CN 23
CN22_VALUE_LIMIT_CHF = 1000.0

SENDER = {
    "name": "Patrick Schmid / SkyPanel Store",
    "street": "Werkstrasse 12",
    "city": "8005 Zürich",
    "country": "Schweiz",
}

DELIVERY_ZONES = [
    {
        "id": "ch",
        "label": "Schweiz (CH)",
        "label_en": "Switzerland (CH)",
        "min_days": 1,
        "max_days": 2,
        "note": "PostPac Economy (online)",
        "note_en": "PostPac Economy (online)",
        "customs": False,
        # 9.00 Listenpreis minus 1.50 Online-Rabatt, bis 2 kg
        "shipping_chf": 7.50,
    },
    {
        "id": "eu",
        "label": "Deutschland / EU",
        "label_en": "Germany / EU",
        "min_days": 3,
        "max_days": 6,
        "note": "Kleinwaren International Europa",
        "note_en": "Small goods international Europe",
        "customs": True,
        # Referenz 1 kg (genaue Stufe je Panelgewicht)
        "shipping_chf": 20.50,
    },
    {
        "id": "uk",
        "label": "England / UK",
        "label_en": "United Kingdom",
        "min_days": 5,
        "max_days": 9,
        "note": "Kleinwaren International Europa",
        "note_en": "Small goods international Europe",
        "customs": True,
        "shipping_chf": 20.50,
    },
    {
        "id": "world",
        "label": "Rest der Welt",
        "label_en": "Rest of world",
        "min_days": 7,
        "max_days": 15,
        "note": "Kleinwaren International Welt",
        "note_en": "Small goods international world",
        "customs": True,
        "shipping_chf": 27.50,
    },
]

# post.ch Stand 1.1.2026 — Kleinwaren International (bis 2 kg), MWST-befreit
# (max. kg, Europa CHF, übrige Länder CHF)
KLEINWAREN_BRACKETS = (
    (0.10, 4.50, 7.50),
    (0.25, 9.50, 12.50),
    (0.50, 14.50, 17.50),
    (1.00, 20.50, 27.50),
    (1.50, 25.50, 32.50),
    (2.00, 30.50, 37.50),
)
POSTPAC_ECONOMY_2KG = 9.00
POSTPAC_ONLINE_RABATT = 1.50
CH_SHIPPING_CHF = POSTPAC_ECONOMY_2KG - POSTPAC_ONLINE_RABATT  # 7.50

COUNTRY_CHOICES = [
    ("Schweiz", "Schweiz (CH)"),
    ("Deutschland", "Deutschland (DE)"),
    ("Österreich", "Österreich (AT)"),
    ("Frankreich", "Frankreich (FR)"),
    ("Niederlande", "Niederlande (NL)"),
    ("Italien", "Italien (IT)"),
    ("England", "England / UK"),
    ("USA", "USA"),
    ("Kanada", "Kanada"),
    ("Australien", "Australien"),
    ("Japan", "Japan"),
]

READY_TO_SHIP_DAYS = 2
SIMULATE_PRINT = True  # False: win32print auf LABEL_PRINTER / CUSTOMS_PRINTER

# Windows-Druckernamen (Systemsteuerung → Drucker). Umgebungsvariablen überschreiben.
LABEL_PRINTER_NAME = os.environ.get("LABEL_PRINTER", "SkyPanel Label")
CUSTOMS_PRINTER_NAME = os.environ.get("CUSTOMS_PRINTER", "SkyPanel Zoll")
PRINT_LABEL_DIR = PRINT_DIR / "etikett_drucker"
PRINT_CUSTOMS_DIR = PRINT_DIR / "zoll_drucker"

POST_CH_URLS = {
    "home": "https://www.post.ch/de",
    "pakete": "https://www.post.ch/de/pakete-versenden",
    "geschaeft": "https://www.post.ch/de/geschaeftlich/thema-versenden",
    "online": "https://www.post.ch/de/online-services",
}

# Optional echte API: POST_CH_CLIENT_ID, POST_CH_CLIENT_SECRET, POST_CH_FRANKING_LICENSE
POST_CH_CLIENT_ID = os.environ.get("POST_CH_CLIENT_ID", "").strip()
POST_CH_CLIENT_SECRET = os.environ.get("POST_CH_CLIENT_SECRET", "").strip()
POST_CH_FRANKING_LICENSE = os.environ.get("POST_CH_FRANKING_LICENSE", "").strip()


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def format_chf(amount) -> str:
    """Schweizer Preisdarstellung: 50.- bzw. 19.50."""
    value = float(amount or 0)
    if abs(value - round(value)) < 1e-9:
        return f"{int(round(value))}.-"
    return f"{value:.2f}"


def normalize_country(country: str | None) -> str:
    return (country or "").strip().lower()


def is_switzerland(country: str | None) -> bool:
    normalized = normalize_country(country)
    if not normalized:
        return False
    if normalized in CH_COUNTRY_ALIASES:
        return True
    return normalized.startswith("schweiz") or normalized.startswith("switzerland")


def is_uk(country: str | None) -> bool:
    normalized = normalize_country(country)
    if not normalized:
        return False
    if normalized in UK_COUNTRY_ALIASES:
        return True
    return "united kingdom" in normalized or "großbrit" in normalized or "grossbrit" in normalized


def is_eu(country: str | None) -> bool:
    normalized = normalize_country(country)
    if not normalized:
        return False
    if normalized in EU_COUNTRY_ALIASES:
        return True
    return any(
        normalized.startswith(prefix)
        for prefix in ("deutsch", "german", "öster", "oster", "frank", "ital")
    )


def delivery_zone_for_country(country: str | None) -> dict:
    if is_switzerland(country):
        return DELIVERY_ZONES[0]
    if is_uk(country):
        return DELIVERY_ZONES[2]
    if is_eu(country):
        return DELIVERY_ZONES[1]
    if normalize_country(country):
        return DELIVERY_ZONES[3]
    return DELIVERY_ZONES[1]


def shipping_chf_for(country: str | None, weight_kg: float | None = 1.0) -> float:
    """
    Offizielle Post.ch-Tarife (1.1.2026):
    CH = PostPac Economy bis 2 kg inkl. Online-Rabatt.
    Ausland = Kleinwaren International nach Gewicht (Europa / übrige Länder).
    """
    weight = max(0.0, float(weight_kg or 1.0))
    zone = delivery_zone_for_country(country)
    if zone["id"] == "ch":
        return CH_SHIPPING_CHF
    europa = zone["id"] in ("eu", "uk")
    for max_kg, eu_price, world_price in KLEINWAREN_BRACKETS:
        if weight <= max_kg + 1e-9:
            return eu_price if europa else world_price
    return 36.00  # PostPac International bis 2 kg, falls > 2 kg


def estimate_delivery(country: str | None, weight_kg: float | None = 1.0) -> dict:
    zone = delivery_zone_for_country(country)
    # Versand ab Schweiz: jedes Nicht-CH-Land braucht eine simulierte CN22/CN23.
    customs_required = not is_switzerland(country) and bool(normalize_country(country))
    if not normalize_country(country):
        customs_required = zone["id"] != "ch"
    shipping = shipping_chf_for(country, weight_kg)
    try:
        from i18n import current_lang
        lang = current_lang()
    except Exception:  # noqa: BLE001
        lang = "de"
    en = lang == "en"
    label = zone.get("label_en") if en else zone["label"]
    note = zone.get("note_en") if en else zone["note"]
    if en:
        range_text = f"{zone['min_days']}–{zone['max_days']} working days"
        ready = f"Ready to ship in {READY_TO_SHIP_DAYS} days"
    else:
        range_text = f"{zone['min_days']}–{zone['max_days']} Werktage"
        ready = f"Versandfertig in {READY_TO_SHIP_DAYS} Tagen"
    return {
        "zone_id": zone["id"],
        "label": label or zone["label"],
        "min_days": zone["min_days"],
        "max_days": zone["max_days"],
        "range_text": range_text,
        "note": note or zone["note"],
        "customs_required": customs_required,
        "ready_to_ship": ready,
        "shipping_chf": shipping,
        "shipping_text": f"{format_chf(shipping)} CHF",
    }


def generate_tracking_number(order_id: int) -> str:
    """Keine erfundenen 99.-Postnummern — die vergibt nur die Post."""
    return ""


def lookup_swiss_post_tracking(code: str) -> str:
    """free | active | unknown — Track & Trace der Post, ohne Barcode zu reservieren."""
    code = (code or "").strip()
    if len(code) < 6:
        return "unknown"
    url = (
        "https://www.post.ch/swisspost-tracking?formattedParcelCodes="
        + urllib.parse.quote(code, safe="")
    )
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; SkyPanelShop/1.0)",
            "Accept-Language": "de-CH,de;q=0.9",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            html = resp.read().decode("utf-8", "replace")
    except Exception:
        return "unknown"
    text = html.lower()
    not_found = (
        "nicht gefunden" in text
        or "konnte nicht gefunden" in text
        or "no matching" in text
        or "no result" in text
        or "0 result" in text
    )
    has_hit = (
        "sendungsinformationen" in text
        or "lieferung" in text
        or "zugestellt" in text
        or "unterwegs" in text
        or "eingeliefert" in text
        or "distribution" in text
        or "eventlist" in text
        or "tracking-event" in text
    )
    if not_found and not has_hit:
        return "free"
    if has_hit and not not_found:
        return "active"
    if has_hit:
        return "active"
    return "unknown"


def ensure_tracking_number(conn: sqlite3.Connection, order_id: int) -> str:
    row = conn.execute(
        "SELECT tracking_number FROM orders WHERE id = ?", (order_id,)
    ).fetchone()
    if row and row["tracking_number"]:
        return row["tracking_number"]
    return ""


def _product_customs(row: sqlite3.Row) -> dict:
    return {
        "weight_kg": float(row["customs_weight_kg"] or 1.2),
        "hs_code": row["customs_hs_code"] or "9504.5000",
        "value_chf": float(row["customs_value_chf"] or 50.0),
        "name": row["product_name"] or "Flight Simulator Panel",
    }


def _order_shipping_row(conn: sqlite3.Connection, order_id: int) -> sqlite3.Row | None:
    return conn.execute(
        """
        SELECT o.id, o.tracking_number, o.ship_name, o.ship_street, o.ship_city,
               o.ship_country, o.customer_id,
               p.name AS product_name, p.price_eur,
               p.customs_weight_kg, p.customs_hs_code, p.customs_value_chf,
               c.name AS customer_name, c.street AS customer_street,
               c.city AS customer_city, c.country AS customer_country
        FROM orders o
        LEFT JOIN products p ON p.id = o.product_id
        LEFT JOIN customers c ON c.id = o.customer_id
        WHERE o.id = ?
        """,
        (order_id,),
    ).fetchone()


def _as_line(item) -> dict:
    data = dict(item)
    try:
        qty = int(data.get("quantity") or 1)
    except (TypeError, ValueError):
        qty = 1
    try:
        weight = float(data.get("weight_kg") if data.get("weight_kg") is not None else 0)
    except (TypeError, ValueError):
        weight = 0.0
    try:
        unit = float(data.get("unit_price_chf") if data.get("unit_price_chf") is not None else 0)
    except (TypeError, ValueError):
        unit = 0.0
    try:
        customs_val = float(data.get("customs_value_chf") or 0)
    except (TypeError, ValueError):
        customs_val = 0.0
    data["quantity"] = qty if qty > 0 else 1
    data["weight_kg"] = weight
    data["unit_price_chf"] = unit
    data["customs_value_chf"] = customs_val
    data["name"] = data.get("name") or "Panel"
    data["customs_hs_code"] = (data.get("customs_hs_code") or "9504.5000")
    return data


def get_order_line_items(conn: sqlite3.Connection, order_id: int) -> list:
    try:
        items = conn.execute(
            """
            SELECT oi.id, oi.order_id, oi.product_id, oi.quantity, oi.unit_price_chf,
                   oi.weight_kg, oi.name, p.customs_value_chf, p.customs_hs_code
            FROM order_items oi
            LEFT JOIN products p ON p.id = oi.product_id
            WHERE oi.order_id = ? ORDER BY oi.id
            """,
            (order_id,),
        ).fetchall()
    except sqlite3.OperationalError:
        items = []
    if items:
        return [_as_line(i) for i in items]
    row = conn.execute(
        """
        SELECT o.product_id, p.name, p.price_eur, p.customs_weight_kg
        FROM orders o
        LEFT JOIN products p ON p.id = o.product_id
        WHERE o.id = ?
        """,
        (order_id,),
    ).fetchone()
    if row is None or not row["product_id"]:
        return []
    return [
        _as_line(
            {
                "id": 0,
                "order_id": order_id,
                "product_id": row["product_id"],
                "quantity": 1,
                "unit_price_chf": float(row["price_eur"] or 0),
                "weight_kg": float(row["customs_weight_kg"] or 1.0),
                "name": row["name"] or "Panel",
            }
        )
    ]


def order_shipment_totals(conn: sqlite3.Connection, order_id: int) -> dict:
    items = get_order_line_items(conn, order_id)
    weight = sum(float(i["weight_kg"]) * int(i["quantity"]) for i in items)
    value = sum(float(i["unit_price_chf"]) * int(i["quantity"]) for i in items)
    names = ", ".join(f"{i['name']} ×{i['quantity']}" for i in items) or "Panel"
    return {
        "items": items,
        "weight_kg": weight or 1.0,
        "value_chf": value,
        "names": names,
    }


def apply_ship_address(
    conn: sqlite3.Connection,
    order_id: int,
    name: str,
    street: str,
    city: str,
    country: str,
) -> None:
    conn.execute(
        """
        UPDATE orders SET ship_name=?, ship_street=?, ship_city=?, ship_country=?
        WHERE id = ?
        """,
        (name.strip(), street.strip(), city.strip(), country.strip(), order_id),
    )


def _resolve_destination(row: sqlite3.Row) -> dict[str, str]:
    name = (row["ship_name"] or row["customer_name"] or "Kunde").strip()
    street = (row["ship_street"] or row["customer_street"] or "").strip()
    city = (row["ship_city"] or row["customer_city"] or "").strip()
    country = (row["ship_country"] or row["customer_country"] or "").strip()
    return {"name": name, "street": street, "city": city, "country": country}


def create_customs_document(
    conn: sqlite3.Connection, order_id: int, replace: bool = False,
) -> sqlite3.Row | None:
    """CN22 (≤300 CHF) oder CN23 (>300 CHF) für Lieferungen außerhalb der Schweiz."""
    row = _order_shipping_row(conn, order_id)
    if row is None:
        return None

    totals = order_shipment_totals(conn, order_id)
    dest = _resolve_destination(row)
    if is_switzerland(dest["country"]) or not dest["country"]:
        conn.execute("DELETE FROM customs_documents WHERE order_id = ?", (order_id,))
        return None

    existing = conn.execute(
        "SELECT id, recipient_country FROM customs_documents WHERE order_id = ?",
        (order_id,),
    ).fetchone()
    if existing and not replace and (existing["recipient_country"] or "") == dest["country"]:
        return conn.execute(
            "SELECT * FROM customs_documents WHERE order_id = ?", (order_id,)
        ).fetchone()
    if existing:
        conn.execute("DELETE FROM customs_documents WHERE order_id = ?", (order_id,))

    contents = []
    for item in totals["items"]:
        qty = int(item["quantity"])
        unit_sold = float(item["unit_price_chf"] or 0)
        try:
            unit_decl = float(item["customs_value_chf"] or 0)
        except (KeyError, TypeError, ValueError):
            unit_decl = 0.0
        declared_unit = unit_decl if unit_decl > 0 else unit_sold
        try:
            hs = (item["customs_hs_code"] or "").strip() or "9504.5000"
        except (KeyError, TypeError):
            hs = "9504.5000"
        contents.append(
            {
                "description": (
                    f"A320 Flugsimulator-Hardware / flight-sim hardware: "
                    f"{item['name']} (kein Spielzeug / not a toy)"
                ),
                "quantity": qty,
                "weight_kg": float(item["weight_kg"]) * qty,
                "value_chf": declared_unit * qty,
                "hs_code": hs,
                "origin_country": "CH",
            }
        )
    value_chf = sum(c["value_chf"] for c in contents) or totals["value_chf"]
    weight_kg = totals["weight_kg"]
    form_type = "CN23" if value_chf > CN22_VALUE_LIMIT_CHF else "CN22"

    form_data = {
        "form_type": form_type,
        "sender": SENDER,
        "recipient": dest,
        "contents": contents,
        "total_weight_kg": weight_kg,
        "total_value_chf": value_chf,
        "category": "sale_of_goods",
        "origin": "CH",
    }

    created = utc_now()
    conn.execute(
        """
        INSERT INTO customs_documents (
            order_id, form_type, recipient_name, recipient_street,
            recipient_city, recipient_country, item_description,
            item_value_eur, item_weight_kg, hs_code, content_json, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            order_id,
            form_type,
            dest["name"],
            dest["street"],
            dest["city"],
            dest["country"],
            totals["names"],
            value_chf,
            weight_kg,
            "9504.5000",
            json.dumps(form_data, ensure_ascii=False, indent=2),
            created,
        ),
    )
    return conn.execute(
        "SELECT * FROM customs_documents WHERE order_id = ?", (order_id,)
    ).fetchone()


def build_label_text(
    order_id: int,
    tracking: str,
    dest: dict[str, str],
    product_name: str,
    customs: sqlite3.Row | None,
    delivery: dict | None = None,
) -> str:
    lines = [
        "=" * 48,
        "  VERSANDLABEL / SHIPPING LABEL",
        "=" * 48,
        "",
        f"Bestellung / Order:     #{order_id}",
        f"Sendungsnr. / Tracking: {tracking}",
        f"Produkt / Product:      {product_name}",
        "",
        "ABSENDER / SENDER:",
        f"  {SENDER['name']}",
        f"  {SENDER['street']}",
        f"  {SENDER['city']}, {SENDER['country']}",
        "",
        "EMPFÄNGER / RECIPIENT:",
        f"  {dest['name']}",
        f"  {dest['street']}",
        f"  {dest['city']}",
        f"  {dest['country']}",
        "",
    ]

    if delivery:
        lines.extend(
            [
                f"LIEFERZEIT / TRANSIT: {delivery['range_text']} ({delivery['label']})",
                f"                      {delivery['ready_to_ship']}",
                f"VERSAND / SHIPPING:   {delivery.get('shipping_text', '')}",
                "",
            ]
        )

    if customs:
        lines.extend(
            [
                "-" * 48,
                f"ZOLL / CUSTOMS: {customs['form_type']} (simuliert / simulated)",
                f"  Waren / Goods: {customs['item_description']}",
                f"  Wert / Value:  {customs['item_value_eur']:.2f} CHF",
                f"  Gewicht / Weight: {customs['item_weight_kg']:.2f} kg",
                f"  HS-Code: {customs['hs_code']}",
                f"  -> Zolldokument DB #{customs['id']}",
                "",
            ]
        )
    else:
        lines.extend(["ZOLL / CUSTOMS: Kein CN22/CN23 (Inland Schweiz / domestic CH)", ""])

    lines.extend(["=" * 48, f"Erstellt: {utc_now()}", "=" * 48])
    return "\n".join(lines)


def _simulate_print_to_file(
    order_id: int, label_text: str, folder: Path | None = None, prefix: str = "label",
) -> Path:
    out = folder or PRINT_DIR
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    path = out / f"{prefix}_order_{order_id}_{stamp}.txt"
    path.write_text(label_text, encoding="utf-8")
    return path


def _try_windows_print(text: str, printer_name: str, doc_title: str) -> str:
    """Echter Druck nur wenn SIMULATE_PRINT=False und pywin32 installiert ist."""
    if SIMULATE_PRINT:
        return f"simuliert → {printer_name}"
    try:
        import win32print  # type: ignore
        import win32ui  # type: ignore
    except ImportError:
        return "pywin32 fehlt (pip install pywin32)"
    try:
        printer = printer_name or win32print.GetDefaultPrinter()
        hdc = win32ui.CreateDC()
        hdc.CreatePrinterDC(printer)
        hdc.StartDoc(doc_title)
        hdc.StartPage()
        font = win32ui.CreateFont({"name": "Consolas", "height": 22})
        hdc.SelectObject(font)
        y = 80
        for line in text.splitlines():
            hdc.TextOut(80, y, line[:120])
            y += 28
            if y > 2800:
                hdc.EndPage()
                hdc.StartPage()
                y = 80
        hdc.EndPage()
        hdc.EndDoc()
        hdc.DeleteDC()
        return f"gedruckt: {printer}"
    except Exception as exc:  # noqa: BLE001 — Druckerfehler nicht den Shop killen
        return f"Druckerfehler ({printer_name}): {exc}"


def build_customs_print_text(
    order_id: int,
    tracking: str,
    dest: dict[str, str],
    customs: sqlite3.Row | None,
    line_items: list,
) -> str:
    """CN22/CN23-Druckvorlage, Zeilen aus der Bestellung."""
    lines = [
        "=" * 48,
        f"  {(customs['form_type'] if customs else 'CN22')} ZOLLDEKLARATION / CUSTOMS DECLARATION",
        "=" * 48,
        "",
        f"Bestellung / Order:     #{order_id}",
        f"Sendungsnr. / Tracking: {tracking}",
        "",
        "ABSENDER / SENDER (CH):",
        f"  {SENDER['name']}",
        f"  {SENDER['street']}",
        f"  {SENDER['city']}, {SENDER['country']}",
        "",
        "EMPFÄNGER / RECIPIENT:",
        f"  {dest.get('name') or ''}",
        f"  {dest.get('street') or ''}",
        f"  {dest.get('city') or ''}",
        f"  {dest.get('country') or ''}",
        "",
        "INHALT / CONTENTS (from order):",
        "-" * 48,
    ]
    for item in line_items:
        qty = int(item["quantity"])
        name = item["name"]
        val = float(item["unit_price_chf"]) * qty
        w = float(item["weight_kg"]) * qty
        lines.append(f"  {qty}× {name}")
        lines.append("     A320 Flugsimulator-Hardware / flight-sim hardware (kein Spielzeug / not a toy)")
        lines.append(f"     {w:.2f} kg · {val:.2f} CHF · HS 9504.5000 · Ursprung/Origin CH")
    if customs:
        lines.extend(
            [
                "-" * 48,
                f"Gesamt / Total: {float(customs['item_value_eur'] or 0):.2f} CHF · "
                f"{float(customs['item_weight_kg'] or 0):.2f} kg",
                "Kategorie / Category: Verkauf Simulator-Hardware / sale of simulator hardware",
            ]
        )
    else:
        lines.append("(Inland Schweiz — kein Zollformular / domestic CH — no customs form)")
    lines.extend(["", "=" * 48, f"Erstellt: {utc_now()}", "=" * 48])
    return "\n".join(lines)


def build_post_handoff(conn: sqlite3.Connection, order_id: int) -> dict | None:
    """Datenblock für post.ch: Felder zum Kopieren + Links (Website füllt sich nicht selbst)."""
    row = _order_shipping_row(conn, order_id)
    if row is None:
        return None
    dest = _resolve_destination(row)
    totals = order_shipment_totals(conn, order_id)
    tracking = (row["tracking_number"] or "") if row else ""
    content_lines = []
    for item in totals["items"]:
        content_lines.append(
            f"{int(item['quantity'])}× {item['name']} — "
            f"A320 Flugsimulator-Hardware / flight-sim hardware, HS 9504.5000, "
            f"Ursprung/Origin CH, "
            f"{float(item['weight_kg']) * int(item['quantity']):.2f} kg, "
            f"{float(item['unit_price_chf']) * int(item['quantity']):.2f} CHF"
        )
    contents = "\n".join(content_lines)
    paste = "\n".join(
        [
            dest["name"],
            dest["street"],
            dest["city"],
            dest["country"],
            "",
            f"Gewicht: {totals['weight_kg']:.2f} kg",
            f"Wert: {totals['value_chf']:.2f} CHF",
            "Inhalt:",
            contents,
        ]
    )
    api_ready = bool(POST_CH_CLIENT_ID and POST_CH_CLIENT_SECRET and POST_CH_FRANKING_LICENSE)
    return {
        "order_id": order_id,
        "name": dest["name"],
        "street": dest["street"],
        "city": dest["city"],
        "country": dest["country"],
        "weight_kg": totals["weight_kg"],
        "value_chf": totals["value_chf"],
        "contents": contents,
        "paste_block": paste,
        "tracking": tracking,
        "urls": {
            **POST_CH_URLS,
            "tracking": (
                "https://www.post.ch/swisspost-tracking?formattedParcelCodes="
                + tracking
                if tracking
                else POST_CH_URLS["pakete"]
            ),
        },
        "api_configured": api_ready,
        "label_printer": LABEL_PRINTER_NAME,
        "customs_printer": CUSTOMS_PRINTER_NAME,
    }


def try_swiss_post_barcode_api(handoff: dict) -> dict:
    """
    Echte Digital Commerce Barcode-API, falls Credentials gesetzt.
    Sonst klar als Simulation — post.ch-Website kann nicht vorausgefüllt werden.
    """
    if not handoff.get("api_configured"):
        return {
            "ok": True,
            "simulated": True,
            "message": (
                "Keine Post-API-Zugangsdaten. Sendung lokal erfasst "
                "(wie nach Bestätigen auf post.ch)."
            ),
        }
    # OAuth + generateAddressLabel wäre hier; ohne gültige Tokens nicht aufrufen.
    return {
        "ok": True,
        "simulated": True,
        "message": (
            "API-Variablen sind gesetzt, Demo ruft die Post noch nicht live auf. "
            "Nächster Schritt: OAuth gegen dcapi.apis.post.ch/barcode/v1."
        ),
    }


def drucke_etikett_und_zoll(
    conn: sqlite3.Connection, order_id: int, reason: str = "post_bestaetigt",
) -> dict | None:
    """Etikett auf Labeldrucker, CN22/CN23 auf zweiten Drucker (oder zwei Ordner)."""
    row = _order_shipping_row(conn, order_id)
    if row is None:
        return None

    tracking = ensure_tracking_number(conn, order_id)
    customs = create_customs_document(conn, order_id, replace=True)
    dest = _resolve_destination(row)
    totals = order_shipment_totals(conn, order_id)
    delivery = estimate_delivery(dest["country"], totals["weight_kg"])
    label_text = build_label_text(
        order_id, tracking, dest, totals["names"], customs, delivery,
    )
    label_text += f"\nTrigger: {reason}\nDrucker: {LABEL_PRINTER_NAME}\n"
    customs_text = build_customs_print_text(
        order_id, tracking, dest, customs, totals["items"],
    )
    customs_text += f"\nTrigger: {reason}\nDrucker: {CUSTOMS_PRINTER_NAME}\n"

    label_path = _simulate_print_to_file(
        order_id, label_text, PRINT_LABEL_DIR, "etikett",
    )
    customs_path = _simulate_print_to_file(
        order_id, customs_text, PRINT_CUSTOMS_DIR, "zoll",
    )
    _simulate_print_to_console(order_id, label_text)
    print(f"[DRUCK-SIMULATION] Zoll -> {CUSTOMS_PRINTER_NAME}")
    try:
        print(customs_text)
    except UnicodeEncodeError:
        print(customs_text.encode("ascii", "replace").decode("ascii"))

    label_print = _try_windows_print(label_text, LABEL_PRINTER_NAME, "SkyPanel Etikett")
    customs_print = _try_windows_print(
        customs_text, CUSTOMS_PRINTER_NAME, "SkyPanel Zoll CN22",
    )

    created = utc_now()
    conn.execute(
        """
        INSERT INTO shipping_labels (
            order_id, tracking_number, label_text, printed_at,
            print_file_path, trigger_reason, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            order_id,
            tracking,
            label_text + "\n\n--- ZOLL ---\n\n" + customs_text,
            created,
            f"{label_path} | {customs_path}",
            reason,
            created,
        ),
    )
    return {
        "tracking": tracking,
        "label_path": str(label_path),
        "customs_path": str(customs_path),
        "label_print": label_print,
        "customs_print": customs_print,
        "has_customs": customs is not None,
    }


def confirm_post_shipment(conn: sqlite3.Connection, order_id: int) -> dict | None:
    """Nach 'bei der Post bestätigt': Zoll aus Bestellung, zwei Drucker, Status Verpackt."""
    handoff = build_post_handoff(conn, order_id)
    if handoff is None:
        return None
    api = try_swiss_post_barcode_api(handoff)
    printed = drucke_etikett_und_zoll(conn, order_id, reason="post_bestaetigt")
    if printed is None:
        return None
    conn.execute(
        "UPDATE orders SET status = ? WHERE id = ?",
        ("Verpackt", order_id),
    )
    return {**printed, "api": api, "handoff": handoff}
    banner = f"[DRUCK-SIMULATION] Etikett Bestellung #{order_id}"
    print()
    print(banner)
    print("-" * len(banner))
    try:
        print(label_text)
    except UnicodeEncodeError:
        print(label_text.encode("ascii", "replace").decode("ascii"))
    print("-" * len(banner))
    print()


def _simulate_print_to_console(order_id: int, label_text: str) -> None:
    banner = f"[DRUCK-SIMULATION] Etikett Bestellung #{order_id}"
    print()
    print(banner)
    print("-" * len(banner))
    try:
        print(label_text)
    except UnicodeEncodeError:
        print(label_text.encode("ascii", "replace").decode("ascii"))
    print("-" * len(banner))
    print()


def drucke_etikett(conn: sqlite3.Connection, order_id: int, reason: str = "auto") -> str | None:
    """
    Simuliert Versandlabel-Druck (Datei + Konsole).
    Erstellt bei Bedarf Sendungsnummer und Zolldokument.
    """
    row = _order_shipping_row(conn, order_id)
    if row is None:
        print(f"[DRUCK] Bestellung #{order_id} nicht gefunden.")
        return None

    tracking = ensure_tracking_number(conn, order_id)
    customs = create_customs_document(conn, order_id)
    dest = _resolve_destination(row)
    totals = order_shipment_totals(conn, order_id)
    product_name = totals["names"]
    delivery = estimate_delivery(dest["country"], totals["weight_kg"])

    label_text = build_label_text(
        order_id, tracking, dest, product_name, customs, delivery,
    )
    label_text += f"\nTrigger: {reason}\n"

    # --- Optional: echter Druck unter Windows (pywin32) ---
    # pip install pywin32
    # import win32print
    # import win32ui
    #
    # def print_label_windows(label_text: str, printer_name: str | None = None) -> None:
    #     printer = printer_name or win32print.GetDefaultPrinter()
    #     hdc = win32ui.CreateDC()
    #     hdc.CreatePrinterDC(printer)
    #     hdc.StartDoc("SkyPanel Versandlabel")
    #     hdc.StartPage()
    #     font = win32ui.CreateFont({"name": "Consolas", "height": 24})
    #     hdc.SelectObject(font)
    #     y = 100
    #     for line in label_text.splitlines():
    #         hdc.TextOut(100, y, line)
    #         y += 32
    #     hdc.EndPage()
    #     hdc.EndDoc()
    #     hdc.DeleteDC()
    #
    # print_label_windows(label_text)

    # --- Optional: echter Druck unter macOS (CUPS) ---
    # import subprocess
    #
    # def print_label_mac(filepath: Path, printer_name: str | None = None) -> None:
    #     cmd = ["lp"]
    #     if printer_name:
    #         cmd.extend(["-d", printer_name])
    #     cmd.append(str(filepath))
    #     subprocess.run(cmd, check=True)
    #
    # print_label_mac(filepath)

    filepath = _simulate_print_to_file(order_id, label_text)
    _simulate_print_to_console(order_id, label_text)
    _try_windows_print(label_text, LABEL_PRINTER_NAME, "SkyPanel Versandlabel")

    if not SIMULATE_PRINT:
        # print_label_windows(label_text)
        # print_label_mac(filepath)
        pass

    created = utc_now()
    conn.execute(
        """
        INSERT INTO shipping_labels (
            order_id, tracking_number, label_text, printed_at,
            print_file_path, trigger_reason, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            order_id,
            tracking,
            label_text,
            created,
            str(filepath),
            reason,
            created,
        ),
    )
    return str(filepath)


def get_last_label(conn: sqlite3.Connection, order_id: int) -> sqlite3.Row | None:
    return conn.execute(
        """
        SELECT * FROM shipping_labels
        WHERE order_id = ?
        ORDER BY id DESC LIMIT 1
        """,
        (order_id,),
    ).fetchone()


def snapshot_customer_address_on_order(
    conn: sqlite3.Connection, order_id: int, customer_id: int | None,
) -> None:
    if not customer_id:
        return
    customer = conn.execute(
        "SELECT name, street, city, country FROM customers WHERE id = ?",
        (customer_id,),
    ).fetchone()
    if customer is None:
        return
    conn.execute(
        """
        UPDATE orders SET ship_name=?, ship_street=?, ship_city=?, ship_country=?
        WHERE id = ?
        """,
        (
            customer["name"],
            customer["street"],
            customer["city"],
            customer["country"],
            order_id,
        ),
    )


def apply_checkout_country(
    conn: sqlite3.Connection, order_id: int, ship_country: str | None,
) -> None:
    """Lieferland vom Produktseiten-Dropdown setzen, falls noch keine Adresse da ist."""
    country = (ship_country or "").strip()
    if not country:
        return
    row = conn.execute(
        "SELECT ship_country FROM orders WHERE id = ?", (order_id,)
    ).fetchone()
    if row and (row["ship_country"] or "").strip():
        return
    conn.execute(
        "UPDATE orders SET ship_country = ? WHERE id = ?",
        (country, order_id),
    )


def apply_shipping_cost(conn: sqlite3.Connection, order_id: int) -> float:
    """Versandkosten laut post.ch (Land + Panelgewicht) auf die Bestellung schreiben."""
    row = _order_shipping_row(conn, order_id)
    dest = _resolve_destination(row) if row else {"country": ""}
    totals = order_shipment_totals(conn, order_id)
    if totals["value_chf"] <= 0:
        amount = 0.0
    else:
        amount = shipping_chf_for(dest.get("country"), totals["weight_kg"])
    conn.execute(
        "UPDATE orders SET shipping_chf = ? WHERE id = ?",
        (amount, order_id),
    )
    return amount


def process_new_order(
    conn: sqlite3.Connection,
    order_id: int,
    customer_id: int | None,
    ship_country: str | None = None,
    ship_address: dict[str, str] | None = None,
) -> None:
    """Nach Bestellung: Adresse snapshot, Versandkosten, Zoll, Etikett."""
    snapshot_customer_address_on_order(conn, order_id, customer_id)
    if ship_address:
        apply_ship_address(
            conn,
            order_id,
            ship_address.get("name") or "",
            ship_address.get("street") or "",
            ship_address.get("city") or "",
            ship_address.get("country") or "",
        )
    else:
        apply_checkout_country(conn, order_id, ship_country)
    apply_shipping_cost(conn, order_id)
    create_customs_document(conn, order_id, replace=True)
    drucke_etikett(conn, order_id, reason="bestellung")
