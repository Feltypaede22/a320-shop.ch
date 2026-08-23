"""Deploy PDF/customer docs fixes and regenerate sample PDFs with LEGAL."""
from __future__ import annotations

import paramiko
from pathlib import Path

HOST = "217.160.54.240"
USER = "root"
PASSWORD = "0tVBsArHqgvvafn"
REMOTE = "/var/www/a320-pedestal-shop"
LOCAL = Path(r"C:\Users\skytycoon\Desktop\Test ordner\panel_shop")
FILES = [
    "delivery_note.py",
    "invoice_pdf.py",
    "order_docs.py",
    "app.py",
    "templates/admin_kunde.html",
    "templates/admin_kunden.html",
    "templates/admin_base.html",
    "static/skypanel-logo-print.png",
]
TEST_PY = r"""
from order_docs import named_pdf_filename, save_order_documents, docs_for_customer
from pathlib import Path

LEGAL = {
    "operator": "Patrick Schmid",
    "shop": "SkyPanel Store",
    "street": "Werkstrasse 12",
    "city": "8005 Zürich",
    "country": "Schweiz",
    "email": "info@a320-shop.ch",
    "url": "https://a320-shop.ch",
}
order = {
    "id": 42,
    "order_number": "A000042",
    "customer_id": 7,
    "ship_name": "Max Mustermann",
    "customer_name": "Max Mustermann",
    "guest_email": "max@example.com",
    "status": "Bestätigt",
    "payment_status": "paid",
    "created_at": "2026-08-20",
    "product_name": "Test",
    "price_eur": 10,
    "shipping_chf": 5,
    "ship_street": "Teststrasse 1",
    "ship_city": "8000 Zürich",
    "ship_country": "CH",
    "lines": [{"product_id": 1, "name": "Test Panel", "quantity": 1, "unit_price_chf": 10.0, "weight_kg": 0.9}],
}
# cleanup old bad test docs
for p in Path("order_docs").glob("*A999999.pdf"):
    p.unlink(missing_ok=True)
for p in Path("order_docs").glob("*K000000*"):
    p.unlink(missing_ok=True)
print("re", named_pdf_filename("Rechnung", order))
print("ls", named_pdf_filename("Lieferschein", order))
saved = save_order_documents(order, LEGAL)
print("saved", {k: v.name for k, v in saved.items()})
print("for_customer_7", [d["filename"] for d in docs_for_customer(7, LEGAL, None)])
print("for_customer_1", [d["filename"] for d in docs_for_customer(1, LEGAL, None)])
"""


def main() -> None:
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, 22, USER, PASSWORD, timeout=40, allow_agent=False, look_for_keys=False)
    sftp = client.open_sftp()
    remotes = []
    for rel in FILES:
        loc = LOCAL / rel.replace("/", "\\")
        rem = f"{REMOTE}/{rel}"
        print("upload", rel, loc.stat().st_size)
        sftp.put(str(loc), rem)
        remotes.append(rem)
    with sftp.file(f"{REMOTE}/_test_docs2.py", "w") as f:
        f.write(TEST_PY)
    sftp.close()
    cmd = (
        f"chown www-data:www-data {' '.join(remotes)} && "
        f"mkdir -p {REMOTE}/order_docs && "
        "systemctl restart a320-pedestal-shop && sleep 2 && systemctl is-active a320-pedestal-shop && "
        f"cd {REMOTE} && .venv/bin/python _test_docs2.py && "
        f"chown -R www-data:www-data {REMOTE}/order_docs && rm -f {REMOTE}/_test_docs2.py && "
        f"ls -la {REMOTE}/order_docs | head -20"
    )
    _, stdout, stderr = client.exec_command(cmd, timeout=120)
    print(stdout.read().decode("utf-8", "replace"))
    err = stderr.read().decode("utf-8", "replace")
    if err.strip():
        print("ERR", err[:2500])
    client.close()


if __name__ == "__main__":
    main()
