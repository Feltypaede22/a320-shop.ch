import paramiko

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect("217.160.54.240", 22, "root", "0tVBsArHqgvvafn", timeout=40, allow_agent=False, look_for_keys=False)
script = r"""
from app import get_db
from print_queue import now_utc
with get_db() as conn:
    rows = conn.execute(
        "SELECT id, status FROM doc_print_jobs WHERE status IN ('pending','printing')"
    ).fetchall()
    stamp = now_utc()
    for r in rows:
        conn.execute(
            "UPDATE doc_print_jobs SET status='done', error='gestoppt (Dauerdruck-Schutz)', updated_at=? WHERE id=?",
            (stamp, int(r['id'])),
        )
        print('cleared', r['id'], r['status'])
    conn.commit()
    print('done', len(rows))
"""
sftp = c.open_sftp()
with sftp.file("/tmp/clear_print_q.py", "w") as f:
    f.write(script)
sftp.close()
_, o, e = c.exec_command(
    "cd /var/www/a320-pedestal-shop && PYTHONPATH=/var/www/a320-pedestal-shop .venv/bin/python /tmp/clear_print_q.py",
    timeout=60,
)
print(o.read().decode())
print(e.read().decode()[:400])
c.close()
