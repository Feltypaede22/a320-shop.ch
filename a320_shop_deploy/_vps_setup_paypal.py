"""PayPal Live/Sandbox auf VPS eintragen und Verbindung testen.

Usage:
  set PAYPAL_CLIENT_ID=...
  set PAYPAL_SECRET=...
  python _vps_setup_paypal.py

Optional:
  python _vps_setup_paypal.py --mode sandbox
  python _vps_setup_paypal.py --client-id ... --secret ...
"""
from __future__ import annotations

import argparse
import os
import sys

import paramiko

HOST = "217.160.54.240"
USER = "root"
PASSWORD = "0tVBsArHqgvvafn"
ENV_PATH = "/etc/a320-pedestal-shop.env"


def run(client, cmd, timeout=90):
    _, stdout, stderr = client.exec_command(cmd, timeout=timeout)
    code = stdout.channel.recv_exit_status()
    return code, stdout.read().decode("utf-8", "replace"), stderr.read().decode("utf-8", "replace")


def upsert_env_remote(client, key: str, value: str) -> None:
    py = f"""
from pathlib import Path
p = Path({ENV_PATH!r})
lines = p.read_text(encoding='utf-8').splitlines() if p.exists() else []
out = []
found = False
prefix = {key + '='!r}
for line in lines:
    if line.startswith(prefix):
        out.append(prefix + {value!r})
        found = True
    else:
        out.append(line)
if not found:
    out.append(prefix + {value!r})
p.write_text('\\n'.join(out).rstrip() + '\\n', encoding='utf-8')
print('ok', {key!r})
"""
    code, out, err = run(client, f"python3 - <<'PY'\n{py}\nPY")
    if code != 0 or "ok" not in out:
        raise RuntimeError(f"env update failed for {key}: {out} {err}")


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description="PayPal credentials on VPS")
    parser.add_argument("--client-id", default=os.environ.get("PAYPAL_CLIENT_ID", "").strip())
    parser.add_argument("--secret", default=os.environ.get("PAYPAL_SECRET", "").strip())
    parser.add_argument("--mode", default=os.environ.get("PAYPAL_MODE", "live").strip().lower())
    args = parser.parse_args()

    if not args.client_id or not args.secret:
        print("Fehlt: PAYPAL_CLIENT_ID und PAYPAL_SECRET (Umgebungsvariable oder --client-id / --secret)")
        return 1
    if args.mode not in ("live", "sandbox"):
        print("PAYPAL_MODE muss live oder sandbox sein")
        return 1

    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, 22, USER, PASSWORD, timeout=40, allow_agent=False, look_for_keys=False)

    upsert_env_remote(client, "PAYPAL_CLIENT_ID", args.client_id)
    upsert_env_remote(client, "PAYPAL_SECRET", args.secret)
    upsert_env_remote(client, "PAYPAL_MODE", args.mode)
    run(
        client,
        f"chown root:www-data {ENV_PATH} && chmod 640 {ENV_PATH}",
    )

    code, out, err = run(client, "systemctl restart a320-pedestal-shop && systemctl is-active a320-pedestal-shop")
    print("service:", out.strip() or err.strip())

    test = (
        "cd /var/www/a320-pedestal-shop && .venv/bin/python3 -c "
        "\"from payments import paypal_ready, _paypal_token, paypal_base; "
        "print('ready', paypal_ready()); print('base', paypal_base()); "
        "t=_paypal_token(); print('token_len', len(t))\""
    )
    code, out, err = run(client, test)
    print("test:", out.strip())
    if code != 0:
        print("ERROR:", err.strip()[:800])
        client.close()
        return 1

    _, keys, _ = run(
        client,
        "grep -c '^PAYPAL_CLIENT_ID=.' /etc/a320-pedestal-shop.env; "
        "grep -c '^PAYPAL_SECRET=.' /etc/a320-pedestal-shop.env",
    )
    print("key_counts", keys.replace("\n", " "))
    print("PayPal eingerichtet — Checkout und Retouren-Erstattung aktiv.")
    client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
