import paramiko
from pathlib import Path

HOST = "217.160.54.240"
USER = "root"
PASSWORD = "0tVBsArHqgvvafn"
REMOTE = "/var/www/a320-pedestal-shop"
LOCAL = Path(r"C:\Users\skytycoon\Desktop\Test ordner\panel_shop")
FILES = [
    "warehouse.py",
    "k40_bridge.py",
    "templates/lager_laser.html",
    "templates/admin_base.html",
]

TEST = r"""
from warehouse import parse_print_filename, book_laser_finished, init_warehouse
from app import get_db
print('parse', parse_print_filename('RMP 5+.svg'))
with get_db() as conn:
    init_warehouse(conn)
    r = book_laser_finished(conn, filename='RMP 1+.svg', job_id='laser-deploy-test-rmp-1')
    print('book', r.get('ok'), r.get('message') or r.get('error'))
"""

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(HOST, 22, USER, PASSWORD, timeout=40, allow_agent=False, look_for_keys=False)
sftp = c.open_sftp()
for rel in FILES:
    sftp.put(str(LOCAL / rel.replace("/", "\\")), f"{REMOTE}/{rel}")
    print("upload", rel)
with sftp.file(f"{REMOTE}/_test_k40.py", "w") as f:
    f.write(TEST)
sftp.close()
cmd = (
    f"chown www-data:www-data {REMOTE}/warehouse.py {REMOTE}/k40_bridge.py "
    f"{REMOTE}/templates/lager_laser.html {REMOTE}/templates/admin_base.html && "
    "systemctl restart a320-pedestal-shop && sleep 2 && systemctl is-active a320-pedestal-shop && "
    f"cd {REMOTE} && .venv/bin/python _test_k40.py && rm -f _test_k40.py"
)
_, o, e = c.exec_command(cmd, timeout=90)
print(o.read().decode("utf-8", "replace"))
err = e.read().decode("utf-8", "replace")
if err.strip():
    print("ERR", err[:2000])
c.close()
