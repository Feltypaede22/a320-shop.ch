import paramiko

client = paramiko.SSHClient()
client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
client.connect(
    "217.160.54.240", 22, "root", "0tVBsArHqgvvafn",
    timeout=40, allow_agent=False, look_for_keys=False,
)
cmd = r"""
cd /var/www/a320-pedestal-shop && .venv/bin/python - <<'PY'
import sqlite3
c=sqlite3.connect('shop.db'); c.row_factory=sqlite3.Row
print('=== products stock>0 ===')
for r in c.execute('SELECT id,code,name,stock FROM products WHERE stock>0 ORDER BY id'):
    print(dict(r))
print('=== warehouse linked ===')
for r in c.execute('SELECT id,name,qty,shop_product_id,print_key,category FROM warehouse_parts WHERE shop_product_id IS NOT NULL AND shop_product_id!=0 ORDER BY shop_product_id,id'):
    print(dict(r))
print('=== recent print jobs ===')
try:
    for r in c.execute('SELECT id,filename,print_key,qty,part_id,part_name,status,detail,created_at FROM print_jobs ORDER BY id DESC LIMIT 12'):
        print(dict(r))
except Exception as e:
    print('print_jobs', e)
print('=== recent moves ===')
for r in c.execute('SELECT id,part_id,delta,qty_after,note,created_at FROM warehouse_moves ORDER BY id DESC LIMIT 20'):
    print(dict(r))
PY
"""
_, stdout, stderr = client.exec_command(cmd, timeout=60)
print(stdout.read().decode("utf-8", "replace"))
err = stderr.read().decode("utf-8", "replace")
if err.strip():
    print("ERR", err[:2000])
client.close()
