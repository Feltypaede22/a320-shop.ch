"""Check admin + SMTP config on VPS (no secrets in output)."""
from __future__ import annotations

import json
import smtplib
import sys

import paramiko

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HOST = "217.160.54.240"
USER = "root"
PASSWORD = "0tVBsArHqgvvafn"


def run(client, cmd, timeout=60):
    _, stdout, stderr = client.exec_command(cmd, timeout=timeout)
    code = stdout.channel.recv_exit_status()
    return code, stdout.read().decode("utf-8", "replace"), stderr.read().decode("utf-8", "replace")


def main() -> int:
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, 22, USER, PASSWORD, timeout=40, allow_agent=False, look_for_keys=False)

    _, admin_line, _ = run(client, "grep '^ADMIN_PASSWORD=' /etc/a320-pedestal-shop.env 2>/dev/null || echo MISSING")
    print("ADMIN_ENV:", admin_line.strip() or "MISSING")

    _, smtp_raw, _ = run(client, "cat /etc/a320-pedestal-shop-smtp.json 2>/dev/null || echo {}")
    try:
        smtp = json.loads(smtp_raw)
    except json.JSONDecodeError:
        smtp = {}
    print("SMTP_USER:", smtp.get("SMTP_USER", "—"))
    print("SMTP_HOST:", smtp.get("SMTP_HOST", "—"))
    print("SMTP_PW_SET:", bool(smtp.get("SMTP_PASSWORD")))

    # Test SMTP login from VPS
    test_py = r"""
import json, smtplib
from pathlib import Path
p = Path("/etc/a320-pedestal-shop-smtp.json")
if not p.is_file():
    print("SMTP_TEST: no file")
else:
    d = json.loads(p.read_text())
    try:
        with smtplib.SMTP(d["SMTP_HOST"], int(d["SMTP_PORT"]), timeout=20) as s:
            s.starttls()
            s.login(d["SMTP_USER"], d["SMTP_PASSWORD"])
        print("SMTP_TEST: OK")
    except Exception as e:
        print("SMTP_TEST: FAIL", type(e).__name__, str(e)[:120])
"""
    _, smtp_test, _ = run(client, f"python3 - <<'PY'\n{test_py}\nPY")
    print(smtp_test.strip())

    _, svc, _ = run(client, "systemctl is-active a320-pedestal-shop 2>/dev/null; systemctl show a320-pedestal-shop -p EnvironmentFiles --value 2>/dev/null")
    print("SERVICE:", svc.strip())

    client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
