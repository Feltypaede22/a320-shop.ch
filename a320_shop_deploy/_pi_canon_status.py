"""Quick Canon/CUPS status on Pi."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import paramiko

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HOSTS = [h.strip() for h in os.environ.get("PI_HOSTS", "192.168.1.116,192.168.1.119").split(",") if h.strip()]
USER = os.environ.get("PI_USER", "feltypaede")
KEY = Path.home() / ".ssh" / "id_ed25519"


def main() -> int:
    key = paramiko.Ed25519Key.from_private_key_file(str(KEY))
    for host in HOSTS:
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            client.connect(host, username=USER, pkey=key, timeout=12, allow_agent=False, look_for_keys=False)
        except Exception as exc:
            print(f"{host}: unreachable ({exc})")
            continue
        cmd = (
            "systemctl is-active skypanel-bridge; "
            "pgrep -af skypanel_hub | head -2; "
            "lpstat -a 2>/dev/null || echo 'no lpstat'; "
            "grep -i 'Canon' ~/.config/SkyPanelLager/hub.log 2>/dev/null | tail -8 || echo 'no canon log'; "
            "cat ~/.config/SkyPanelLager/brother_print_bridge.json 2>/dev/null || echo 'no canon cfg'"
        )
        _, stdout, _ = client.exec_command(cmd, timeout=30)
        print(f"=== {host} ===")
        print(stdout.read().decode("utf-8", errors="replace"))
        client.close()
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
