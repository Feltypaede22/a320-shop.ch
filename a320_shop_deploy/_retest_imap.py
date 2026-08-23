"""Retest IMAP/SMTP after IONOS mailbox password reset."""
from __future__ import annotations

import sys
import time

import paramiko

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

REMOTE = r"""
import json, imaplib, smtplib, ssl
from pathlib import Path
d = json.loads(Path("/etc/a320-pedestal-shop-smtp.json").read_text())
user, pw = d["SMTP_USER"], d["SMTP_PASSWORD"]
print("USER", user)
print("PW_MATCH_EXPECTED", pw == "SkyPanelA320Shop2026!")
try:
    M = imaplib.IMAP4_SSL("imap.ionos.de", 993, timeout=25)
    M.login(user, pw)
    typ, data = M.select("INBOX")
    n = data[0].decode() if data and data[0] else "?"
    print("IMAP_OK INBOX", n)
    M.logout()
except Exception as e:
    print("IMAP_FAIL", type(e).__name__, str(e)[:200])
try:
    s = smtplib.SMTP("smtp.ionos.de", 587, timeout=25)
    s.starttls()
    s.login(user, pw)
    s.quit()
    print("SMTP_587_OK")
except Exception as e:
    print("SMTP_587_FAIL", type(e).__name__, str(e)[:200])
try:
    ctx = ssl.create_default_context()
    s = smtplib.SMTP_SSL("smtp.ionos.de", 465, timeout=25, context=ctx)
    s.login(user, pw)
    s.quit()
    print("SMTP_465_OK")
except Exception as e:
    print("SMTP_465_FAIL", type(e).__name__, str(e)[:200])
"""


def main() -> int:
    print("waiting 20s for IONOS password to activate...")
    time.sleep(20)
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(
        "217.160.54.240", 22, "root", "0tVBsArHqgvvafn",
        timeout=40, allow_agent=False, look_for_keys=False,
    )
    stdin, stdout, stderr = client.exec_command("python3 -", timeout=80)
    stdin.write(REMOTE)
    stdin.channel.shutdown_write()
    print(stdout.read().decode("utf-8", "replace"))
    err = stderr.read().decode("utf-8", "replace")
    if err.strip():
        print("STDERR", err[:600])
    client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
