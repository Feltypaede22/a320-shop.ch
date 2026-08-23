import paramiko
from pathlib import Path
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HOST = "217.160.54.240"
REMOTE = "/var/www/a320-pedestal-shop"
LOCAL = Path(r"C:\Users\skytycoon\Desktop\Test ordner\panel_shop")
FILES = [
    "label_queue.py",
    "label_print_bridge.py",
    "warehouse.py",
    "app.py",
    "shipping.py",
    "skypanel_hub.py",
    "skypanel_paths.py",
    "templates/admin_label_print.html",
    "templates/admin_base.html",
]

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(HOST, 22, "root", "0tVBsArHqgvvafn", timeout=40, allow_agent=False, look_for_keys=False)
s = c.open_sftp()
for rel in FILES:
    local = LOCAL / rel.replace("/", "\\")
    remote = f"{REMOTE}/{rel}"
    # ensure remote dir
    if "/" in rel:
        try:
            s.stat(str(Path(remote).parent).replace("\\", "/"))
        except OSError:
            pass
    s.put(str(local), remote)
    print("upload", rel)
s.close()
cmd = (
    "chown -R www-data:www-data /var/www/a320-pedestal-shop/label_queue.py "
    "/var/www/a320-pedestal-shop/label_print_bridge.py "
    "/var/www/a320-pedestal-shop/warehouse.py /var/www/a320-pedestal-shop/app.py "
    "/var/www/a320-pedestal-shop/shipping.py /var/www/a320-pedestal-shop/skypanel_hub.py "
    "/var/www/a320-pedestal-shop/templates/admin_label_print.html "
    "/var/www/a320-pedestal-shop/templates/admin_base.html && "
    "systemctl restart a320-pedestal-shop && sleep 2 && "
    "cd /var/www/a320-pedestal-shop && PYTHONPATH=/var/www/a320-pedestal-shop .venv/bin/python - <<'PY'\n"
    "from app import get_db\n"
    "from label_queue import init_label_queue, count_label_by_status\n"
    "with get_db() as conn:\n"
    "    init_label_queue(conn)\n"
    "    conn.commit()\n"
    "    print('counts', count_label_by_status(conn))\n"
    "print('ok')\n"
    "PY\n"
    "systemctl is-active a320-pedestal-shop"
)
_, o, e = c.exec_command(cmd, timeout=120)
out = o.read().decode("utf-8", "replace")
err = e.read().decode("utf-8", "replace")
Path(r"C:\Users\skytycoon\Desktop\Test ordner\a320_shop_deploy\_out_label.txt").write_text(
    out + "\nERR\n" + err, encoding="utf-8"
)
print(out)
if err.strip():
    print("ERR", err[:1500])
c.close()
