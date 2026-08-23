"""Test PayPal token on VPS — prints HTTP error only, no secrets."""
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

    test_py = r"""
import urllib.error, urllib.request, urllib.parse, json, base64, os
from pathlib import Path
for raw in Path('/etc/a320-pedestal-shop.env').read_text(encoding='utf-8').splitlines():
    line = raw.strip()
    if not line or line.startswith('#') or '=' not in line: continue
    k,v = line.split('=',1); os.environ[k.strip()] = v.strip().strip('"').strip("'")
cid = os.environ.get('PAYPAL_CLIENT_ID','')
sec = os.environ.get('PAYPAL_SECRET','')
print('client_id_len', len(cid))
print('secret_len', len(sec))
print('client_id_prefix', cid[:8] + '...' + cid[-6:] if len(cid)>14 else cid)
raw = f"{cid}:{sec}".encode('utf-8')
basic = base64.b64encode(raw).decode('ascii')
data = urllib.parse.urlencode({'grant_type':'client_credentials'}).encode('utf-8')
req = urllib.request.Request('https://api-m.paypal.com/v1/oauth2/token', data=data, method='POST',
    headers={'Authorization': f'Basic {basic}', 'Content-Type': 'application/x-www-form-urlencoded'})
try:
    with urllib.request.urlopen(req, timeout=25) as resp:
        body = json.loads(resp.read().decode('utf-8'))
        print('token_ok', len(body.get('access_token','')))
except urllib.error.HTTPError as exc:
    err = exc.read().decode('utf-8', 'replace')
    print('http_error', exc.code)
    print('body', err[:600])
"""
    code, out, err = run(
        client,
        f"cd /var/www/a320-pedestal-shop && .venv/bin/python3 -c {test_py!r}",
    )
    print(out)
    if err.strip():
        print("stderr", err[:400])
    client.close()
    return code


if __name__ == "__main__":
    raise SystemExit(main())
