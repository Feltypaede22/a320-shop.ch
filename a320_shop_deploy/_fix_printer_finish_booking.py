"""Bridge-Fix deployen + Hub hart neu starten."""
from __future__ import annotations

import sys
from pathlib import Path

import paramiko

ROOT = Path(__file__).resolve().parents[1]
PI_HOSTS = ["192.168.1.116", "192.168.1.119", "192.168.1.118"]
PI_USER = "feltypaede"
KEY = Path.home() / ".ssh" / "id_ed25519"
VPS = "217.160.54.240"
VPS_PW = "0tVBsArHqgvvafn"
REMOTE = "/var/www/a320-pedestal-shop"


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    # VPS warehouse (inventory refresh after print)
    vc = paramiko.SSHClient()
    vc.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    vc.connect(VPS, 22, "root", VPS_PW, timeout=40, allow_agent=False, look_for_keys=False)
    sftp = vc.open_sftp()
    sftp.put(str(ROOT / "panel_shop" / "warehouse.py"), f"{REMOTE}/warehouse.py")
    sftp.close()
    _, o, e = vc.exec_command(
        "systemctl restart a320-pedestal-shop && systemctl is-active a320-pedestal-shop",
        timeout=60,
    )
    print("vps", o.read().decode(), e.read().decode()[:200])
    vc.close()

    key = paramiko.Ed25519Key.from_private_key_file(str(KEY))
    for host in PI_HOSTS:
        try:
            p = paramiko.SSHClient()
            p.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            p.connect(host, username=PI_USER, pkey=key, timeout=12, allow_agent=False, look_for_keys=False)
            print("SSH", host)
            sftp = p.open_sftp()
            remote = f"/home/{PI_USER}/SkyPanel-Raspi/bridges/bambu_bridge.py"
            sftp.put(str(ROOT / "SkyPanel-Raspi" / "bridges" / "bambu_bridge.py"), remote)
            sftp.close()
            _, o, e = p.exec_command(
                "sudo -n systemctl restart skypanel-bridge; sleep 3; "
                "systemctl is-active skypanel-bridge; "
                "journalctl -u skypanel-bridge -n 20 --no-pager | tail -20",
                timeout=90,
            )
            out = o.read().decode("utf-8", "replace")
            print(out.encode("ascii", "replace").decode("ascii"))
            p.close()
            return 0
        except Exception as exc:
            print("skip", host, exc)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
