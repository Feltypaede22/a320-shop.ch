import paramiko
from pathlib import Path

key = paramiko.Ed25519Key.from_private_key_file(str(Path.home() / ".ssh/id_ed25519"))
c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect("192.168.1.116", 22, "feltypaede", pkey=key, timeout=15, allow_agent=False, look_for_keys=False)
_, o, _ = c.exec_command(
    "pgrep -af skypanel_hub; echo ---; systemctl is-active skypanel-bridge skypanel-station",
    timeout=20,
)
print(o.read().decode("utf-8", "replace"))
c.close()
