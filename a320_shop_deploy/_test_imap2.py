import paramiko
import json
import re

client = paramiko.SSHClient()
client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
client.connect(
    "217.160.54.240", 22, "root", "0tVBsArHqgvvafn",
    timeout=40, allow_agent=False, look_for_keys=False,
)
sftp = client.open_sftp()
for path in ["/etc/a320-pedestal-shop-smtp.json", "/etc/a320-pedestal-shop.env"]:
    try:
        with sftp.open(path, "r") as f:
            text = f.read().decode("utf-8", "replace")
        print("===", path)
        # redact full dump, show keys only for env
        if path.endswith(".json"):
            data = json.loads(text)
            print({k: ("***" if "PASS" in k.upper() or "PASSWORD" in k.upper() else v) for k, v in data.items()})
            pw = data.get("SMTP_PASSWORD") or data.get("password")
            user = data.get("SMTP_USER") or data.get("user")
            print("user", user)
            if pw:
                open("/tmp_check", "w").write("")  # noop
                globals()["PW"] = pw
                globals()["USER"] = user
        else:
            for line in text.splitlines():
                if any(x in line for x in ("SMTP_", "MAIL_")):
                    if "PASSWORD" in line or "PASS" in line:
                        print(line.split("=")[0] + "=***")
                    else:
                        print(line)
    except Exception as e:
        print(path, e)
sftp.close()

# try login with smtp password from json
_, stdout, stderr = client.exec_command(
    "python3 -c \"import json; d=json.load(open('/etc/a320-pedestal-shop-smtp.json')); "
    "import imaplib; M=imaplib.IMAP4_SSL('imap.ionos.de',993); "
    "M.login(d.get('SMTP_USER') or d.get('user'), d.get('SMTP_PASSWORD') or d.get('password')); "
    "print('IMAP_OK', M.select('INBOX')); M.logout()\"",
    timeout=40,
)
print(stdout.read().decode())
print(stderr.read().decode()[:800])
client.close()
