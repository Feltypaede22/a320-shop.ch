import paramiko
from pathlib import Path
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HOST = "217.160.54.240"
USER = "root"
PASSWORD = "0tVBsArHqgvvafn"
REMOTE = "/var/www/a320-pedestal-shop"
LOCAL = Path(r"C:\Users\skytycoon\Desktop\Test ordner\panel_shop")
FILES = [
    "app.py",
    "i18n.py",
    "warehouse.py",
    "templates/produkt.html",
    "templates/index.html",
]

NAME = "Airbus Wetterradar-Knopf"
DESC = (
    "3D-gedruckter Knopf für das Airbus Wetterradar (Weather Radar). "
    "Verkauf einzeln — Preis pro Stück, Menge frei wählbar. "
    "Zum Aufstecken, ohne Elektronik."
)

client = paramiko.SSHClient()
client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
client.connect(HOST, 22, USER, PASSWORD, timeout=40, allow_agent=False, look_for_keys=False)
sftp = client.open_sftp()
for rel in FILES:
    sftp.put(str(LOCAL / rel.replace("/", "\\")), f"{REMOTE}/{rel}")
    print("upload", rel)

# write remote update script as bytes to avoid encoding issues
script = f'''# -*- coding: utf-8 -*-
from app import get_db

name = {NAME!r}
desc = {DESC!r}
with get_db() as conn:
    conn.execute(
        "UPDATE products SET name = ?, description = ? WHERE id = 25",
        (name, desc),
    )
    conn.execute(
        "UPDATE warehouse_parts SET name = ? WHERE shop_product_id = 25",
        (name,),
    )
    conn.commit()
    p = conn.execute("SELECT id, name, description, stock, price_eur FROM products WHERE id=25").fetchone()
    print(dict(p))
'''
with sftp.file("/tmp/upd_wxr.py", "w") as f:
    f.write(script)
sftp.close()

cmd = (
    f"chown www-data:www-data {' '.join(REMOTE + '/' + r for r in FILES)} && "
    "systemctl restart a320-pedestal-shop && sleep 2 && "
    f"cd {REMOTE} && PYTHONPATH={REMOTE} .venv/bin/python /tmp/upd_wxr.py && "
    "systemctl is-active a320-pedestal-shop"
)
_, stdout, stderr = client.exec_command(cmd, timeout=120)
out_path = Path(r"C:\Users\skytycoon\Desktop\Test ordner\a320_shop_deploy\_out_wxr.txt")
out_path.write_text(
    stdout.read().decode("utf-8", "replace") + "\nERR\n" + stderr.read().decode("utf-8", "replace"),
    encoding="utf-8",
)
print(out_path.read_text(encoding="utf-8")[:2000])
client.close()
