import paramiko

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect("217.160.54.240", 22, "root", "0tVBsArHqgvvafn", timeout=40, allow_agent=False, look_for_keys=False)
script = r"""
from app import get_db
from print_queue import ack_job
with get_db() as conn:
    for jid in (1, 2):
        ack_job(conn, jid, ok=True, error="")
        print("acked", jid)
    conn.commit()
    rows = conn.execute(
        "SELECT id, doc_type, status FROM doc_print_jobs WHERE order_id=6"
    ).fetchall()
    print([(r["id"], r["doc_type"], r["status"]) for r in rows])
"""
sftp = c.open_sftp()
with sftp.file("/tmp/ack_jobs.py", "w") as f:
    f.write(script)
sftp.close()
_, o, e = c.exec_command(
    "cd /var/www/a320-pedestal-shop && PYTHONPATH=/var/www/a320-pedestal-shop .venv/bin/python /tmp/ack_jobs.py",
    timeout=60,
)
print(o.read().decode())
print(e.read().decode()[:500])
c.close()
