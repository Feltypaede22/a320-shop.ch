import paramiko
from pathlib import Path

HOST = "217.160.54.240"
USER = "root"
PASSWORD = "0tVBsArHqgvvafn"
REMOTE = "/var/www/a320-pedestal-shop"
LOCAL = Path(r"C:\Users\skytycoon\Desktop\Test ordner\panel_shop")
FILES = [
    "app.py",
    "manufacture.py",
    "i18n.py",
    "templates/herstellung.html",
    "templates/admin_herstellung.html",
    "templates/admin_base.html",
    "templates/index.html",
    "templates/_shop_nav.html",
]

client = paramiko.SSHClient()
client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
client.connect(HOST, 22, USER, PASSWORD, timeout=40, allow_agent=False, look_for_keys=False)
sftp = client.open_sftp()
try:
    sftp.mkdir(f"{REMOTE}/static/uploads/herstellung")
except Exception:
    pass
for rel in FILES:
    sftp.put(str(LOCAL / rel.replace("/", "\\")), f"{REMOTE}/{rel}")
    print("upload", rel)
sftp.close()
cmd = f"""
chown -R www-data:www-data {REMOTE}/app.py {REMOTE}/manufacture.py {REMOTE}/i18n.py {REMOTE}/templates {REMOTE}/static/uploads/herstellung
systemctl restart a320-pedestal-shop
sleep 2
systemctl is-active a320-pedestal-shop
cd {REMOTE} && .venv/bin/python -c "from app import init_db; init_db(); print('mfg_ok')"
"""
_, o, e = client.exec_command(cmd, timeout=120)
print(o.read().decode())
err = e.read().decode()
if err.strip():
    print("ERR", err[:2000])
client.close()
