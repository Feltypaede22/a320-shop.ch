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
    "i18n.py",
    "templates/produkt.html",
    "templates/index.html",
]

client = paramiko.SSHClient()
client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
client.connect(HOST, 22, USER, PASSWORD, timeout=40, allow_agent=False, look_for_keys=False)
sftp = client.open_sftp()
for rel in FILES:
    sftp.put(str(LOCAL / rel.replace("/", "\\")), f"{REMOTE}/{rel}")
    print("upload", rel)
sftp.close()

cmd = (
    f"chown www-data:www-data {' '.join(REMOTE + '/' + r for r in FILES)} && "
    "systemctl restart a320-pedestal-shop && sleep 2 && "
    "systemctl is-active a320-pedestal-shop"
)
_, stdout, stderr = client.exec_command(cmd, timeout=90)
print(stdout.read().decode("utf-8", "replace"))
err = stderr.read().decode("utf-8", "replace")
if err.strip():
    print("ERR", err[:800])
client.close()
