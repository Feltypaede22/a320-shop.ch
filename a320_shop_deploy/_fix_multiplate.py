import paramiko
from pathlib import Path

HOST = "217.160.54.240"
USER = "root"
PASSWORD = "0tVBsArHqgvvafn"
REMOTE = "/var/www/a320-pedestal-shop"
LOCAL = Path(r"C:\Users\skytycoon\Desktop\Test ordner\panel_shop")

client = paramiko.SSHClient()
client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
client.connect(HOST, 22, USER, PASSWORD, timeout=40, allow_agent=False, look_for_keys=False)
sftp = client.open_sftp()
sftp.put(str(LOCAL / "warehouse.py"), f"{REMOTE}/warehouse.py")
print("upload warehouse.py")
rebook = r'''
from app import get_db
from warehouse import book_print_finished, parse_print_filename_parts, aggregate_print_filename

with get_db() as conn:
    row = conn.execute(
        "SELECT id, job_id, filename, status FROM printer_jobs WHERE id = 9"
    ).fetchone()
    if not row:
        print("no job 9")
    else:
        fn = row["filename"]
        print("FILE", fn)
        print("PARTS", parse_print_filename_parts(fn))
        print("AGG", aggregate_print_filename(fn))
        if row["status"] == "ignored":
            conn.execute("DELETE FROM printer_jobs WHERE id = 9")
            conn.commit()
            result = book_print_finished(
                conn,
                filename=fn,
                job_id=row["job_id"].split(":", 1)[-1] if row["job_id"].startswith("p1s:") else row["job_id"],
                printer_key="p1s",
            )
            print("REBOOK", result)
        else:
            print("status already", row["status"])
    p = conn.execute(
        "SELECT name, qty, print_key FROM warehouse_parts "
        "WHERE lower(print_key) LIKE '%encord%' OR lower(name) LIKE '%encord%'"
    ).fetchone()
    print("STOCK", dict(p) if p else None)
'''
with sftp.file("/tmp/rebook_p1s.py", "w") as f:
    f.write(rebook)
sftp.close()
cmd = (
    f"chown www-data:www-data {REMOTE}/warehouse.py && "
    "systemctl restart a320-pedestal-shop && sleep 2 && "
    f"cd {REMOTE} && PYTHONPATH={REMOTE} .venv/bin/python /tmp/rebook_p1s.py && "
    "systemctl is-active a320-pedestal-shop"
)
_, stdout, stderr = client.exec_command(cmd, timeout=120)
print(stdout.read().decode("utf-8", "replace"))
err = stderr.read().decode("utf-8", "replace")
if err.strip():
    print("ERR", err[:2500])
client.close()
