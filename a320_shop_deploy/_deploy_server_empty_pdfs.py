"""Deploy: IONOS speichert keine PDFs dauerhaft — Queue → Raspi + PC, dann loeschen."""
from __future__ import annotations

import sys
from pathlib import Path

import paramiko

ROOT = Path(__file__).resolve().parents[1]
HOST = "217.160.54.240"
USER = "root"
PASSWORD = "0tVBsArHqgvvafn"
REMOTE = "/var/www/a320-pedestal-shop"
FILES = [
    "backup_queue.py",
    "order_docs.py",
    "inventory_monthly_pdf.py",
    "warehouse.py",
    "app.py",
    "doc_backup_bridge.py",
    "templates/admin_monatsberichte.html",
]

REMOTE_PURGE = r"""
from backup_queue import wipe_server_pdf_dirs, init_backup_queue, EXPECTED_CLIENTS, now_utc
import sqlite3
from pathlib import Path
n = wipe_server_pdf_dirs()
print("wiped_pdfs", n)
conn = sqlite3.connect("shop.db")
conn.row_factory = sqlite3.Row
init_backup_queue(conn)
stamp = now_utc()
conn.execute(
    "UPDATE doc_backup_jobs SET pdf_blob = NULL, purged_at = COALESCE(purged_at, ?), rel_path = ''",
    (stamp,),
)
conn.commit()
print("forced_purge_all_blobs ok need", sorted(EXPECTED_CLIENTS))
for d in ("order_docs", "monatsberichte"):
    p = Path(d)
    p.mkdir(exist_ok=True)
    print(d, "pdfs_left", len(list(p.glob("*.pdf"))))
conn.close()
"""


def run(client, cmd, timeout=120):
    _, out, err = client.exec_command(cmd, timeout=timeout)
    code = out.channel.recv_exit_status()
    return (
        code,
        out.read().decode("utf-8", "replace"),
        err.read().decode("utf-8", "replace"),
    )


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(
        HOST, 22, USER, PASSWORD, timeout=40, allow_agent=False, look_for_keys=False
    )
    sftp = client.open_sftp()
    shop = ROOT / "panel_shop"
    for rel in FILES:
        local = shop / rel
        if not local.is_file():
            print("MISSING", rel)
            continue
        remote = f"{REMOTE}/{rel.replace(chr(92), '/')}"
        sftp.put(str(local), remote)
        print("uploaded", rel)
    with sftp.file("/tmp/purge_server_pdfs.py", "w") as f:
        f.write(REMOTE_PURGE)
    sftp.close()

    code, out, err = run(
        client,
        f"cd {REMOTE} && PYTHONPATH={REMOTE} .venv/bin/python3 /tmp/purge_server_pdfs.py && "
        "systemctl restart a320-pedestal-shop && systemctl is-active a320-pedestal-shop",
        timeout=180,
    )
    print(out)
    if err.strip():
        print("stderr", err[:800])
    client.close()
    return 0 if code == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
