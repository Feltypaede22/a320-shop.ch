"""Versandetikett — Absender oben links, Empfaenger + Barcode rechts."""
from __future__ import annotations

from fpdf import FPDF

from shipping import SENDER
from warehouse import code128_bits

PAGE_W = 210.0
PAGE_H = 297.0
MARGIN = 14.0
LABEL_TOP = 148.0


def _txt(value) -> str:
    text = "" if value is None else str(value)
    return text.encode("latin-1", "replace").decode("latin-1")


def _draw_barcode(
    pdf: FPDF, data: str, x: float, y: float, height: float = 15.0, module: float = 0.30
) -> float:
    bits = code128_bits(data)
    pdf.set_fill_color(0, 0, 0)
    for i, bit in enumerate(bits):
        if bit == "1":
            pdf.rect(x + i * module, y, module, height, style="F")
    return len(bits) * module


def _country_line(country: str) -> str:
    c = (country or "").strip()
    if not c:
        return ""
    low = c.lower()
    if low in {"schweiz", "switzerland", "ch", "suisse", "svizzera"}:
        return "SCHWEIZ"
    return c.upper()


def build_shipping_label_pdf(
    tracking: str,
    recipient: dict[str, str],
    sender: dict[str, str] | None = None,
) -> bytes:
    snd = sender or SENDER
    track = (tracking or "").strip()
    name = (recipient.get("name") or "").strip() or "Empfaenger"
    street = (recipient.get("street") or "").strip() or "-"
    city = (recipient.get("city") or "").strip() or "-"
    country = _country_line(recipient.get("country") or "") or "SCHWEIZ"

    pdf = FPDF(format="A4", unit="mm")
    pdf.set_margins(0, 0, 0)
    pdf.set_auto_page_break(auto=False)
    pdf.add_page()
    pdf.set_text_color(0, 0, 0)

    # --- Absender oben links ---
    pdf.set_font("Helvetica", "B", 12)
    pdf.set_xy(MARGIN, LABEL_TOP + 8)
    pdf.cell(80, 6, _txt("Absender"), ln=1)
    pdf.set_font("Helvetica", "", 13)
    for line in (
        (snd.get("name") or "").strip(),
        (snd.get("street") or "").strip(),
        f"{(snd.get('city') or '').strip()}, {(snd.get('country') or '').strip()}".strip(", "),
    ):
        if not line:
            continue
        pdf.set_x(MARGIN)
        pdf.cell(90, 6.5, _txt(line), ln=1)

    # --- Empfaenger-Block rechts (unten) ---
    rx = 108.0
    addr_lines = [name, street, city, country]
    line_h = 7.5
    ry = PAGE_H - MARGIN - line_h * len(addr_lines)

    # Barcode + Sendungsnr. rechts oberhalb Empfaenger
    if track:
        bar_y = ry - 28
        bar_w = _draw_barcode(pdf, track, rx, bar_y, height=15.0, module=0.30)
        pdf.set_font("Helvetica", "", 11)
        pdf.set_xy(rx, bar_y - 7)
        pdf.cell(max(bar_w, 72), 5, _txt(track), ln=1)

    pdf.set_font("Helvetica", "B", 12)
    pdf.set_xy(rx, ry - 8)
    pdf.cell(PAGE_W - rx - MARGIN, 5, _txt("Empfaenger"), ln=1)
    pdf.set_font("Helvetica", "B", 14)
    pdf.set_xy(rx, ry)
    pdf.cell(PAGE_W - rx - MARGIN, line_h, _txt(name), ln=1)
    pdf.set_font("Helvetica", "", 14)
    for line in (street, city, country):
        pdf.set_x(rx)
        pdf.cell(PAGE_W - rx - MARGIN, line_h, _txt(line), ln=1)

    return bytes(pdf.output())
