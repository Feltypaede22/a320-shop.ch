import paramiko
from pathlib import Path

HOST = "217.160.54.240"
USER = "root"
PASSWORD = "0tVBsArHqgvvafn"
REMOTE = "/var/www/a320-pedestal-shop"
LOCAL = Path(r"C:\Users\skytycoon\Desktop\Test ordner\panel_shop")
FILES = [
    "warehouse.py",
    "bambu_bridge.py",
    "templates/lager_drucker.html",
    "templates/lager.html",
    "templates/admin_base.html",
]

client = paramiko.SSHClient()
client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
client.connect(HOST, 22, USER, PASSWORD, timeout=40, allow_agent=False, look_for_keys=False)
sftp = client.open_sftp()
for rel in FILES:
    sftp.put(str(LOCAL / rel.replace("/", "\\")), f"{REMOTE}/{rel}")
    print("upload", rel)
sftp.close()
cmd = f"""
chown -R www-data:www-data {REMOTE}/warehouse.py {REMOTE}/bambu_bridge.py {REMOTE}/templates
systemctl restart a320-pedestal-shop
sleep 2
systemctl is-active a320-pedestal-shop
cd {REMOTE} && .venv/bin/python - <<'PY'
from warehouse import init_warehouse, get_printer_state, BAMBU_PRINTERS
from app import get_db
with get_db() as c:
    init_warehouse(c)
    c.commit()
    for k in BAMBU_PRINTERS:
        r = get_printer_state(c, k)
        print(k, dict(r) if r else None)
print('ok')
PY
"""
_, o, e = client.exec_command(cmd, timeout=120)
print(o.read().decode())
err = e.read().decode()
if err.strip():
    print("ERR", err[:2000])
client.close()
