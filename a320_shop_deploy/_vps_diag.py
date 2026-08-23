import paramiko
c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect("217.160.54.240", 22, "root", "0tVBsArHqgvvafn", timeout=40, allow_agent=False, look_for_keys=False)
_, o, _ = c.exec_command("journalctl -u a320-pedestal-shop -n 40 --no-pager", timeout=60)
print(o.read().decode("utf-8", "replace"))
script = """
from app import app
c = app.test_client()
with c.session_transaction() as s:
    s['customer_id'] = 1
r = c.get('/konto/retouren')
print('GET', r.status_code)
if r.status_code != 200:
    print(r.data[:2000].decode('utf-8','replace'))
r2 = c.post('/konto/retouren/scan', data={'scan_code': 'K000001A000017'}, follow_redirects=True)
print('POST scan', r2.status_code)
if r2.status_code >= 400:
    print(r2.data[:2000].decode('utf-8','replace'))
"""
p = "/tmp/ret_err.py"
sftp = c.open_sftp()
with sftp.file(p, "w") as f:
    f.write(script)
sftp.close()
_, o, e = c.exec_command(
    "cd /var/www/a320-pedestal-shop && PYTHONPATH=/var/www/a320-pedestal-shop .venv/bin/python " + p,
    timeout=60,
)
print("--- TEST ---")
print(o.read().decode())
print(e.read().decode()[:1500])
c.close()
