import paramiko
from pathlib import Path

HOST = "217.160.54.240"
USER = "root"
PASSWORD = "0tVBsArHqgvvafn"
REMOTE = "/var/www/a320-pedestal-shop"
LOCAL = Path(r"C:\Users\skytycoon\Desktop\Test ordner\panel_shop")
FILES = [
    "brother_print_bridge.py",
    "skypanel_hub.py",
    "templates/index.html",
    "templates/produkt.html",
    "templates/warenkorb.html",
    "templates/checkout.html",
    "i18n.py",
]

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
_, o, e = client.exec_command(
    f"chown -R www-data:www-data {REMOTE}/templates {REMOTE}/brother_print_bridge.py {REMOTE}/i18n.py; systemctl restart a320-pedestal-shop; sleep 2; systemctl is-active a320-pedestal-shop",
    timeout=60,
)
print(o.read().decode())
err = e.read().decode()
if err.strip():
    print("ERR", err[:1000])
client.close()
