"""Check PayPal configuration on VPS (no secrets printed)."""
from __future__ import annotations

import sys

import paramiko

HOST = "217.160.54.240"
USER = "root"
PASSWORD = "0tVBsArHqgvvafn"


def run(client, cmd, timeout=60):
    _, stdout, stderr = client.exec_command(cmd, timeout=timeout)
    code = stdout.channel.recv_exit_status()
    return code, stdout.read().decode("utf-8", "replace"), stderr.read().decode("utf-8", "replace")


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, 22, USER, PASSWORD, timeout=40, allow_agent=False, look_for_keys=False)

    _, out, _ = run(
        client,
        "grep -E '^(PAYPAL_|STRIPE_SECRET|SHOP_PUBLIC)' /etc/a320-pedestal-shop.env "
        "| sed -E 's/=(.+)$/=***/'",
    )
    print("ENV (masked):")
    print(out)

    _, out, err = run(
        client,
        "cd /var/www/a320-pedestal-shop && .venv/bin/python3 -c "
        "\"from payments import paypal_ready, paypal_base, _env; "
        "print('paypal_ready', paypal_ready()); "
        "print('mode', _env('PAYPAL_MODE','live')); "
        "print('base', paypal_base())\"",
    )
    print("READY:", out, err)

    code, out, err = run(
        client,
        "cd /var/www/a320-pedestal-shop && .venv/bin/python3 -c "
        "\"from payments import _paypal_token; print('token_ok', len(_paypal_token()))\"",
    )
    print("TOKEN:", code, out.strip(), err.strip()[:300])

    _, out, _ = run(
        client,
        "cd /var/www/a320-pedestal-shop && .venv/bin/python3 -c "
        "\"import sqlite3; c=sqlite3.connect('shop.db'); c.row_factory=sqlite3.Row; "
        "rows=c.execute(\\\"SELECT id, payment_provider, payment_status, "
        "substr(payment_capture,1,12) as cap FROM orders "
        "WHERE payment_provider='paypal' ORDER BY id DESC LIMIT 5\\\").fetchall(); "
        "print('recent_paypal_orders', len(rows)); "
        "[print(dict(r)) for r in rows]\"",
    )
    print("ORDERS:", out)

    client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
