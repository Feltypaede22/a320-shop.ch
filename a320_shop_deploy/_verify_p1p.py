import paramiko
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

client = paramiko.SSHClient()
client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
client.connect(
    "217.160.54.240", 22, "root", "0tVBsArHqgvvafn",
    timeout=40, allow_agent=False, look_for_keys=False,
)
cmd = r"""
systemctl is-active a320-pedestal-shop
cd /var/www/a320-pedestal-shop && .venv/bin/python - <<'PY'
from app import get_db, init_db
from warehouse import get_printer_state, BAMBU_PRINTERS, init_warehouse
init_db()
with get_db() as db:
    init_warehouse(db)
    db.commit()
    for k, label in BAMBU_PRINTERS.items():
        r = get_printer_state(db, k)
        print(k, label, 'ok' if r else 'MISSING', (r['online'] if r else None))
print('done')
PY
"""
_, o, e = client.exec_command(cmd, timeout=90)
print(o.read().decode("utf-8", "replace"))
print(e.read().decode("utf-8", "replace")[:1500])
client.close()
