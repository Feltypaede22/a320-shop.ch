"""Deploy inventory PDF feature, generate report, install monthly 18:00 cron, sync to Desktop."""
from __future__ import annotations

import sys
from pathlib import Path

import paramiko

HOST = "217.160.54.240"
USER = "root"
PASSWORD = "0tVBsArHqgvvafn"
REMOTE = "/var/www/a320-pedestal-shop"
LOCAL_SHOP = Path(__file__).resolve().parent.parent / "panel_shop"
LOCAL_MIRROR = Path(__file__).resolve().parent.parent / "PDF BACKUP"
FILES = [
    "inventory_monthly_pdf.py",
    "warehouse.py",
    "app.py",
    "templates/admin_monatsberichte.html",
    "templates/admin_base.html",
]


def run(client, cmd, timeout=120):
    _, out, err = client.exec_command(cmd, timeout=timeout)
    code = out.channel.recv_exit_status()
    return code, out.read().decode("utf-8", "replace"), err.read().decode("utf-8", "replace")


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, 22, USER, PASSWORD, timeout=40, allow_agent=False, look_for_keys=False)
    sftp = client.open_sftp()
    for rel in FILES:
        local = LOCAL_SHOP / rel
        remote = f"{REMOTE}/{rel.replace(chr(92), '/')}"
        sftp.put(str(local), remote)
        print("uploaded", rel)
    sftp.close()

    run(client, f"mkdir -p {REMOTE}/monatsberichte && chown -R www-data:www-data {REMOTE}/monatsberichte")
    code, out, err = run(
        client,
        f"cd {REMOTE} && .venv/bin/python3 -c "
        "\"from inventory_monthly_pdf import write_monthly_report; "
        "p=write_monthly_report(also_local=False); print('ok', p)\"",
    )
    print("generate:", out.strip() or err.strip()[:500])
    if code != 0:
        print("FAIL generate", err[:800])
        client.close()
        return 1

    # 1x monatlich am 1. um 18:00; Sofort-Update laeuft bei Bestandsaenderung im Shop
    cron = (
        f"0 18 1 * * cd {REMOTE} && .venv/bin/python3 {REMOTE}/inventory_monthly_pdf.py "
        f">> {REMOTE}/monatsberichte/cron.log 2>&1"
    )
    run(
        client,
        "crontab -l 2>/dev/null | grep -v inventory_monthly_pdf | grep -v monatsberichte/cron.log > /tmp/cron.a320 || true; "
        f"echo '{cron}' >> /tmp/cron.a320; crontab /tmp/cron.a320; "
        "echo cron_ok; crontab -l | grep -F inventory_monthly_pdf || true",
    )
    run(client, "systemctl restart a320-pedestal-shop && systemctl is-active a320-pedestal-shop")

    LOCAL_MIRROR.mkdir(parents=True, exist_ok=True)
    sftp = client.open_sftp()
    for attr in sftp.listdir_attr(f"{REMOTE}/monatsberichte"):
        if not attr.filename.endswith(".pdf"):
            continue
        sftp.get(
            f"{REMOTE}/monatsberichte/{attr.filename}",
            str(LOCAL_MIRROR / attr.filename),
        )
        print("synced", attr.filename)
    sftp.close()
    client.close()
    print("folder", LOCAL_MIRROR)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
