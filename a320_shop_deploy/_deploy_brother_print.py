import paramiko
from pathlib import Path

HOST = "217.160.54.240"
USER = "root"
PASSWORD = "0tVBsArHqgvvafn"
REMOTE = "/var/www/a320-pedestal-shop"
LOCAL = Path(r"C:\Users\skytycoon\Desktop\Test ordner\panel_shop")
FILES = [
    "print_queue.py",
    "brother_print_bridge.py",
    "warehouse.py",
    "app.py",
    "templates/admin_brother_print.html",
    "templates/admin_base.html",
    "templates/admin_order.html",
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
chown -R www-data:www-data {REMOTE}/print_queue.py {REMOTE}/brother_print_bridge.py {REMOTE}/warehouse.py {REMOTE}/app.py {REMOTE}/templates
systemctl restart a320-pedestal-shop
sleep 2
systemctl is-active a320-pedestal-shop
cd {REMOTE} && .venv/bin/python - <<'PY'
from app import get_db, init_db
from print_queue import init_print_queue, list_recent_jobs
init_db()
with get_db() as c:
    init_print_queue(c)
    c.commit()
    print('jobs', len(list_recent_jobs(c, 5)))
print('brother print ok')
PY
"""
_, o, e = client.exec_command(cmd, timeout=120)
print(o.read().decode())
err = e.read().decode()
if err.strip():
    print("ERR", err[:2000])
client.close()
