import paramiko

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect("217.160.54.240", 22, "root", "0tVBsArHqgvvafn", timeout=40, allow_agent=False, look_for_keys=False)
script = r"""
from app import get_db
from warehouse import get_printer_state, printer_is_online, BAMBU_PRINTERS, now_utc
with get_db() as conn:
    for k in BAMBU_PRINTERS:
        st = get_printer_state(conn, k)
        d = dict(st) if st else {}
        print('PRINTER', k, 'online_flag', d.get('online'), 'state', d.get('gcode_state'), 'file', d.get('filename'), 'progress', d.get('progress'), 'last_seen', d.get('last_seen'), 'is_online', printer_is_online(st) if st else False)
    print('---JOBS---')
    rows = conn.execute(
        "SELECT id, printer_key, filename, print_key, qty, status, detail, created_at FROM printer_jobs ORDER BY id DESC LIMIT 12"
    ).fetchall()
    for r in rows:
        print(dict(r))
    print('---3D PARTS---')
    parts = conn.execute(
        "SELECT id, name, qty, print_key, barcode FROM warehouse_parts WHERE category='3d' OR lower(print_key) LIKE '%acp%' OR lower(name) LIKE '%encoder%' OR lower(name) LIKE '%beleucht%' ORDER BY name"
    ).fetchall()
    for p in parts:
        print(dict(p))
"""
sftp = c.open_sftp()
with sftp.file("/tmp/p1s_diag.py", "w") as f:
    f.write(script)
sftp.close()
_, o, e = c.exec_command(
    "cd /var/www/a320-pedestal-shop && PYTHONPATH=/var/www/a320-pedestal-shop .venv/bin/python /tmp/p1s_diag.py",
    timeout=60,
)
print(o.read().decode())
err = e.read().decode()
if err.strip():
    print("ERR", err[:1500])
c.close()
