"""Neues Post-Etikett für Demo-Bestellung #16 drucken."""
from __future__ import annotations

import sys
from pathlib import Path

import paramiko

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

VPS = "217.160.54.240"
VPS_PW = "0tVBsArHqgvvafn"
REMOTE = "/var/www/a320-pedestal-shop"
PI_HOSTS = ["192.168.1.116", "192.168.1.119"]
KEY = Path.home() / ".ssh" / "id_ed25519"
ORDER_ID = 16


def main() -> int:
    script = f"""
from app import get_db
from label_queue import enqueue_label_for_packed
with get_db() as conn:
    r = enqueue_label_for_packed(conn, {ORDER_ID}, reason="post_layout_v2")
    conn.commit()
    print(r)
"""
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(VPS, 22, "root", VPS_PW, timeout=40, allow_agent=False, look_for_keys=False)
    p = "/tmp/relabel.py"
    sftp = c.open_sftp()
    with sftp.file(p, "w") as f:
        f.write(script)
    sftp.close()
    _, o, e = c.exec_command(
        f"cd {REMOTE} && PYTHONPATH={REMOTE} .venv/bin/python {p}", timeout=60
    )
    print(o.read().decode(), e.read().decode()[:300])
    c.close()

    key = paramiko.Ed25519Key.from_private_key_file(str(KEY))
    for host in PI_HOSTS:
        pc = paramiko.SSHClient()
        pc.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            pc.connect(host, username="feltypaede", pkey=key, timeout=12)
            cmd = (
                "cd ~/SkyPanel-Raspi/bridges && ../.venv/bin/python -c "
                "'import label_print_bridge as l; c=l.load_cfg(); "
                "t=l.login_token(c.get(\"password\") or \"skypanel\"); l.process_once(c,t)'"
            )
            _, po, _ = pc.exec_command(cmd, timeout=60)
            print("PI:", po.read().decode())
            pc.close()
            return 0
        except Exception as exc:
            print(host, exc)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
