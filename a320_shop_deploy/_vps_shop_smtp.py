"""Point shop SMTP at info@a320-shop.ch and send a test mail. Secrets stay on VPS."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import paramiko

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HOST = "217.160.54.240"
USER = "root"
PASSWORD = "0tVBsArHqgvvafn"
LOCAL_MAILER = Path(r"C:\Users\skytycoon\Desktop\Test ordner\panel_shop\mailer.py")
SMTP = {
    "SMTP_HOST": "smtp.ionos.de",
    "SMTP_PORT": "587",
    "SMTP_USER": "info@a320-shop.ch",
    "SMTP_PASSWORD": "SkyPanelA320Shop2026!",
    "MAIL_FROM": "SkyPanel Shop <info@a320-shop.ch>",
    "MAIL_REPLY_TO": "info@a320-shop.ch",
}


def run(client, cmd, timeout=120):
    _, stdout, stderr = client.exec_command(cmd, timeout=timeout)
    code = stdout.channel.recv_exit_status()
    return code, stdout.read().decode("utf-8", "replace"), stderr.read().decode("utf-8", "replace")


def main() -> int:
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, 22, USER, PASSWORD, timeout=40, allow_agent=False, look_for_keys=False)
    sftp = client.open_sftp()
    with sftp.file("/etc/a320-pedestal-shop-smtp.json", "w") as fh:
        fh.write(json.dumps(SMTP, indent=2) + "\n")
    sftp.chmod("/etc/a320-pedestal-shop-smtp.json", 0o640)
    sftp.put(str(LOCAL_MAILER), "/var/www/a320-pedestal-shop/mailer.py")
    sftp.close()
    run(client, "chown root:www-data /etc/a320-pedestal-shop-smtp.json")
    run(
        client,
        r"sed -i 's#MAIL_FROM=.*#MAIL_FROM=SkyPanel Shop <info@a320-shop.ch>#' /etc/a320-pedestal-shop.env; "
        r"grep -q '^MAIL_FROM=' /etc/a320-pedestal-shop.env || "
        r"printf '\nMAIL_FROM=SkyPanel Shop <info@a320-shop.ch>\n' >> /etc/a320-pedestal-shop.env; "
        r"grep -q '^MAIL_REPLY_TO=' /etc/a320-pedestal-shop.env || "
        r"printf 'MAIL_REPLY_TO=info@a320-shop.ch\n' >> /etc/a320-pedestal-shop.env",
    )
    code, out, err = run(client, "systemctl restart a320-pedestal-shop && systemctl is-active a320-pedestal-shop")
    print("service", out.strip(), err.strip(), "code", code)
    _, keys, _ = run(client, "python3 - <<'PY'\nimport json\nfrom pathlib import Path\nd=json.loads(Path('/etc/a320-pedestal-shop-smtp.json').read_text())\nprint('user', d.get('SMTP_USER'))\nprint('from', d.get('MAIL_FROM'))\nprint('host', d.get('SMTP_HOST'), d.get('SMTP_PORT'))\nPY")
    print(keys)
    _, envf, _ = run(client, "grep -E 'MAIL_FROM|MAIL_REPLY' /etc/a320-pedestal-shop.env || true")
    print("env", envf)
    test = r"""python3 - <<'PY'
import json, smtplib
from email.message import EmailMessage
from pathlib import Path
d = json.loads(Path('/etc/a320-pedestal-shop-smtp.json').read_text())
msg = EmailMessage()
msg['From'] = d['MAIL_FROM']
msg['To'] = 'schmid.patrick1993@gmail.com'
msg['Subject'] = 'SkyPanel Shop – Test von info@a320-shop.ch'
msg.set_content('Hallo Patrick,\n\ndas ist ein Test von der neuen Shop-Adresse info@a320-shop.ch.\nAbsendername: SkyPanel Shop\n\nGruss\nSkyPanel Shop\n')
with smtplib.SMTP(d['SMTP_HOST'], int(d['SMTP_PORT']), timeout=25) as smtp:
    smtp.starttls()
    smtp.login(d['SMTP_USER'], d['SMTP_PASSWORD'])
    smtp.send_message(msg)
print('smtp_ok')
PY"""
    code, out, err = run(client, test, timeout=40)
    print("test", code, out, err)
    client.close()
    return 0 if code == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
