"""UPU CN 22 / CN 23 — Layout nach Weltpostverein / Schweizerischer Post."""
from __future__ import annotations

import json
from datetime import datetime, timezone

from fpdf import FPDF

from shipping import SENDER, format_chf

# Post.ch «leitpapiere Kleinwaren: CN 22 bis CHF 1000, darüber CN 23.
POST_CN22_LIMIT_CHF = 1000.0


def _txt(value) -> str:
    text = "" if value is None else str(value)
    return text.encode("latin-1", "replace").decode("latin-1")


def _get(obj, key, default=""):
    if obj is None:
        return default
    try:
        val = obj[key]
    except Exception:
        return default
    return default if val is None else val


def _contents_from_customs(customs) -> list[dict]:
    if customs is None:
        return []
    try:
        raw = _get(customs, "content_json", "") or "{}"
        data = json.loads(raw)
    except Exception:
        data = {}
    rows = list(data.get("contents") or [])
    if rows:
        return rows
    return [
        {
            "description": _get(customs, "item_description", ""),
            "quantity": 1,
            "hs_code": _get(customs, "hs_code", "9504.5000"),
            "origin_country": "CH",
            "weight_kg": float(_get(customs, "item_weight_kg", 0) or 0),
            "value_chf": float(_get(customs, "item_value_eur", 0) or 0),
        }
    ]


def _box(pdf: FPDF, x, y, w, h, fill=None) -> None:
    if fill:
        pdf.set_fill_color(*fill)
        pdf.rect(x, y, w, h, "DF")
    else:
        pdf.rect(x, y, w, h)


def _tick(pdf: FPDF, x, y, checked: bool, label: str) -> None:
    pdf.set_draw_color(0, 0, 0)
    pdf.set_fill_color(255, 255, 255)
    pdf.rect(x, y, 3.2, 3.2, "DF")
    if checked:
        pdf.set_font("Helvetica", "B", 7)
        pdf.set_xy(x - 0.2, y - 0.6)
        pdf.cell(3.6, 3.6, "X", align="C")
    pdf.set_font("Helvetica", "", 6)
    pdf.set_xy(x + 4.2, y - 0.4)
    pdf.cell(32, 3.6, _txt(label))


def _draw_cn22_sticker(pdf: FPDF, ox: float, oy: float, order: dict, customs, contents: list[dict]) -> None:
    """Official UPU size 74 x 105 mm, green paper."""
    w, h = 74.0, 105.0
    pdf.set_draw_color(20, 90, 40)
    pdf.set_fill_color(198, 216, 170)
    pdf.rect(ox, oy, w, h, "DF")
    pdf.set_draw_color(0, 0, 0)
    pdf.set_line_width(0.35)
    pdf.rect(ox + 1.2, oy + 1.2, w - 2.4, h - 2.4)

    # Header
    pdf.set_fill_color(27, 94, 48)
    pdf.rect(ox + 1.2, oy + 1.2, w - 2.4, 12.5, "F")
    pdf.set_text_color(255, 255, 255)
    pdf.set_font("Helvetica", "B", 8)
    pdf.set_xy(ox + 2.2, oy + 1.6)
    pdf.cell(48, 4, _txt("CUSTOMS DECLARATION"))
    pdf.set_font("Helvetica", "", 6)
    pdf.set_xy(ox + 2.2, oy + 5.4)
    pdf.cell(48, 3.5, _txt("DECLARATION EN DOUANE"))
    pdf.set_xy(ox + 2.2, oy + 8.6)
    pdf.cell(48, 3.5, _txt("ZOLLDEKLARATION"))
    pdf.set_fill_color(180, 30, 30)
    pdf.rect(ox + 52.5, oy + 2.4, 19, 9.5, "F")
    pdf.set_font("Helvetica", "B", 11)
    pdf.set_xy(ox + 52.5, oy + 3.8)
    pdf.cell(19, 7, "CN 22", align="C")

    pdf.set_text_color(0, 0, 0)
    pdf.set_font("Helvetica", "B", 5.5)
    pdf.set_xy(ox + 2.4, oy + 14.2)
    pdf.cell(69, 3.2, _txt("May be opened officially  /  Peut etre ouvert d'office"))
    pdf.set_font("Helvetica", "", 5)
    pdf.set_xy(ox + 2.4, oy + 17.2)
    pdf.cell(69, 3, _txt("Designated operator: Die Schweizerische Post"))

    # Category
    y = oy + 21.2
    _tick(pdf, ox + 3, y, False, "Gift / Cadeau / Geschenk")
    _tick(pdf, ox + 38, y, False, "Documents / Documents")
    _tick(pdf, ox + 3, y + 5, False, "Commercial sample / Echantillon")
    _tick(pdf, ox + 38, y + 5, False, "Returned goods / Retour")
    _tick(pdf, ox + 3, y + 10, True, "Sale of goods / Vente de marchandises")
    _tick(pdf, ox + 38, y + 10, False, "Other / Autre: __________")

    # Table header
    ty = oy + 38.5
    pdf.set_line_width(0.2)
    cols = [
        (ox + 2.2, 28.5, "Quantity and detailed\ndescription of contents (1)"),
        (ox + 30.7, 10.5, "Net\nweight\n(kg) (2)"),
        (ox + 41.2, 12.5, "Value\nand\ncurrency (3)"),
        (ox + 53.7, 9.3, "HS tariff\nnumber (4)"),
        (ox + 63.0, 8.8, "Country\nof origin\n(5)"),
    ]
    pdf.set_fill_color(232, 240, 220)
    pdf.set_font("Helvetica", "", 4.2)
    header_h = 9.2
    for x, cw, title in cols:
        pdf.rect(x, ty, cw, header_h, "DF")
        pdf.set_xy(x + 0.3, ty + 0.3)
        pdf.multi_cell(cw - 0.5, 2.8, _txt(title))

    row_h = 7.4
    body_y = ty + header_h
    pdf.set_font("Helvetica", "", 5)
    used = contents[:4] or [{}]
    while len(used) < 4:
        used.append({})
    total_w = 0.0
    total_v = 0.0
    for i, row in enumerate(used):
        ry = body_y + i * row_h
        for x, cw, _title in cols:
            pdf.set_fill_color(255, 255, 255)
            pdf.rect(x, ry, cw, row_h, "DF")
        desc = str(row.get("description") or "")
        qty = int(row.get("quantity") or 0) if row else 0
        wgt = float(row.get("weight_kg") or 0) if row else 0
        val = float(row.get("value_chf") or 0) if row else 0
        hs = str(row.get("hs_code") or "") if row else ""
        origin = str(row.get("origin_country") or "") if row else ""
        if row and (desc or qty):
            total_w += wgt
            total_v += val
            line = f"{qty} x {desc}" if qty else desc
            pdf.set_xy(ox + 2.4, ry + 0.4)
            pdf.multi_cell(28, 2.2, _txt(line[:90]))
            pdf.set_xy(ox + 30.8, ry + 2)
            pdf.cell(10, 3, f"{wgt:.2f}" if wgt else "", align="R")
            pdf.set_xy(ox + 41.3, ry + 2)
            pdf.cell(12, 3, _txt(f"{format_chf(val)} CHF") if val else "", align="R")
            pdf.set_xy(ox + 53.8, ry + 2)
            pdf.cell(9, 3, _txt((hs or "")[:10]), align="C")
            pdf.set_xy(ox + 63.1, ry + 2)
            pdf.cell(8.5, 3, _txt(origin or "CH"), align="C")

    tot_y = body_y + 4 * row_h
    pdf.set_fill_color(232, 240, 220)
    pdf.rect(ox + 2.2, tot_y, 28.5, 7, "DF")
    pdf.rect(ox + 30.7, tot_y, 10.5, 7, "DF")
    pdf.rect(ox + 41.2, tot_y, 12.5, 7, "DF")
    pdf.rect(ox + 53.7, tot_y, 18.1, 7, "DF")
    pdf.set_font("Helvetica", "B", 5)
    pdf.set_xy(ox + 2.4, tot_y + 0.6)
    pdf.cell(28, 2.6, _txt("Total weight (6)"))
    pdf.set_xy(ox + 2.4, tot_y + 3.2)
    pdf.cell(28, 2.8, _txt("Total value (7)"))
    pdf.set_font("Helvetica", "B", 6)
    pdf.set_xy(ox + 30.8, tot_y + 1.6)
    pdf.cell(10, 4, f"{total_w:.2f}", align="R")
    pdf.set_xy(ox + 41.3, tot_y + 1.6)
    pdf.cell(12, 4, _txt(f"{format_chf(total_v)} CHF"), align="R")
    pdf.set_font("Helvetica", "", 4.5)
    pdf.set_xy(ox + 54, tot_y + 0.8)
    pdf.multi_cell(17.5, 2.4, _txt("From CH / Origin CH"))

    cert_y = tot_y + 8
    pdf.set_font("Helvetica", "", 4.4)
    pdf.set_xy(ox + 2.4, cert_y)
    pdf.multi_cell(
        69,
        2.35,
        _txt(
            "I, the undersigned, whose name and address are given on the item, certify that the "
            "particulars given in this declaration are correct and that this item does not contain "
            "any dangerous article or articles prohibited by legislation or by postal or customs "
            "regulations.  /  Je certifie l'exactitude des mentions de la presente declaration."
        ),
    )
    pdf.set_font("Helvetica", "", 5)
    date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    sender = SENDER["name"]
    pdf.set_xy(ox + 2.4, oy + 97.5)
    pdf.cell(69, 2.6, _txt(f"Date and sender's signature (8)  {date}   {sender}"))
    pdf.set_draw_color(0, 0, 0)
    pdf.line(ox + 2.4, oy + 102.6, ox + 71.5, oy + 102.6)


def _draw_cn23(pdf: FPDF, order: dict, customs, contents: list[dict], seller: dict | None) -> None:
    pdf.set_auto_page_break(False)
    pdf.add_page()
    pdf.set_draw_color(0, 0, 0)
    pdf.set_line_width(0.4)
    pdf.rect(10, 10, 190, 277)

    pdf.set_fill_color(27, 94, 48)
    pdf.rect(10, 10, 190, 16, "F")
    pdf.set_text_color(255, 255, 255)
    pdf.set_font("Helvetica", "B", 14)
    pdf.set_xy(12, 12)
    pdf.cell(120, 7, _txt("CUSTOMS DECLARATION"))
    pdf.set_font("Helvetica", "", 9)
    pdf.set_xy(12, 19)
    pdf.cell(120, 5, _txt("DECLARATION EN DOUANE  /  ZOLLDEKLARATION"))
    pdf.set_fill_color(180, 30, 30)
    pdf.rect(160, 12, 36, 12, "F")
    pdf.set_font("Helvetica", "B", 16)
    pdf.set_xy(160, 13.5)
    pdf.cell(36, 9, "CN 23", align="C")

    pdf.set_text_color(0, 0, 0)
    pdf.set_font("Helvetica", "B", 8)
    pdf.set_xy(12, 28)
    pdf.cell(186, 5, _txt("May be opened officially  /  Peut etre ouvert d'office"))
    pdf.set_font("Helvetica", "", 8)
    pdf.set_xy(12, 33)
    pdf.cell(186, 5, _txt("Designated operator / Operateur designe: Die Schweizerische Post"))

    # From / To
    pdf.set_font("Helvetica", "B", 8)
    pdf.set_xy(12, 40)
    pdf.cell(90, 5, _txt("From / De / Absender"))
    pdf.set_xy(107, 40)
    pdf.cell(90, 5, _txt("To / A / Empfaenger"))
    pdf.set_draw_color(0, 0, 0)
    pdf.rect(12, 45, 92, 32)
    pdf.rect(106, 45, 90, 32)
    pdf.set_font("Helvetica", "", 9)
    seller = seller or {}
    left = [
        seller.get("operator") or SENDER["name"],
        seller.get("shop") or "SkyPanel Store",
        SENDER["street"],
        SENDER["city"],
        SENDER["country"],
        seller.get("email") or "info@a320-shop.ch",
    ]
    pdf.set_xy(14, 47)
    pdf.multi_cell(88, 4.5, _txt("\n".join(x for x in left if x)))
    right = [
        _get(customs, "recipient_name"),
        _get(customs, "recipient_street"),
        _get(customs, "recipient_city"),
        _get(customs, "recipient_country"),
    ]
    pdf.set_xy(108, 47)
    pdf.multi_cell(86, 4.5, _txt("\n".join(x for x in right if x)))

    pdf.set_font("Helvetica", "B", 8)
    pdf.set_xy(12, 79)
    pdf.cell(186, 5, _txt("Category of item / Categorie de l'envoi"))
    _tick(pdf, 14, 86, False, "Gift")
    _tick(pdf, 50, 86, False, "Documents")
    _tick(pdf, 90, 86, False, "Commercial sample")
    _tick(pdf, 140, 86, False, "Returned goods")
    _tick(pdf, 14, 92, True, "Sale of goods / Vente de marchandises")
    _tick(pdf, 90, 92, False, "Other")

    # Contents table
    headers = [
        (12, 78, "No. / Qty and detailed description of contents"),
        (90, 22, "HS tariff no."),
        (112, 18, "Country of origin"),
        (130, 22, "Net weight (kg)"),
        (152, 22, "Value"),
        (174, 22, "Currency"),
    ]
    hy = 100
    pdf.set_fill_color(232, 240, 220)
    pdf.set_font("Helvetica", "B", 7)
    for x, cw, title in headers:
        pdf.rect(x, hy, cw, 10, "DF")
        pdf.set_xy(x + 0.5, hy + 1)
        pdf.multi_cell(cw - 1, 3.2, _txt(title))
    pdf.set_font("Helvetica", "", 8)
    total_w = 0.0
    total_v = 0.0
    rows = (contents or [{}])[:8]
    while len(rows) < 6:
        rows.append({})
    for i, row in enumerate(rows):
        ry = hy + 10 + i * 10
        for x, cw, _t in headers:
            pdf.set_fill_color(255, 255, 255)
            pdf.rect(x, ry, cw, 10, "DF")
        if not row:
            continue
        qty = int(row.get("quantity") or 1)
        desc = str(row.get("description") or "")
        hs = str(row.get("hs_code") or "9504.5000")
        origin = str(row.get("origin_country") or "CH")
        wgt = float(row.get("weight_kg") or 0)
        val = float(row.get("value_chf") or 0)
        total_w += wgt
        total_v += val
        pdf.set_xy(13, ry + 1)
        pdf.multi_cell(76, 3.5, _txt(f"{qty} x {desc}")[:160])
        pdf.set_xy(91, ry + 3)
        pdf.cell(20, 4, _txt(hs), align="C")
        pdf.set_xy(113, ry + 3)
        pdf.cell(16, 4, _txt(origin), align="C")
        pdf.set_xy(131, ry + 3)
        pdf.cell(20, 4, f"{wgt:.2f}", align="R")
        pdf.set_xy(153, ry + 3)
        pdf.cell(20, 4, _txt(format_chf(val)), align="R")
        pdf.set_xy(175, ry + 3)
        pdf.cell(20, 4, "CHF", align="C")

    ty = hy + 10 + 6 * 10
    pdf.set_fill_color(232, 240, 220)
    pdf.rect(12, ty, 118, 10, "DF")
    pdf.rect(130, ty, 22, 10, "DF")
    pdf.rect(152, ty, 22, 10, "DF")
    pdf.rect(174, ty, 22, 10, "DF")
    pdf.set_font("Helvetica", "B", 8)
    pdf.set_xy(14, ty + 2.5)
    pdf.cell(110, 5, _txt("Total / Totalgewicht / Gesamtwert"))
    pdf.set_xy(131, ty + 2.5)
    pdf.cell(20, 5, f"{total_w:.2f}", align="R")
    pdf.set_xy(153, ty + 2.5)
    pdf.cell(20, 5, _txt(format_chf(total_v)), align="R")
    pdf.set_xy(175, ty + 2.5)
    pdf.cell(20, 5, "CHF", align="C")

    pdf.set_font("Helvetica", "B", 8)
    pdf.set_xy(12, ty + 14)
    pdf.cell(90, 5, _txt("Postal charges / Postage  CHF"))
    pdf.set_font("Helvetica", "", 8)
    ship = float(order.get("shipping_chf") or 0)
    pdf.set_xy(90, ty + 14)
    pdf.cell(30, 5, _txt(format_chf(ship)))

    pdf.set_font("Helvetica", "B", 8)
    pdf.set_xy(12, ty + 22)
    pdf.cell(186, 5, _txt("Comments / Observations (licence, certificate, invoice)"))
    pdf.rect(12, ty + 27, 186, 18)
    pdf.set_font("Helvetica", "", 8)
    pdf.set_xy(14, ty + 29)
    pdf.multi_cell(
        182,
        4,
        _txt(
            f"Invoice / Handelsrechnung: {order.get('order_number') or ''}  ·  "
            f"Customer / Kunde: {order.get('customer_number') or ''}  ·  "
            "Origin Switzerland. Flight-simulator hardware (not a toy). HS 9504.50."
        ),
    )

    pdf.set_font("Helvetica", "", 7.5)
    pdf.set_xy(12, ty + 48)
    pdf.multi_cell(
        186,
        3.6,
        _txt(
            "I, the undersigned, certify that the particulars given in this customs declaration "
            "are correct and that this item does not contain any dangerous article or articles "
            "prohibited by legislation or by postal or customs regulations.\n"
            "Je soussigne certifie l'exactitude des mentions de la presente declaration."
        ),
    )
    date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    pdf.set_font("Helvetica", "", 9)
    pdf.set_xy(12, 268)
    pdf.cell(90, 6, _txt(f"Date: {date}    Place: Zuerich"))
    pdf.set_xy(110, 268)
    pdf.cell(86, 6, _txt(f"Sender's signature: {SENDER['name']}"))
    pdf.line(110, 275, 196, 275)


def build_customs_pdf(order: dict, customs, seller: dict | None = None) -> bytes | None:
    if customs is None:
        return None
    form = (_get(customs, "form_type") or "CN22").upper()
    contents = _contents_from_customs(customs)
    if form == "CN23":
        pdf = FPDF(format="A4", unit="mm")
        _draw_cn23(pdf, order, customs, contents, seller)
        return bytes(pdf.output())

    pdf = FPDF(format="A4", unit="mm")
    pdf.set_auto_page_break(False)
    pdf.add_page()
    pdf.set_font("Helvetica", "", 8)
    pdf.set_text_color(80, 80, 80)
    pdf.set_xy(12, 8)
    pdf.cell(
        186,
        5,
        _txt("UPU CN 22  ·  74 x 105 mm  ·  ausschneiden und auf die Sendung kleben"),
    )
    _draw_cn22_sticker(pdf, 15, 16, order, customs, contents)
    _draw_cn22_sticker(pdf, 98, 16, order, customs, contents)
    pdf.set_draw_color(150, 150, 150)
    pdf.set_line_width(0.15)
    for ox in (15, 98):
        pdf.line(ox - 3, 16, ox - 1, 16)
        pdf.line(15 if ox == 15 else 98, 13, 15 if ox == 15 else 98, 15)
    pdf.set_text_color(60, 60, 60)
    pdf.set_font("Helvetica", "", 8)
    pdf.set_xy(15, 128)
    pdf.multi_cell(
        180,
        4.2,
        _txt(
            "Inhalt gemaess Bestellung, Kategorie Sale of goods, Ursprung CH. "
            "Die Schweizerische Post verlangt fuer Warensendungen die elektronische Zolldeklaration "
            "im Onlinedienst «Begleitpapiere Kleinwaren International» "
            "(post.ch). CN 22 bis CHF 1000, darueber CN 23. "
            "Gruene Papier-CN22 nur noch fuer reine Dokumente. "
            f"Auftrag {order.get('order_number') or ''}  ·  {order.get('customer_number') or ''}."
        ),
    )
    return bytes(pdf.output())
