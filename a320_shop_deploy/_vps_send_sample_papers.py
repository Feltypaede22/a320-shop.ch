"""Email sample Lieferschein + Rechnung PDFs to Patrick Gmail."""
from __future__ import annotations

import sys

import paramiko

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

REMOTE = r"""
cd /var/www/a320-pedestal-shop
.venv/bin/python - <<'PY'
from email.message import EmailMessage
from app import LEGAL, get_db, get_order, order_number
from delivery_note import build_delivery_note_pdf
from invoice_pdf import build_invoice_pdf, invoice_filename, invoice_kind
from mailer import _deliver_message, _env

TO = "schmid.patrick1993@gmail.com"

with get_db() as conn:
    row = conn.execute(
        "SELECT id FROM orders WHERE COALESCE(status,'') != 'Storniert' ORDER BY id DESC LIMIT 1"
    ).fetchone()
if row is None:
    print("no_order")
    raise SystemExit(1)

oid = int(row["id"])
order = get_order(oid)
anr = order.get("order_number") or order_number(oid)
ls = build_delivery_note_pdf(order, LEGAL)
kind = invoice_kind(order)
re = build_invoice_pdf(order, LEGAL, kind)
print("order", oid, anr, "status", order.get("status"), "ls", len(ls), "re", len(re))

msg = EmailMessage()
msg["From"] = _env("MAIL_FROM", "SkyPanel Shop <info@a320-shop.ch>")
msg["To"] = TO
msg["Subject"] = f"SkyPanel Muster — Lieferschein + Rechnung ({anr})"
msg["Reply-To"] = _env("MAIL_REPLY_TO", "info@a320-shop.ch")
msg.set_content(
    "Hallo Patrick,\n\n"
    "hier die Muster-PDFs mit dem neuen Logo (Variante 3):\n\n"
    f"Auftrag: {anr}\n"
    f"Status: {order.get('status')}\n\n"
    "Anhang 1: Lieferschein\n"
    f"Anhang 2: Rechnung ({kind})\n\n"
    "Gruss\nSkyPanel Shop\n"
)
msg.add_attachment(ls, maintype="application", subtype="pdf", filename=f"LS-{anr}.pdf")
msg.add_attachment(re, maintype="application", subtype="pdf", filename=invoice_filename(oid, kind))
how = _deliver_message(msg)
print("mail", how, "to", TO)
PY
"""


def main() -> int:
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(
        "217.160.54.240",
        22,
        "root",
        "0tVBsArHqgvvafn",
        timeout=40,
        allow_agent=False,
        look_for_keys=False,
    )
    _, stdout, stderr = client.exec_command(REMOTE, timeout=90)
    code = stdout.channel.recv_exit_status()
    print(stdout.read().decode("utf-8", "replace"))
    err = stderr.read().decode("utf-8", "replace")
    if err.strip():
        print("ERR", err[-2500:])
    client.close()
    return code


if __name__ == "__main__":
    raise SystemExit(main())
