"""Deploy Backup-Queue (VPS) + Doc-Backup-Bridge (Raspi) + Windows Autostart."""
from __future__ import annotations

import sys
from pathlib import Path

import paramiko

ROOT = Path(__file__).resolve().parents[1]
HOST = "217.160.54.240"
USER = "root"
PASSWORD = "0tVBsArHqgvvafn"
REMOTE = "/var/www/a320-pedestal-shop"
VPS_FILES = [
    "backup_queue.py",
    "order_docs.py",
    "inventory_monthly_pdf.py",
    "warehouse.py",
    "app.py",
    "doc_backup_bridge.py",
]


def run(client, cmd, timeout=120):
    _, out, err = client.exec_command(cmd, timeout=timeout)
    code = out.channel.recv_exit_status()
    return code, out.read().decode("utf-8", "replace"), err.read().decode("utf-8", "replace")


def deploy_vps() -> None:
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, 22, USER, PASSWORD, timeout=40, allow_agent=False, look_for_keys=False)
    sftp = client.open_sftp()
    shop = ROOT / "panel_shop"
    for rel in VPS_FILES:
        sftp.put(str(shop / rel), f"{REMOTE}/{rel}")
        print("vps", rel)
    sftp.close()
    # Seed: bestehende order_docs + aktueller Lagerbestand in Queue
    seed = r"""
import sqlite3
from pathlib import Path
from backup_queue import init_backup_queue, enqueue_backup_file, enqueue_inventory_backup
from inventory_monthly_pdf import write_monthly_report, REPORTS_DIR

APP = Path('/var/www/a320-pedestal-shop')
conn = sqlite3.connect(str(APP / 'shop.db'))
conn.row_factory = sqlite3.Row
init_backup_queue(conn)
n = 0
for p in sorted((APP / 'order_docs').glob('*.pdf')):
    kind = 'sonstiges'
    low = p.name.lower()
    if low.startswith('lieferschein_'):
        kind = 'lieferschein'
    elif low.startswith(('rechnung_', 'proforma_', 'stornorechnung_')):
        kind = 'rechnung'
    else:
        continue
    enqueue_backup_file(conn, kind=kind, filename=p.name, rel_path=f'order_docs/{p.name}')
    n += 1
path = write_monthly_report(also_local=False)
enqueue_inventory_backup(conn, path)
conn.commit()
print('seeded', n, 'docs +', path.name)
conn.close()
"""
    run(client, f"systemctl restart a320-pedestal-shop && systemctl is-active a320-pedestal-shop")
    code, out, err = run(
        client,
        f"cd {REMOTE} && .venv/bin/python3 - <<'PY'\n{seed}\nPY",
        timeout=180,
    )
    print("seed:", out.strip() or err.strip()[:600])
    client.close()


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    deploy_vps()
    # Windows Autostart + einmal starten
    from _install_windows_doc_backup import main as win_main

    win_main()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
