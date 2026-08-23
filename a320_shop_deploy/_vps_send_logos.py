"""Send SkyPanel logo PDF to Patrick via shop SMTP on VPS."""
from __future__ import annotations

import sys
from pathlib import Path

import paramiko

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HOST = "217.160.54.240"
USER = "root"
PASSWORD = "0tVBsArHqgvvafn"
LOCAL_PDF = Path(r"C:\Users\skytycoon\Desktop\Test ordner\a320_shop_deploy\SkyPanel-Logos.pdf")
REMOTE_PDF = "/tmp/SkyPanel-Logos.pdf"

REMOTE = r"""
cd /var/www/a320-pedestal-shop
.venv/bin/python - <<'PY'
from email.message import EmailMessage
from pathlib import Path
from mailer import _deliver_message, _env

pdf = Path("/tmp/SkyPanel-Logos.pdf").read_bytes()
to_addr = "schmid.patrick1993@gmail.com"
msg = EmailMessage()
msg["From"] = _env("MAIL_FROM", "SkyPanel Shop <info@a320-shop.ch>")
msg["To"] = to_addr
msg["Subject"] = "SkyPanel Shop — 3 Logo-Vorschläge (PDF)"
msg["Reply-To"] = _env("MAIL_REPLY_TO", "info@a320-shop.ch")
msg.set_content(
    "Hallo Patrick,\n\n"
    "im Anhang findest du 3 Logo-Vorschläge für den SkyPanel / a320-shop.ch Shop:\n\n"
    "1) Wordmark SkyPanel + A320 Pedestal\n"
    "2) Emblem a320-shop.ch (rund)\n"
    "3) Horizontal SKYPANEL STORE\n\n"
    "Sag mir welche Variante (oder Mischung) du willst — dann baue ich sie als Shop-Logo/Favicon ein.\n\n"
    "Gruss\nSkyPanel Shop\n"
)
msg.add_attachment(
    pdf,
    maintype="application",
    subtype="pdf",
    filename="SkyPanel-Logos.pdf",
)
how = _deliver_message(msg)
print("mail", how, "to", to_addr, "bytes", len(pdf))
PY
"""


def main() -> int:
    if not LOCAL_PDF.is_file():
        print("missing", LOCAL_PDF)
        return 1
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, 22, USER, PASSWORD, timeout=40, allow_agent=False, look_for_keys=False)
    sftp = client.open_sftp()
    sftp.put(str(LOCAL_PDF), REMOTE_PDF)
    sftp.close()
    _, stdout, stderr = client.exec_command(REMOTE, timeout=60)
    code = stdout.channel.recv_exit_status()
    print(stdout.read().decode("utf-8", "replace"))
    err = stderr.read().decode("utf-8", "replace")
    if err.strip():
        print("ERR", err[-2000:])
    client.close()
    return code


if __name__ == "__main__":
    raise SystemExit(main())
