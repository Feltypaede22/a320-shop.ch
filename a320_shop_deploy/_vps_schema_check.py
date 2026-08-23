import sqlite3
from pathlib import Path

import paramiko

HOST = "217.160.54.240"
PASSWORD = "0tVBsArHqgvvafn"  # VPS root

SCRIPT = r"""
import sqlite3, os
cands = [
 '/var/www/a320-pedestal-shop/shop.db',
 '/var/www/a320-pedestal-shop/data/shop.db',
 '/var/www/a320-pedestal-shop/panel_shop/shop.db',
]
for p in cands:
    print('exists', p, os.path.exists(p))
db = next((p for p in cands if os.path.exists(p)), None)
print('using', db)
if not db:
    raise SystemExit(1)
conn = sqlite3.connect(db)
print('tables', [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY 1")])
for t in ('products', 'warehouse_parts', 'parts'):
    try:
        cols = [r[1] for r in conn.execute(f'PRAGMA table_info({t})')]
        print(t, cols)
        print(t+'_count', conn.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0])
    except Exception as e:
        print(t, 'ERR', e)
"""

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(HOST, 22, "root", PASSWORD, timeout=40, allow_agent=False, look_for_keys=False)
sftp = c.open_sftp()
with sftp.file("/tmp/schema_check.py", "w") as f:
    f.write(SCRIPT)
sftp.close()
_, o, e = c.exec_command("/var/www/a320-pedestal-shop/.venv/bin/python3 /tmp/schema_check.py", timeout=30)
o.channel.recv_exit_status()
print(o.read().decode())
print(e.read().decode()[:400])
c.close()
