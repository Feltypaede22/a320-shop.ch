import paramiko
from pathlib import Path

HOST = "217.160.54.240"
USER = "root"
PASSWORD = "0tVBsArHqgvvafn"
REMOTE = "/var/www/a320-pedestal-shop"
LOCAL = Path(r"C:\Users\skytycoon\Desktop\Test ordner\panel_shop")
FILES = [
    "app.py",
    "skypanel_hub.py",
    "brother_print_bridge.py",
    "bambu_bridge.py",
    "k40_bridge.py",
    "warehouse.py",
    "templates/admin_brother_print.html",
    "templates/admin_base.html",
    "templates/admin_order.html",
]

DESC24 = (
    "3D-gedruckte Encoder-/Drehknöpfe für das ACP (Audio Control Panel). "
    "Im Set: 15 Dreh-Encoder für diesen Preis. "
    "Passend zum A320-Pedestal. Encoder-Elektronik nicht enthalten — nur die 3D-Teile."
)
DESC26 = (
    "3D-gedruckte Beleuchtungsknöpfe für das Airbus A320 Cockpit. "
    "Im Set: 2 Stück für diesen Preis. Zum Aufstecken, ohne Elektronik."
)

client = paramiko.SSHClient()
client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
client.connect(HOST, 22, USER, PASSWORD, timeout=40, allow_agent=False, look_for_keys=False)
sftp = client.open_sftp()
for rel in FILES:
    local = LOCAL / rel.replace("/", "\\")
    if local.exists():
        sftp.put(str(local), f"{REMOTE}/{rel}")
        print("upload", rel)
sftp.close()

# Escape for SQL via python on server
cmd = f"""
chown -R www-data:www-data {REMOTE}/app.py {REMOTE}/skypanel_hub.py {REMOTE}/brother_print_bridge.py {REMOTE}/templates
systemctl restart a320-pedestal-shop
sleep 2
systemctl is-active a320-pedestal-shop
cd {REMOTE} && .venv/bin/python - <<'PY'
from app import get_db
DESC24 = {DESC24!r}
DESC26 = {DESC26!r}
with get_db() as c:
    c.execute('UPDATE products SET description = ? WHERE id = 24', (DESC24,))
    c.execute('UPDATE products SET description = ? WHERE id = 26', (DESC26,))
    c.commit()
    for i in (24, 26):
        r = c.execute('SELECT id, name, description FROM products WHERE id=?', (i,)).fetchone()
        print(i, r['name'], '|' , (r['description'] or '')[:90])
print('ok')
PY
"""
_, o, e = client.exec_command(cmd, timeout=120)
print(o.read().decode())
err = e.read().decode()
if err.strip():
    print("ERR", err[:2000])
client.close()
