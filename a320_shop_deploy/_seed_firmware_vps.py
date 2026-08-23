"""Deploy firmware folder + run local seed sync on VPS."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import paramiko

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HOST = "217.160.54.240"
USER = "root"
PASSWORD = "0tVBsArHqgvvafn"
LOCAL_FW = Path(__file__).resolve().parent.parent / "firmware"
REMOTE_WEB = "/var/www/a320-pedestal-shop"


def run(client, cmd, timeout=120):
    _, stdout, stderr = client.exec_command(cmd, timeout=timeout)
    code = stdout.channel.recv_exit_status()
    return code, stdout.read().decode("utf-8", "replace"), stderr.read().decode("utf-8", "replace")


def sftp_put_tree(sftp, local: Path, remote: str) -> int:
    n = 0
    for root, _, files in os.walk(local):
        rel = os.path.relpath(root, local).replace("\\", "/")
        rdir = remote if rel == "." else f"{remote}/{rel}"
        for part in rdir.strip("/").split("/"):
            pass
        try:
            sftp.stat(rdir)
        except OSError:
            cur = ""
            for p in rdir.strip("/").split("/"):
                cur += "/" + p
                try:
                    sftp.stat(cur)
                except OSError:
                    sftp.mkdir(cur)
        for name in files:
            if name.endswith((".pyc",)):
                continue
            sftp.put(str(Path(root) / name), f"{rdir}/{name}")
            n += 1
    return n


def main() -> int:
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, 22, USER, PASSWORD, timeout=40, allow_agent=False, look_for_keys=False)
    sftp = client.open_sftp()
    remote_fw = f"{REMOTE_WEB}/../firmware"
    # firmware neben panel_shop auf dem Server
    remote_fw = "/var/www/a320-shop-firmware"
    n = sftp_put_tree(sftp, LOCAL_FW, remote_fw)
    sftp.close()
    print("uploaded firmware files", n)

    py = f"""
import sys
sys.path.insert(0, '{REMOTE_WEB}')
from app import app, get_db
from firmware_sync import sync_firmware_from_local
from pathlib import Path
with app.app_context():
    with get_db() as conn:
        r = sync_firmware_from_local(conn, Path('{remote_fw}'))
print('synced', len(r.get('synced') or []), 'errors', r.get('errors'))
"""
    code, out, err = run(
        client,
        f"cd {REMOTE_WEB} && PYTHONPATH={REMOTE_WEB} .venv/bin/python3 - <<'PY'\n{py}\nPY",
        timeout=180,
    )
    print(out.strip())
    if err.strip():
        print(err.strip())
    client.close()
    return code


if __name__ == "__main__":
    raise SystemExit(main())
