import paramiko
from pathlib import Path
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HOST = "217.160.54.240"
USER = "root"
PASSWORD = "0tVBsArHqgvvafn"
REMOTE = "/var/www/a320-pedestal-shop"
LOCAL = Path(r"C:\Users\skytycoon\Desktop\Test ordner\panel_shop")
FILES = ["app.py", "warehouse.py", "templates/lager.html"]

client = paramiko.SSHClient()
client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
client.connect(HOST, 22, USER, PASSWORD, timeout=40, allow_agent=False, look_for_keys=False)
sftp = client.open_sftp()
for rel in FILES:
    sftp.put(str(LOCAL / rel.replace("/", "\\")), f"{REMOTE}/{rel}")
    print("upload", rel)

restore = r'''
from app import get_db
from warehouse import sync_shop_stock_from_part, now_utc

RESTORE_QTY = 26  # laut Druckbuchung Job 10

with get_db() as conn:
    part = conn.execute(
        "SELECT * FROM warehouse_parts WHERE shop_product_id = 24 OR lower(print_key) = 'acp_encorder' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if not part:
        print("NO PART")
    else:
        old = int(part["qty"] or 0)
        conn.execute(
            "UPDATE warehouse_parts SET qty = ?, updated_at = ? WHERE id = ?",
            (RESTORE_QTY, now_utc(), part["id"]),
        )
        note = sync_shop_stock_from_part(conn, part, RESTORE_QTY)
        conn.execute("UPDATE products SET coming_soon = 0 WHERE id = 24")
        conn.commit()
        shop = conn.execute("SELECT id, stock, coming_soon FROM products WHERE id=24").fetchone()
        print("PART", part["id"], part["name"], "qty", old, "->", RESTORE_QTY, note)
        print("SHOP", dict(shop))
'''
with sftp.file("/tmp/restore_acp.py", "w") as f:
    f.write(restore)
sftp.close()

cmd = (
    f"chown www-data:www-data {REMOTE}/app.py {REMOTE}/warehouse.py {REMOTE}/templates/lager.html && "
    "systemctl restart a320-pedestal-shop && sleep 2 && "
    f"cd {REMOTE} && PYTHONPATH={REMOTE} .venv/bin/python /tmp/restore_acp.py && "
    "systemctl is-active a320-pedestal-shop"
)
_, stdout, stderr = client.exec_command(cmd, timeout=120)
out = stdout.read().decode("utf-8", "replace")
err = stderr.read().decode("utf-8", "replace")
Path(r"C:\Users\skytycoon\Desktop\Test ordner\a320_shop_deploy\_out_fix.txt").write_text(
    out + "\nERR\n" + err, encoding="utf-8"
)
print(out)
if err.strip():
    print("ERR", err[:1500])
client.close()
