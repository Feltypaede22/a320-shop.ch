"""Jobs der Order erneut pending setzen und lokal einmal drucken."""
from __future__ import annotations

import json
import time
import urllib.request
from pathlib import Path

import paramiko

HOST = "217.160.54.240"
USER = "root"
PASSWORD = "0tVBsArHqgvvafn"
REMOTE = "/var/www/a320-pedestal-shop"
SHOP = "https://a320-shop.ch"
ORDER_ID = 6


def main() -> None:
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, 22, USER, PASSWORD, timeout=40, allow_agent=False, look_for_keys=False)
    script = f"""
from print_queue import requeue_job
from app import get_db
with get_db() as c:
    rows = c.execute('SELECT id FROM doc_print_jobs WHERE order_id={ORDER_ID}').fetchall()
    for r in rows:
        requeue_job(c, int(r['id']))
        print('requeued', r['id'])
    c.commit()
"""
    remote = "/tmp/requeue_canon.py"
    sftp = client.open_sftp()
    with sftp.file(remote, "w") as f:
        f.write(script)
    sftp.close()
    _, o, e = client.exec_command(
        f"cd {REMOTE} && PYTHONPATH={REMOTE} .venv/bin/python {remote}", timeout=60
    )
    print(o.read().decode())
    print(e.read().decode()[:500])
    client.close()

    # lokal einmal drucken (ohne ganze EXE neu zu bauen)
    import sys

    sys.path.insert(0, str(Path(r"C:\Users\skytycoon\Desktop\Test ordner\panel_shop")))
    import brother_print_bridge as canon

    cfg = canon.load_cfg()
    cfg["printer_name"] = "Canon GX6000 series"
    cfg["enabled"] = True
    canon.save_cfg(cfg)
    token = canon.login_token(cfg.get("password") or "skypanel")
    bridge = canon.BrotherBridge(cfg, token)
    n = bridge.process_once()
    print("printed_docs", n)

    # Status vom Server
    time.sleep(2)
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, 22, USER, PASSWORD, timeout=40, allow_agent=False, look_for_keys=False)
    _, o, _ = client.exec_command(
        f"cd {REMOTE} && PYTHONPATH={REMOTE} .venv/bin/python -c \""
        f"import json; from app import get_db; "
        f"c=get_db(); rows=c.execute('SELECT id,doc_type,status,error FROM doc_print_jobs WHERE order_id={ORDER_ID}').fetchall(); "
        f"print(json.dumps([dict(r) for r in rows], ensure_ascii=False))\""
        , timeout=60
    )
    print("final", o.read().decode())
    client.close()


if __name__ == "__main__":
    main()
