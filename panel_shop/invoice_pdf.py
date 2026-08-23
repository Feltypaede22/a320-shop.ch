"""Bilingual DE/EN invoice PDF (fpdf2)."""
from __future__ import annotations

from pathlib import Path

from fpdf import FPDF

from i18n import STATUS_I18N, product_en
from shipping import format_chf

LOGO_PATH = Path(__file__).resolve().parent / "static" / "skypanel-logo-print.png"

KIND_TITLE = {
    "invoice": "Rechnung / Invoice",
    "proforma": "Proforma-Rechnung / Proforma invoice",
    "credit": "Stornorechnung / Credit note",
}


def invoice_kind(order: dict) -> str:
    if order.get("status") == "Storniert":
        return "credit"
    if order.get("status") == "Zahlung ausstehend" or (order.get("payment_status") or "") == "pending":
        return "proforma"
    return "invoice"


def invoice_filename(order_id: int, kind: str | None = None, order: dict | None = None) -> str:
    if order:
        try:
            from order_docs import invoice_doc_label, named_pdf_filename

            return named_pdf_filename(invoice_doc_label(kind or invoice_kind(order)), order)
        except Exception:
            pass
    prefix = {"credit": "GS", "proforma": "PR"}.get(kind or "invoice", "RE")
    return f"{prefix}-{order_id}.pdf"


def _txt(value) -> str:
    text = "" if value is None else str(value)
    return text.encode("latin-1", "replace").decode("latin-1")


def _money(value) -> str:
    return _txt(f"{format_chf(value)} CHF")


def _status_bi(status: str) -> str:
    row = STATUS_I18N.get(status) or {}
    de = row.get("de") or status or "—"
    en = row.get("en") or status or "—"
    if de == en:
        return _txt(de)
    return _txt(f"{de} / {en}")


def _seller_lines(seller: dict) -> list[str]:
    lines = []
    for key in ("shop", "operator", "street", "city", "country", "email", "url"):
        val = (seller.get(key) or "").strip()
        if not val:
            continue
        if len(val) <= 2 and val.lower() in {"x", "y", "-", "—", "?"}:
            continue
        lines.append(val)
    return lines


def _row(item, key, default=""):
    try:
        val = item[key]
    except (KeyError, IndexError, TypeError):
        return default
    return default if val is None else val


class InvoicePDF(FPDF):
    def header(self) -> None:
        pass

    def footer(self) -> None:
        self.set_y(-12)
        self.set_font("Helvetica", "", 8)
        self.set_text_color(90, 90, 90)
        self.cell(0, 6, _txt("SkyPanel Shop  ·  a320-shop.ch  ·  DE / EN"), align="C")


def build_invoice_pdf(order: dict, seller: dict, kind: str | None = None) -> bytes:
    kind = kind or invoice_kind(order)
    pdf = InvoicePDF(format="A4", unit="mm")
    pdf.set_auto_page_break(auto=True, margin=16)
    pdf.add_page()
    pdf.set_text_color(17, 17, 17)

    oid = int(order.get("id") or 0)
    created = order.get("created_at") or ""
    knr = ""
    try:
        from delivery_note import customer_number

        knr = customer_number(order.get("customer_id"))
    except Exception:
        knr = ""

    if LOGO_PATH.is_file():
        pdf.image(str(LOGO_PATH), x=10, y=10, w=42)
        pdf.set_xy(58, 12)
        pdf.set_font("Helvetica", "B", 15)
        pdf.cell(0, 8, _txt(KIND_TITLE[kind]), ln=1)
        pdf.set_x(58)
        pdf.set_font("Helvetica", "", 9)
        pdf.set_text_color(80, 80, 80)
        pdf.cell(
            0,
            5,
            _txt(f"RE-{oid}  ·  Bestellung / Order #{oid}  ·  {created}"),
            ln=1,
        )
        pdf.set_y(max(pdf.get_y(), 34))
        pdf.ln(3)
    else:
        pdf.set_font("Helvetica", "B", 16)
        pdf.cell(0, 8, _txt(KIND_TITLE[kind]), ln=1)
        pdf.set_font("Helvetica", "", 10)
        pdf.set_text_color(80, 80, 80)
        pdf.cell(
            0,
            6,
            _txt(f"RE-{oid}  ·  Bestellung / Order #{oid}  ·  {created}"),
            ln=1,
        )
        pdf.ln(3)
    pdf.set_text_color(17, 17, 17)

    # Kunde zuerst
    pdf.set_font("Helvetica", "B", 11)
    pdf.cell(0, 7, _txt("Rechnungsempfänger / Bill to"), ln=1)
    pdf.set_font("Helvetica", "", 11)
    to_lines = [
        order.get("ship_name") or order.get("customer_name") or "—",
        order.get("guest_email") or order.get("customer_email") or "",
        order.get("ship_street") or "",
        order.get("ship_city") or "",
        order.get("ship_country") or "",
    ]
    for line in to_lines:
        if line:
            pdf.cell(0, 5.5, _txt(line), ln=1)
    if knr:
        pdf.set_font("Helvetica", "", 9)
        pdf.set_text_color(60, 60, 60)
        pdf.cell(0, 5, _txt(f"Kundennummer / Customer no.  {knr}"), ln=1)
        pdf.set_text_color(17, 17, 17)

    pdf.ln(3)
    pdf.set_font("Helvetica", "B", 9)
    pdf.cell(0, 5, _txt("Absender / From"), ln=1)
    pdf.set_font("Helvetica", "", 9)
    pdf.set_text_color(60, 60, 60)
    for line in _seller_lines(seller):
        pdf.cell(0, 4.5, _txt(line), ln=1)
    pdf.set_text_color(17, 17, 17)

    status = _status_bi(order.get("status") or "")
    extra = " · ".join(
        x for x in (order.get("payment_method"), order.get("payment_status")) if x
    )
    pdf.ln(3)
    pdf.set_font("Helvetica", "", 9)
    pdf.set_text_color(80, 80, 80)
    pdf.cell(0, 5, _txt(f"Status: {status}" + (f"  ·  {extra}" if extra else "")), ln=1)
    pdf.ln(3)
    pdf.set_text_color(17, 17, 17)

    widths = (88, 22, 40, 40)
    headers = (
        "Produkt / Product",
        "Menge / Qty",
        "Einzelpreis / Unit",
        "Betrag / Amount",
    )
    pdf.set_font("Helvetica", "B", 8)
    pdf.set_fill_color(240, 240, 240)
    for w, h in zip(widths, headers):
        pdf.cell(w, 7, _txt(h), border=0, fill=True)
    pdf.ln(7)
    pdf.set_font("Helvetica", "", 9)

    goods = float(order.get("price_eur") or 0)
    for item in order.get("lines") or []:
        try:
            pid = int(item["product_id"])
        except (KeyError, TypeError, ValueError):
            pid = 0
        name_de = _row(item, "name") or "Panel"
        extra = product_en(pid) if pid else {}
        name_en = extra.get("name") or name_de
        qty = int(_row(item, "quantity") or 1)
        unit = float(_row(item, "unit_price_chf") or 0)
        line = unit * qty
        label = name_de if name_de == name_en else f"{name_de} / {name_en}"
        y = pdf.get_y()
        pdf.multi_cell(widths[0], 5, _txt(label), border=0)
        y2 = pdf.get_y()
        pdf.set_xy(10 + widths[0], y)
        pdf.cell(widths[1], 5, str(qty), align="R")
        pdf.cell(widths[2], 5, _money(unit), align="R")
        pdf.cell(widths[3], 5, _money(line), align="R")
        pdf.set_y(max(y2, y + 5) + 1)

    ship = float(order.get("shipping_chf") or 0)
    total = goods + ship
    pdf.ln(2)
    pdf.set_font("Helvetica", "", 10)
    pdf.cell(0, 6, _txt(f"Waren / Goods: {_money(goods)}"), ln=1)
    pdf.cell(0, 6, _txt(f"Versand / Shipping: {_money(ship)}"), ln=1)
    pdf.set_font("Helvetica", "B", 12)
    pdf.cell(0, 8, _txt(f"Total CHF: {format_chf(total)}"), ln=1)

    tracking = order.get("tracking_number")
    if tracking:
        pdf.set_font("Helvetica", "", 9)
        pdf.set_text_color(80, 80, 80)
        pdf.cell(0, 6, _txt(f"Sendungsnummer / Tracking: {tracking}"), ln=1)

    pdf.ln(5)
    pdf.set_font("Helvetica", "B", 11)
    pdf.set_text_color(17, 17, 17)
    pdf.cell(0, 7, _txt("Vielen Dank für deinen Einkauf!"), ln=1, align="C")
    pdf.set_font("Helvetica", "", 9)
    pdf.set_text_color(80, 80, 80)
    pdf.cell(0, 5, _txt("Thank you for your purchase!"), ln=1, align="C")

    pdf.ln(3)
    pdf.set_font("Helvetica", "", 9)
    pdf.set_text_color(80, 80, 80)
    pdf.multi_cell(
        0,
        5,
        _txt(
            "Zahlbar in CHF. Keine MwSt-Nr. ausgewiesen (Schweiz).\n"
            "Payable in CHF. No VAT number shown (Switzerland)."
        ),
    )

    return bytes(pdf.output())
