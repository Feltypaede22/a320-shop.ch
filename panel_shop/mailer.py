"""Bestell-Mails: Deutsch + Englisch in einer Nachricht."""
from __future__ import annotations

import json
import os
import smtplib
import subprocess
from email.message import EmailMessage
from pathlib import Path

from invoice_pdf import build_invoice_pdf, invoice_filename, invoice_kind

APP_DIR = Path(__file__).resolve().parent
PRINT_DIR = APP_DIR / "print_output"
PUBLIC_URL = os.environ.get("SHOP_PUBLIC_URL", "https://a320-shop.ch").rstrip("/")
SMTP_FILE = Path("/etc/a320-pedestal-shop-smtp.json")


def _load_smtp_file() -> None:
    if not SMTP_FILE.exists():
        return
    try:
        data = json.loads(SMTP_FILE.read_text(encoding="utf-8"))
    except Exception:
        return
    if not isinstance(data, dict):
        return
    for key, value in data.items():
        if value is None:
            continue
        os.environ[str(key)] = str(value)


def _env(name: str, default: str = "") -> str:
    _load_smtp_file()
    return (os.environ.get(name) or default).strip()


def tracking_url(order_id: int) -> str:
    return f"{PUBLIC_URL}/bestellung/{order_id}"


def _save_copy(order_id: int, kind: str, to_addr: str, subject: str, body: str) -> Path:
    PRINT_DIR.mkdir(parents=True, exist_ok=True)
    path = PRINT_DIR / f"mail_{kind}_{order_id}.txt"
    path.write_text(f"An: {to_addr}\nBetreff: {subject}\n\n{body}\n", encoding="utf-8")
    return path


def _new_message(to_addr: str, subject: str) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = _env("MAIL_FROM", "SkyPanel Shop <info@a320-shop.ch>")
    msg["To"] = to_addr
    msg["Subject"] = subject
    reply = _env("MAIL_REPLY_TO", "info@a320-shop.ch")
    if reply:
        msg["Reply-To"] = reply
    return msg


def _deliver_message(msg: EmailMessage) -> str:
    host = _env("SMTP_HOST")
    port = int(_env("SMTP_PORT", "587") or "587")
    user = _env("SMTP_USER")
    password = _env("SMTP_PASSWORD")
    if host:
        with smtplib.SMTP(host, port, timeout=25) as smtp:
            smtp.starttls()
            if user:
                smtp.login(user, password)
            smtp.send_message(msg)
        return "smtp"
    sendmail = Path("/usr/sbin/sendmail")
    if sendmail.exists():
        subprocess.run(
            [str(sendmail), "-t", "-oi"],
            input=msg.as_bytes(),
            check=True,
            timeout=20,
        )
        return "sendmail"
    return "datei"


def _send_smtp(to_addr: str, subject: str, body: str) -> str | None:
    if not _env("SMTP_HOST") and not Path("/usr/sbin/sendmail").exists():
        return None
    msg = _new_message(to_addr, subject)
    msg.set_content(body)
    return _deliver_message(msg)


def send_html_mail(to_addr: str, subject: str, text: str, html: str) -> str:
    msg = _new_message(to_addr, subject)
    msg.set_content(text)
    msg.add_alternative(html, subtype="html")
    return _deliver_message(msg)


def send_customer_mail(order_id: int, to_addr: str, kind: str, **ctx) -> tuple[Path, str]:
    names = ctx.get("names") or "Panel"
    names_en = ctx.get("names_en") or names
    tracking = ctx.get("tracking") or "—"
    post_url = ctx.get("post_url") or tracking_url(order_id)
    link = tracking_url(order_id)
    abroad = bool(ctx.get("abroad"))
    country = ctx.get("country") or ""
    if kind == "confirm":
        subject = f"Bestellung / Order #{order_id} bestätigt — SkyPanel Shop"
        de = (
            f"Hallo,\n\n"
            f"vielen Dank für deine Bestellung #{order_id}.\n"
            f"Inhalt: {names}\n"
            f"Status: {link}\n"
            f"Im Anhang: Rechnung und Lieferschein (PDF, Deutsch + Englisch).\n"
            f"Rechnung online: {link}/rechnung.pdf\n\n"
            f"Du kannst die Bestellung stornieren, solange sie noch nicht verpackt ist.\n"
            f"Ein Konto ist nicht nötig — Gastbestellung ist voll gültig.\n"
        )
        en = (
            f"Hello,\n\n"
            f"thank you for your order #{order_id}.\n"
            f"Contents: {names_en}\n"
            f"Status: {link}\n"
            f"Attached: invoice and delivery note (PDF, DE+EN).\n"
            f"Invoice online: {link}/rechnung.pdf\n\n"
            f"You can cancel the order until it is packed.\n"
            f"No account needed — guest checkout is fully valid.\n"
        )
        if abroad:
            de += (
                f"\n--- Zoll / Ausland ({country}) ---\n"
                f"Die Sendung geht aus der Schweiz. CN22/CN23 wird von uns erstellt.\n"
                f"Einfuhr-MWST, Zölle und Formalitäten im Bestimmungsland trägst du.\n"
                f"Im Anhang zusätzlich: Proforma (für Zoll) und ggf. CN-Formular.\n"
            )
            en += (
                f"\n--- Customs / international ({country}) ---\n"
                f"Shipment from Switzerland. We prepare CN22/CN23.\n"
                f"Import VAT, duties and formalities in the destination country are yours.\n"
                f"Attached also: proforma (for customs) and CN form if available.\n"
            )
    elif kind == "progress":
        subject = f"Bestellung / Order #{order_id} in Bearbeitung / in progress — SkyPanel Shop"
        de = (
            f"Hallo,\n\n"
            f"deine Bestellung #{order_id} ist jetzt in Bearbeitung.\n"
            f"Inhalt: {names}\n"
            f"Status: {link}\n"
        )
        en = (
            f"Hello,\n\n"
            f"your order #{order_id} is now in progress.\n"
            f"Contents: {names_en}\n"
            f"Status: {link}\n"
        )
    elif kind == "shipped":
        subject = f"Bestellung / Order #{order_id} versendet / shipped — SkyPanel Shop"
        de = (
            f"Hallo,\n\n"
            f"deine Bestellung #{order_id} ist unterwegs.\n"
            f"Inhalt: {names}\n"
            f"Sendungsnummer: {tracking}\n"
            f"Post Track & Trace: {post_url}\n"
            f"Bestellstatus: {link}\n"
            f"Im Anhang: Rechnung (PDF, Deutsch + Englisch).\n"
        )
        en = (
            f"Hello,\n\n"
            f"your order #{order_id} is on the way.\n"
            f"Contents: {names_en}\n"
            f"Tracking number: {tracking}\n"
            f"Swiss Post Track & Trace: {post_url}\n"
            f"Order status: {link}\n"
            f"Attached: invoice (PDF, DE+EN).\n"
        )
        if abroad:
            de += (
                f"\nZollhinweis: Im Bestimmungsland können Einfuhrabgaben anfallen "
                f"(nicht in unserem Preis enthalten).\n"
            )
            en += (
                f"\nCustoms note: Import charges may apply in the destination country "
                f"(not included in our price).\n"
            )
    elif kind == "payment_reminder":
        subject = f"Erinnerung: Bestellung / Order #{order_id} noch offen — SkyPanel Shop"
        de = (
            f"Hallo,\n\n"
            f"deine Bestellung #{order_id} ({names}) ist noch nicht bezahlt.\n"
            f"Status und Zahlung: {link}\n"
            f"Falls du schon bezahlt hast, ignoriere diese Mail bitte.\n"
        )
        en = (
            f"Hello,\n\n"
            f"your order #{order_id} ({names_en}) is still unpaid.\n"
            f"Status & payment: {link}\n"
            f"If you already paid, please ignore this message.\n"
        )
    elif kind == "review":
        google_url = _env("REVIEW_GOOGLE_URL")
        trustpilot_url = _env("REVIEW_TRUSTPILOT_URL")
        extra_de = ""
        extra_en = ""
        if google_url:
            extra_de += f"\nGoogle-Bewertung (optional): {google_url}\n"
            extra_en += f"\nGoogle review (optional): {google_url}\n"
        if trustpilot_url:
            extra_de += f"Trustpilot (optional): {trustpilot_url}\n"
            extra_en += f"Trustpilot (optional): {trustpilot_url}\n"
        subject = f"Feedback zur Bestellung / Order #{order_id} — SkyPanel Shop"
        de = (
            f"Hallo,\n\n"
            f"wir hoffen, deine Bestellung #{order_id} ({names}) ist gut angekommen.\n"
            f"Kurzes Feedback an info@a320-shop.ch hilft uns sehr — danke!\n"
            f"{extra_de}"
            f"Bestellung: {link}\n"
        )
        en = (
            f"Hello,\n\n"
            f"we hope your order #{order_id} ({names_en}) arrived safely.\n"
            f"A short note to info@a320-shop.ch helps a lot — thank you!\n"
            f"{extra_en}"
            f"Order: {link}\n"
        )
    elif kind == "return":
        detail = (ctx.get("return_detail") or "").strip()
        subject = f"Retoure / Return #{order_id} — SkyPanel Shop"
        de = (
            f"Hallo,\n\n"
            f"zu deiner Bestellung #{order_id} ({names}) haben wir eine Retoure bearbeitet.\n"
            f"{detail}\n\n"
            f"Fragen: info@a320-shop.ch · Bestellung: {link}\n"
        )
        en = (
            f"Hello,\n\n"
            f"we processed a return for order #{order_id} ({names_en}).\n"
            f"{detail}\n\n"
            f"Questions: info@a320-shop.ch · Order: {link}\n"
        )
    else:
        subject = f"Bestellung / Order #{order_id} storniert / cancelled — SkyPanel Shop"
        de = (
            f"Hallo,\n\n"
            f"deine Bestellung #{order_id} ({names}) wurde storniert. "
            f"Der Lagerbestand ist wieder verfügbar.\n"
            f"Stornorechnung / Credit note: PDF im Anhang (DE+EN)\n"
        )
        en = (
            f"Hello,\n\n"
            f"your order #{order_id} ({names_en}) has been cancelled. "
            f"Stock has been restored.\n"
            f"Credit note: PDF attached (DE+EN)\n"
        )
    body = de + "\n---\n\n" + en + "\nSkyPanel Shop — https://a320-shop.ch\n"
    copy = _save_copy(order_id, kind, to_addr, subject, body)
    how = "datei"
    try:
        msg = _new_message(to_addr, subject)
        msg.set_content(body)
        order = ctx.get("order")
        seller = ctx.get("seller")
        attach_kinds = {"confirm", "shipped", "cancelled"}
        if order and seller and kind in attach_kinds:
            from order_docs import named_pdf_filename, save_order_documents
            from delivery_note import build_delivery_note_pdf

            saved = save_order_documents(order, seller)
            inv_kind = invoice_kind(order)
            # Ausland: zusätzlich Proforma für Zoll ablegen/anhängen
            if abroad and kind == "confirm" and inv_kind == "invoice":
                proforma_bytes = build_invoice_pdf(order, seller, "proforma")
                msg.add_attachment(
                    proforma_bytes,
                    maintype="application",
                    subtype="pdf",
                    filename=invoice_filename(int(order.get("id") or order_id), "proforma", order),
                )
            inv_path = saved.get("rechnung")
            inv_bytes = inv_path.read_bytes() if inv_path and inv_path.is_file() else build_invoice_pdf(
                order, seller, inv_kind
            )
            msg.add_attachment(
                inv_bytes,
                maintype="application",
                subtype="pdf",
                filename=invoice_filename(int(order.get("id") or order_id), inv_kind, order),
            )
            if kind == "confirm":
                ls_path = saved.get("lieferschein")
                ls_bytes = (
                    ls_path.read_bytes()
                    if ls_path and ls_path.is_file()
                    else build_delivery_note_pdf(order, seller)
                )
                msg.add_attachment(
                    ls_bytes,
                    maintype="application",
                    subtype="pdf",
                    filename=named_pdf_filename("Lieferschein", order),
                )
                if abroad and ctx.get("customs_pdf"):
                    msg.add_attachment(
                        ctx["customs_pdf"],
                        maintype="application",
                        subtype="pdf",
                        filename=f"CN-{order.get('order_number') or order_id}.pdf",
                    )
        how = _deliver_message(msg)
    except Exception as exc:  # noqa: BLE001
        how = f"fehler: {exc}"
    return copy, how


def send_invoice_mail(to_addr: str, order: dict, seller: dict) -> str:
    oid = int(order.get("id") or 0)
    kind = invoice_kind(order)
    titles = {
        "invoice": "Rechnung / Invoice",
        "proforma": "Proforma-Rechnung / Proforma invoice",
        "credit": "Stornorechnung / Credit note",
    }
    title = titles[kind]
    from order_docs import save_order_documents

    saved = save_order_documents(order, seller)
    pdf_path = saved.get("rechnung")
    pdf = pdf_path.read_bytes() if pdf_path and pdf_path.is_file() else build_invoice_pdf(order, seller, kind)
    subject = f"{title} — SkyPanel Shop"
    body = (
        f"Hallo,\n\nim Anhang die {title} als PDF (Deutsch und Englisch).\n\n"
        f"Hello,\n\nplease find attached {title} as PDF (German and English).\n\n"
        f"SkyPanel Shop — https://a320-shop.ch\n"
    )
    msg = _new_message(to_addr, subject)
    msg.set_content(body)
    msg.add_attachment(
        pdf,
        maintype="application",
        subtype="pdf",
        filename=invoice_filename(oid, kind, order),
    )
    return _deliver_message(msg)


def send_shop_delivery_note(
    to_addr: str, order: dict, pdf: bytes, customs_pdf: bytes | None = None
) -> str:
    oid = int(order.get("id") or 0)
    knr = order.get("customer_number") or ""
    anr = order.get("order_number") or f"A{oid:06d}"
    code = order.get("job_barcode") or ""
    name = order.get("ship_name") or order.get("customer_name") or "Kunde"
    subject = f"Neuer Auftrag {anr} · {knr} · {name}"
    zoll_note = ""
    if customs_pdf:
        zoll_note = " CN22/CN23 (Zoll) liegt ebenfalls bei — mit ausdrucken bei Ausland."
    body = (
        f"Neuer bezahlter Auftrag — im Buchungssystem (Auftragseingang).\n\n"
        f"Kundennummer: {knr}\n"
        f"Auftragsnummer: {anr}\n"
        f"Barcode: {code}\n"
        f"Kunde: {name}\n"
        f"Inhalt: {order.get('product_name') or ''}\n\n"
        f"Lieferschein im Anhang.{zoll_note}\n"
        f"Ohne Handscanner: Admin → Auftragseingang → «Fertigung starten».\n"
        f"Mit Scanner: Modus Fertigung, Lieferschein scannen → Kunde sieht In Bearbeitung.\n"
    )
    msg = _new_message(to_addr, subject)
    msg.set_content(body)
    PRINT_DIR.mkdir(parents=True, exist_ok=True)
    from order_docs import DOCS_DIR, ensure_docs_dir, named_pdf_filename

    ensure_docs_dir()
    ls_name = named_pdf_filename("Lieferschein", order)
    (DOCS_DIR / ls_name).write_bytes(pdf)
    (PRINT_DIR / f"LS-{anr}.pdf").write_bytes(pdf)
    msg.add_attachment(
        pdf,
        maintype="application",
        subtype="pdf",
        filename=ls_name,
    )
    if customs_pdf:
        (PRINT_DIR / f"CN-{anr}.pdf").write_bytes(customs_pdf)
        msg.add_attachment(
            customs_pdf,
            maintype="application",
            subtype="pdf",
            filename=f"CN-{anr}.pdf",
        )
    return _deliver_message(msg)
