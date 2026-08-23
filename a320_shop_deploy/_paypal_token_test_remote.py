import urllib.error
import urllib.request
import urllib.parse
import json
import base64
import os
from pathlib import Path

for raw in Path("/etc/a320-pedestal-shop.env").read_text(encoding="utf-8").splitlines():
    line = raw.strip()
    if not line or line.startswith("#") or "=" not in line:
        continue
    k, v = line.split("=", 1)
    os.environ[k.strip()] = v.strip().strip('"').strip("'")

cid = os.environ.get("PAYPAL_CLIENT_ID", "")
sec = os.environ.get("PAYPAL_SECRET", "")
raw = f"{cid}:{sec}".encode("utf-8")
basic = base64.b64encode(raw).decode("ascii")
data = urllib.parse.urlencode({"grant_type": "client_credentials"}).encode("utf-8")

for label, url in (
    ("live", "https://api-m.paypal.com/v1/oauth2/token"),
    ("sandbox", "https://api-m.sandbox.paypal.com/v1/oauth2/token"),
):
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={
            "Authorization": f"Basic {basic}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            print(label, "token_ok", len(body.get("access_token", "")))
    except urllib.error.HTTPError as exc:
        err = exc.read().decode("utf-8", "replace")
        print(label, "http_error", exc.code, err[:200])
