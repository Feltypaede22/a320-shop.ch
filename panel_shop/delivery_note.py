"""Lieferschein / Delivery note — bilingual DE/EN with centered job barcode."""
from __future__ import annotations

from pathlib import Path

from fpdf import FPDF

from i18n import product_en
from shipping import format_chf
from warehouse import code128_bits

LOGO_PATH = Path(__file__).resolve().parent / "static" / "skypanel-logo-print.png"


def customer_number(customer_id) -> str:
    try:
        cid = int(customer_id or 0)
    except (TypeError, ValueError):
        cid = 0
    return f"K{cid:06d}"


def order_number(order_id: int) -> str:
    return f"A{int(order_id):06d}"


def job_barcode(customer_id, order_id: int) -> str:
    return f"{customer_number(customer_id)}{order_number(order_id)}"


def _txt(value) -> str:
    text = "" if value is None else str(value)
    return text.encode("latin-1", "replace").decode("latin-1")


def _row(item, key, default=""):
    try:
        val = item[key]
    except (KeyError, IndexError, TypeError):
        return default
    return default if val is None else val


def _seller_lines(seller: dict) -> list[str]:
    """Nur echte Absenderzeilen — keine Platzhalter wie x/y."""
    lines = []
    for key in ("shop", "operator", "street", "city", "country", "email", "url"):
        val = (seller.get(key) or "").strip()
        if not val:
            continue
        if len(val) <= 2 and val.lower() in {"x", "y", "-", "—", "?"}:
            continue
        lines.append(val)
    return lines


def _draw_barcode(pdf: FPDF, data: str, x: float, y: float, height: float = 22.0, module: float = 0.32) -> float:
    bits = code128_bits(data)
    pdf.set_fill_color(17, 17, 17)
    for i, bit in enumerate(bits):
        if bit == "1":
            pdf.rect(x + i * module, y, module, height, style="F")
    return len(bits) * module


class DeliveryNotePDF(FPDF):
    def footer(self) -> None:
        self.set_y(-12)
        self.set_font("Helvetica", "", 8)
        self.set_text_color(90, 90, 90)
        self.cell(
            0,
            6,
            _txt("SkyPanel Shop  ·  a320-shop.ch  ·  Lieferschein / Delivery note  ·  DE / EN"),
            align="C",
        )


def build_delivery_note_pdf(order: dict, seller: dict) -> bytes:
    oid = int(order.get("id") or 0)
    cid = order.get("customer_id")
    knr = customer_number(cid)
    anr = order_number(oid)
    code = job_barcode(cid, oid)

    pdf = DeliveryNotePDF(format="A4", unit="mm")
    pdf.set_auto_page_break(auto=True, margin=18)
    pdf.add_page()
    pdf.set_text_color(17, 17, 17)

    title = "Lieferschein / Delivery note"
    if LOGO_PATH.is_file():
        pdf.image(str(LOGO_PATH), x=10, y=10, w=42)
        pdf.set_xy(58, 12)
        pdf.set_font("Helvetica", "B", 15)
        pdf.cell(0, 8, _txt(title), ln=1)
        pdf.set_x(58)
        pdf.set_font("Helvetica", "", 9)
        pdf.set_text_color(80, 80, 80)
        pdf.cell(
            0,
            5,
            _txt(f"{seller.get('shop') or 'SkyPanel Shop'}  ·  {order.get('created_at') or ''}"),
            ln=1,
        )
        pdf.set_y(max(pdf.get_y(), 34))
    else:
        pdf.set_font("Helvetica", "B", 16)
        pdf.cell(0, 8, _txt(title), ln=1)

    pdf.ln(2)
    pdf.set_text_color(17, 17, 17)

    # 1) Kunde zuerst
    pdf.set_font("Helvetica", "B", 11)
    pdf.cell(0, 7, _txt("Kunde / Customer"), ln=1)
    pdf.set_font("Helvetica", "", 11)
    for line in (
        order.get("ship_name") or order.get("customer_name") or "—",
        order.get("guest_email") or order.get("customer_email") or "",
        order.get("ship_street") or "",
        order.get("ship_city") or "",
        order.get("ship_country") or "",
    ):
        if line:
            pdf.cell(0, 5.5, _txt(line), ln=1)

    pdf.ln(2)
    pdf.set_font("Helvetica", "", 9)
    pdf.set_text_color(60, 60, 60)
    pdf.cell(0, 5, _txt(f"Auftragsnummer / Order no.  {anr}"), ln=1)
    pdf.cell(0, 5, _txt(f"Kundennummer / Customer no.  {knr}"), ln=1)
    pdf.set_text_color(17, 17, 17)

    pdf.ln(3)
    pdf.set_font("Helvetica", "", 8)
    pdf.set_text_color(80, 80, 80)
    pdf.multi_cell(
        0,
        4,
        _txt(
            "Solange dieser Barcode nicht gescannt ist: noch nicht in Bearbeitung. / "
            "Until this barcode is scanned: not yet in progress."
        ),
    )
    pdf.ln(2)

    # Barcode mittig
    y_bar = pdf.get_y()
    box_h = 38
    pdf.set_draw_color(200, 200, 200)
    pdf.rect(10, y_bar, 190, box_h)
    module = 0.33
    bits = code128_bits(code)
    bar_w = len(bits) * module
    bar_x = 10 + (190 - bar_w) / 2
    _draw_barcode(pdf, code, bar_x, y_bar + 5, height=22, module=module)
    pdf.set_xy(10, y_bar + 28)
    pdf.set_font("Courier", "B", 12)
    pdf.set_text_color(17, 17, 17)
    pdf.cell(190, 7, _txt(code), align="C", ln=1)
    pdf.set_y(y_bar + box_h + 6)

    pdf.set_font("Helvetica", "B", 10)
    pdf.cell(0, 6, _txt("Bestellte Positionen / Ordered items"), ln=1)
    widths = (100, 22, 28, 40)
    headers = ("Artikel / Item", "Menge / Qty", "kg", "CHF")
    pdf.set_font("Helvetica", "B", 8)
    pdf.set_fill_color(240, 240, 240)
    for w, h in zip(widths, headers):
        pdf.cell(w, 7, _txt(h), fill=True)
    pdf.ln(7)
    pdf.set_font("Helvetica", "", 9)
    goods = float(order.get("price_eur") or 0)
    for item in order.get("lines") or []:
        try:
            pid = int(item["product_id"])
        except (KeyError, TypeError, ValueError):
            pid = 0
        name_de = str(_row(item, "name") or "Panel")
        extra = product_en(pid) if pid else {}
        name_en = extra.get("name") or name_de
        label = name_de if name_de == name_en else f"{name_de} / {name_en}"
        try:
            qty = int(_row(item, "quantity") or 1)
        except (TypeError, ValueError):
            qty = 1
        try:
            weight = float(_row(item, "weight_kg") or 0)
        except (TypeError, ValueError):
            weight = 0.0
        try:
            unit = float(_row(item, "unit_price_chf") or 0)
        except (TypeError, ValueError):
            unit = 0.0
        y = pdf.get_y()
        pdf.multi_cell(widths[0], 5, _txt(label)[:90], border=0)
        y2 = pdf.get_y()
        pdf.set_xy(10 + widths[0], y)
        pdf.cell(widths[1], 5, str(qty), align="R")
        pdf.cell(widths[2], 5, f"{weight:.2f}", align="R")
        pdf.cell(widths[3], 5, _txt(format_chf(unit * qty)), align="R")
        pdf.set_y(max(y2, y + 5) + 1)

    ship = float(order.get("shipping_chf") or 0)
    pdf.ln(2)
    pdf.set_font("Helvetica", "", 10)
    pdf.cell(
        0,
        6,
        _txt(
            f"Waren / Goods {format_chf(goods)} CHF  ·  "
            f"Versand / Shipping {format_chf(ship)} CHF  ·  "
            f"Total {format_chf(goods + ship)} CHF"
        ),
        ln=1,
    )

    pdf.ln(5)
    pdf.set_font("Helvetica", "B", 11)
    pdf.set_text_color(17, 17, 17)
    pdf.cell(0, 7, _txt("Vielen Dank für deinen Einkauf!"), ln=1, align="C")
    pdf.set_font("Helvetica", "", 9)
    pdf.set_text_color(80, 80, 80)
    pdf.cell(0, 5, _txt("Thank you for your purchase!"), ln=1, align="C")

    pdf.ln(4)
    pdf.set_font("Helvetica", "B", 9)
    pdf.set_text_color(17, 17, 17)
    pdf.cell(0, 5, _txt("Absender / From"), ln=1)
    pdf.set_font("Helvetica", "", 9)
    pdf.set_text_color(60, 60, 60)
    for line in _seller_lines(seller):
        pdf.cell(0, 4.5, _txt(line), ln=1)

    notes = (order.get("notes") or "").strip()
    if notes:
        pdf.ln(2)
        pdf.set_font("Helvetica", "B", 10)
        pdf.set_text_color(17, 17, 17)
        pdf.cell(0, 6, _txt("Notiz / Notes"), ln=1)
        pdf.set_font("Helvetica", "", 10)
        pdf.multi_cell(0, 5, _txt(notes))

    pdf.ln(5)
    pdf.set_font("Helvetica", "", 8)
    pdf.set_text_color(80, 80, 80)
    pdf.multi_cell(
        0,
        4,
        _txt(
            "Scan 1 (Fertigung / Production): Status -> In Bearbeitung / In progress.\n"
            "Scan 2 (Paket-Versand / Parcel): first this code, then the Post tracking barcode on the parcel."
        ),
    )
    return bytes(pdf.output())
