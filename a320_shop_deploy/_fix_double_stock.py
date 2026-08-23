"""Fix double shop stock after P1S booking; set Beleuchtungsknopf shop=lager."""
import paramiko
from pathlib import Path

HOST = "217.160.54.240"
USER = "root"
PASSWORD = "0tVBsArHqgvvafn"
REMOTE = "/var/www/a320-pedestal-shop"
LOCAL = Path(r"C:\Users\skytycoon\Desktop\Test ordner\panel_shop\warehouse.py")

client = paramiko.SSHClient()
client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
client.connect(HOST, 22, USER, PASSWORD, timeout=40, allow_agent=False, look_for_keys=False)
sftp = client.open_sftp()
sftp.put(str(LOCAL), f"{REMOTE}/warehouse.py")
print("upload warehouse.py")
sftp.close()

cmd = r"""
chown www-data:www-data /var/www/a320-pedestal-shop/warehouse.py
cd /var/www/a320-pedestal-shop && .venv/bin/python - <<'PY'
import sqlite3
c=sqlite3.connect('shop.db')
# Sync all 3d/mip/pedestal linked parts: shop.stock = warehouse.qty
rows=c.execute('''
SELECT p.id, p.name, p.stock, w.qty
FROM products p
JOIN warehouse_parts w ON w.shop_product_id=p.id
WHERE lower(trim(w.category)) IN ('3d','mip','pedestal','pcb')
''').fetchall()
fixed=[]
for pid, name, shop, qty in rows:
    qty=int(qty or 0); shop=int(shop or 0)
    if shop != qty:
        c.execute('UPDATE products SET stock=? WHERE id=?', (qty, pid))
        fixed.append((pid, name, shop, qty))
c.commit()
print('fixed', fixed)
for pid, name, shop, qty in c.execute('''
SELECT p.id, p.name, p.stock, w.qty
FROM products p
JOIN warehouse_parts w ON w.shop_product_id=p.id
WHERE p.id IN (24,26,19)
'''):
    print('check', pid, name, 'shop', shop, 'lager', qty)
c.close()
PY
systemctl restart a320-pedestal-shop
sleep 2
systemctl is-active a320-pedestal-shop
"""
_, o, e = client.exec_command(cmd, timeout=120)
print(o.read().decode())
err = e.read().decode()
if err.strip():
    print("ERR", err[:1500])
client.close()
