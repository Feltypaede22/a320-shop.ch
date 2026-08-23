import paramiko
from pathlib import Path
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HOST = "217.160.54.240"
REMOTE = "/var/www/a320-pedestal-shop"
LOCAL = Path(r"C:\Users\skytycoon\Desktop\Test ordner\panel_shop")
FILES = [
    "warehouse.py",
    "skypanel_paths.py",
    "bambu_bridge.py",
    "k40_bridge.py",
    "brother_print_bridge.py",
    "skypanel_hub.py",
    "lager_scanner.py",
]

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(HOST, 22, "root", "0tVBsArHqgvvafn", timeout=40, allow_agent=False, look_for_keys=False)
s = c.open_sftp()
for rel in FILES:
    s.put(str(LOCAL / rel), f"{REMOTE}/{rel}")
    print("upload", rel)
s.close()
cmd = (
    f"chown www-data:www-data {' '.join(REMOTE + '/' + f for f in FILES)} && "
    "systemctl restart a320-pedestal-shop && sleep 2 && systemctl is-active a320-pedestal-shop"
)
_, o, e = c.exec_command(cmd, timeout=90)
print(o.read().decode())
err = e.read().decode()
if err.strip():
    print("ERR", err[:800])
c.close()
