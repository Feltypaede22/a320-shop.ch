"""Generate monthly inventory PDF on VPS and sync to Desktop folder."""
from __future__ import annotations

import sys
from pathlib import Path

import paramiko

HOST = "217.160.54.240"
USER = "root"
PASSWORD = "0tVBsArHqgvvafn"
REMOTE_SHOP = "/var/www/a320-pedestal-shop"
REMOTE_REPORTS = f"{REMOTE_SHOP}/monatsberichte"
LOCAL_MIRROR = Path(__file__).resolve().parent.parent / "PDF BACKUP"


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, 22, USER, PASSWORD, timeout=40, allow_agent=False, look_for_keys=False)

    # Generate on server
    cmd = (
        f"cd {REMOTE_SHOP} && "
        f"mkdir -p {REMOTE_REPORTS} && "
        f".venv/bin/python3 -c \"from inventory_monthly_pdf import write_monthly_report; "
        f"p=write_monthly_report(also_local=False); print(p)\""
    )
    _, stdout, stderr = client.exec_command(cmd, timeout=120)
    code = stdout.channel.recv_exit_status()
    out = stdout.read().decode("utf-8", "replace")
    err = stderr.read().decode("utf-8", "replace")
    print("generate:", out.strip() or err.strip())
    if code != 0:
        print("ERROR", err[:800])
        client.close()
        return 1

    LOCAL_MIRROR.mkdir(parents=True, exist_ok=True)
    sftp = client.open_sftp()
    try:
        for attr in sftp.listdir_attr(REMOTE_REPORTS):
            name = attr.filename
            if not name.endswith(".pdf"):
                continue
            remote = f"{REMOTE_REPORTS}/{name}"
            local = LOCAL_MIRROR / name
            sftp.get(remote, str(local))
            print("synced", name, "->", local)
    finally:
        sftp.close()
        client.close()

    print("done ->", LOCAL_MIRROR)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
