"""Ensure exactly one skypanel_hub on Pi."""
from __future__ import annotations

import sys
import time
from pathlib import Path

import paramiko

PI = "192.168.1.116"
USER = "feltypaede"


def main() -> int:
    key = paramiko.Ed25519Key.from_private_key_file(str(Path.home() / ".ssh/id_ed25519"))
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(PI, 22, USER, pkey=key, timeout=15, allow_agent=False, look_for_keys=False)

    script = r"""
set -e
echo BEFORE:
pgrep -af skypanel_hub || true
systemctl stop skypanel-bridge 2>/dev/null || true
pkill -f skypanel_hub.py || true
sleep 2
rm -f ~/.config/SkyPanelLager/skypanel_hub.lock
systemctl start skypanel-bridge
sleep 4
echo AFTER:
pgrep -af skypanel_hub || true
echo COUNT: $(pgrep -fc skypanel_hub || echo 0)
systemctl is-active skypanel-bridge
"""
    _, o, e = c.exec_command(f"bash -lc {script!r}", timeout=90)
    out = (o.read() + e.read()).decode("utf-8", "replace")
    print(out)
    c.close()
    return 0 if "COUNT: 1" in out or "\n1\n" in out.split("COUNT:")[-1][:5] else 1


if __name__ == "__main__":
    raise SystemExit(main())
