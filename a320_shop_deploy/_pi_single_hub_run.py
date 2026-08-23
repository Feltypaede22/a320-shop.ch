import paramiko
import time
from pathlib import Path

key = paramiko.Ed25519Key.from_private_key_file(str(Path.home() / ".ssh/id_ed25519"))
c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect("192.168.1.116", 22, "feltypaede", pkey=key, timeout=15, allow_agent=False, look_for_keys=False)

script = """#!/bin/bash
set -e
echo BEFORE
pgrep -af skypanel_hub || true
systemctl stop skypanel-bridge || true
pkill -f skypanel_hub.py || true
sleep 2
rm -f ~/.config/SkyPanelLager/skypanel_hub.lock
systemctl start skypanel-bridge
sleep 4
echo AFTER
pgrep -af skypanel_hub || true
echo COUNT $(pgrep -fc skypanel_hub || echo 0)
systemctl is-active skypanel-bridge
"""
sftp = c.open_sftp()
with sftp.file("/tmp/fix_hub.sh", "w") as fh:
    fh.write(script)
sftp.close()
_, o, e = c.exec_command("chmod +x /tmp/fix_hub.sh && bash /tmp/fix_hub.sh", timeout=90)
print((o.read() + e.read()).decode("utf-8", "replace"))
c.close()
