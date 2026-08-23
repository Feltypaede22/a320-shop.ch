import paramiko
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect("217.160.54.240", 22, "root", "0tVBsArHqgvvafn", timeout=40, allow_agent=False, look_for_keys=False)
sftp = c.open_sftp()
with sftp.file("/var/www/a320-pedestal-shop/_test_k40.py", "w") as f:
    f.write(
        "from warehouse import parse_print_filename, book_laser_finished, init_warehouse\n"
        "from app import get_db\n"
        "print('parse', parse_print_filename('RMP 5+.svg'))\n"
        "with get_db() as conn:\n"
        "    init_warehouse(conn)\n"
        "    r = book_laser_finished(conn, filename='RMP 1+.svg', job_id='laser-deploy-test-rmp-3')\n"
        "    msg = r.get('message') or r.get('error') or ''\n"
        "    print('book', r.get('ok'), msg.encode('ascii','replace').decode())\n"
    )
sftp.close()
_, o, e = c.exec_command(
    "systemctl is-active a320-pedestal-shop; cd /var/www/a320-pedestal-shop && .venv/bin/python _test_k40.py && rm -f _test_k40.py",
    timeout=60,
)
print(o.read().decode("utf-8", "replace"))
err = e.read().decode("utf-8", "replace")
if err.strip():
    print("ERR", err[:2000])
c.close()
