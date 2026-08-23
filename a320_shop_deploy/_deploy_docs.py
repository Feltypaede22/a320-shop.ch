"""Deploy order docs + run Max Mustermann PDF test on VPS."""
from __future__ import annotations

import paramiko
from pathlib import Path

HOST = "217.160.54.240"
USER = "root"
PASSWORD = "0tVBsArHqgvvafn"
REMOTE = "/var/www/a320-pedestal-shop"
LOCAL = Path(r"C:\Users\skytycoon\Desktop\Test ordner\panel_shop")
FILES = [
    "order_docs.py",
    "invoice_pdf.py",
    "mailer.py",
    "app.py",
    "templates/admin_dokumente.html",
    "templates/admin_base.html",
]
TEST_PY = """
from order_docs import named_pdf_filename, save_order_documents, list_order_documents
order = {
    "id": 999999,
    "order_number": "A999999",
    "customer_id": 0,
    "ship_name": "Max Mustermann",
    "customer_name": "Max Mustermann",
    "status": "Bestätigt",
    "payment_status": "paid",
    "created_at": "2026-08-20",
    "product_name": "Test",
    "price_eur": 10,
    "shipping_chf": 5,
    "ship_street": "Test 1",
    "ship_city": "8000 Zuerich",
    "ship_country": "CH",
    "lines": [{"product_id": 1, "name": "Test Panel", "quantity": 1, "unit_price_chf": 10.0}],
}
seller = {"name": "SkyPanel", "street": "x", "city": "y", "country": "CH", "email": "info@a320-shop.ch"}
print("name_re", named_pdf_filename("Rechnung", order))
print("name_ls", named_pdf_filename("Lieferschein", order))
saved = save_order_documents(order, seller)
print("saved", {k: v.name for k, v in saved.items()})
print("files", [d["filename"] for d in list_order_documents()[:8]])
print("sizes", {k: v.stat().st_size for k, v in saved.items()})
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
        print("upload", rel)
        sftp.put(str(loc), rem)
        remotes.append(rem)
    with sftp.file(f"{REMOTE}/_test_order_docs.py", "w") as f:
        f.write(TEST_PY)
    sftp.close()
    cmd = (
        f"mkdir -p {REMOTE}/order_docs && "
        f"chown www-data:www-data {' '.join(remotes)} && "
        f"systemctl restart a320-pedestal-shop && sleep 2 && systemctl is-active a320-pedestal-shop && "
        f"cd {REMOTE} && .venv/bin/python _test_order_docs.py && "
        f"chown -R www-data:www-data {REMOTE}/order_docs && rm -f {REMOTE}/_test_order_docs.py && "
        f"ls -la {REMOTE}/order_docs"
    )
    _, stdout, stderr = client.exec_command(cmd, timeout=120)
    print(stdout.read().decode("utf-8", "replace"))
    err = stderr.read().decode("utf-8", "replace")
    if err.strip():
        print("ERR", err[:2500])
    client.close()


if __name__ == "__main__":
    main()
