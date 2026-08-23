"""Fetch SMTP password from VPS (for Gmail IMAP setup)."""
import json
import paramiko

client = paramiko.SSHClient()
client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
client.connect(
    "217.160.54.240", 22, "root", "0tVBsArHqgvvafn",
    timeout=40, allow_agent=False, look_for_keys=False,
)
sftp = client.open_sftp()
with sftp.open("/etc/a320-pedestal-shop-smtp.json", "r") as f:
    data = json.loads(f.read().decode("utf-8"))
sftp.close()
client.close()
print(data.get("SMTP_USER"))
print(data.get("SMTP_PASSWORD"))
