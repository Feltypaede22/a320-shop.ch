import paramiko

client = paramiko.SSHClient()
client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
client.connect(
    "217.160.54.240", 22, "root", "0tVBsArHqgvvafn",
    timeout=40, allow_agent=False, look_for_keys=False,
)
cmd = r"""
python3 -c "import imaplib; M=imaplib.IMAP4_SSL('imap.ionos.de',993); M.login('info@a320-shop.ch','SkyPanel-A320-2026!'); print('IMAP_OK', M.select('INBOX')); M.logout()"
"""
_, stdout, stderr = client.exec_command(cmd, timeout=40)
print(stdout.read().decode("utf-8", "replace"))
print(stderr.read().decode("utf-8", "replace")[:800])
client.close()
