import paramiko
c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect("217.160.54.240", 22, "root", "0tVBsArHqgvvafn", timeout=40, allow_agent=False, look_for_keys=False)
script = """
from app import get_order
from delivery_note import job_barcode
from returns import lookup_order_for_return
for oid in [16, 15, 14]:
    o = get_order(oid)
    if o:
        code = job_barcode(o.get('customer_id'), oid)
        ok, err = lookup_order_for_return(code)
        print(oid, code, 'ok' if ok else err, len(o.get('lines') or []))
"""
p = "/tmp/test_ret2.py"
sftp = c.open_sftp()
with sftp.file(p, "w") as f:
    f.write(script)
sftp.close()
_, o, _ = c.exec_command(
    "cd /var/www/a320-pedestal-shop && PYTHONPATH=/var/www/a320-pedestal-shop .venv/bin/python " + p,
    timeout=60,
)
print(o.read().decode())
c.close()
