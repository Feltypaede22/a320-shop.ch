import paramiko

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect("217.160.54.240", 22, "root", "0tVBsArHqgvvafn", timeout=40, allow_agent=False, look_for_keys=False)
sftp = c.open_sftp()
with sftp.file("/var/www/a320-pedestal-shop/_inspect_sync.py", "w") as f:
    f.write(
        """
import sqlite3
conn = sqlite3.connect("shop.db")
conn.row_factory = sqlite3.Row
print("orders", conn.execute("select count(*) n from orders").fetchone()["n"])
print("null_cid", conn.execute("select count(*) n from orders where customer_id is null").fetchone()["n"])
print("customers", conn.execute("select count(*) n from customers").fetchone()["n"])
print("guests", conn.execute("select count(*) n from customers where password_hash is null or password_hash=''").fetchone()["n"])
print("paid", conn.execute("select count(*) n from orders where payment_status='paid'").fetchone()["n"])
for r in conn.execute('''
select o.id, o.customer_id, o.guest_email, o.payment_status, o.status, c.name,
       case when c.password_hash is null or c.password_hash='' then 1 else 0 end as is_guest
from orders o left join customers c on c.id=o.customer_id
order by o.id desc limit 15
'''):
    print(dict(r))
"""
    )
sftp.close()
_, o, e = c.exec_command(
    "cd /var/www/a320-pedestal-shop && .venv/bin/python _inspect_sync.py && rm -f _inspect_sync.py",
    timeout=40,
)
print(o.read().decode())
err = e.read().decode()
if err.strip():
    print("ERR", err[:1000])
c.close()
