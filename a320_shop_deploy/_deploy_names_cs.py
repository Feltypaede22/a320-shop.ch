import paramiko
from pathlib import Path

HOST = "217.160.54.240"
USER = "root"
PASSWORD = "0tVBsArHqgvvafn"
REMOTE = "/var/www/a320-pedestal-shop"
LOCAL = Path(r"C:\Users\skytycoon\Desktop\Test ordner\panel_shop")
FILES = [
    "app.py",
    "templates/admin.html",
    "templates/admin_coming_soon.html",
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
chown www-data:www-data {REMOTE}/app.py {REMOTE}/templates/admin.html {REMOTE}/templates/admin_coming_soon.html
systemctl restart a320-pedestal-shop
sleep 2
systemctl is-active a320-pedestal-shop
cd {REMOTE}
.venv/bin/python - <<'PY'
from app import init_db, get_db
init_db()
c = get_db()
r = c.execute("SELECT id,name,name_en,stock,coming_soon FROM products WHERE id=24").fetchone()
print(dict(r))
c.close()
PY
"""
_, stdout, stderr = client.exec_command(cmd, timeout=120)
print(stdout.read().decode("utf-8", "replace"))
err = stderr.read().decode("utf-8", "replace")
if err.strip():
    print("ERR", err[:2500])
client.close()
