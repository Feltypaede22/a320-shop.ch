import paramiko
from pathlib import Path

HOST = "217.160.54.240"
USER = "root"
PASSWORD = "0tVBsArHqgvvafn"
REMOTE = "/var/www/a320-pedestal-shop"
LOCAL = Path(r"C:\Users\skytycoon\Desktop\Test ordner\panel_shop")
FILES = [
    "app.py",
    "templates/admin_dokumente.html",
    "templates/admin_dokumente_kunde.html",
]

client = paramiko.SSHClient()
client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
client.connect(HOST, 22, USER, PASSWORD, timeout=40, allow_agent=False, look_for_keys=False)
sftp = client.open_sftp()
for rel in FILES:
    sftp.put(str(LOCAL / rel.replace("/", "\\")), f"{REMOTE}/{rel}")
    print("upload", rel)
with sftp.file(f"{REMOTE}/_sync_now.py", "w") as f:
    f.write("from app import sync_shop_order_documents\nprint('synced', sync_shop_order_documents())\n")
sftp.close()
cmd = (
    f"chown www-data:www-data {REMOTE}/app.py "
    f"{REMOTE}/templates/admin_dokumente.html {REMOTE}/templates/admin_dokumente_kunde.html && "
    "systemctl restart a320-pedestal-shop && sleep 2 && "
    f"cd {REMOTE} && .venv/bin/python _sync_now.py && rm -f _sync_now.py && "
    f"chown -R www-data:www-data {REMOTE}/order_docs && ls {REMOTE}/order_docs && "
    "systemctl is-active a320-pedestal-shop"
)
_, stdout, stderr = client.exec_command(cmd, timeout=180)
print(stdout.read().decode("utf-8", "replace"))
err = stderr.read().decode("utf-8", "replace")
if err.strip():
    print("ERR", err[:2500])
client.close()
