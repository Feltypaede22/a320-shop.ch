"""Deploy Software-Downloads feature to a320-shop.ch."""
import paramiko
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HOST = "217.160.54.240"
REMOTE = "/var/www/a320-pedestal-shop"
LOCAL = Path(r"C:\Users\skytycoon\Desktop\Test ordner\panel_shop")
FILES = [
    "customer_downloads.py",
    "app.py",
    "i18n.py",
    "templates/konto_downloads.html",
    "templates/admin_downloads.html",
    "templates/_shop_nav.html",
    "templates/admin_base.html",
    "templates/konto_dashboard.html",
]

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(HOST, 22, "root", "0tVBsArHqgvvafn", timeout=40, allow_agent=False, look_for_keys=False)
s = c.open_sftp()
for rel in FILES:
    local = LOCAL / rel.replace("/", "\\")
    remote = f"{REMOTE}/{rel}"
    parent = str(Path(remote).parent).replace("\\", "/")
    parts = parent.strip("/").split("/")
    cur = ""
    for p in parts:
        cur += "/" + p
        try:
            s.stat(cur)
        except OSError:
            s.mkdir(cur)
    s.put(str(local), remote)
    print("upload", rel)
s.close()

cmd = """
set -e
chown -R www-data:www-data /var/www/a320-pedestal-shop/customer_downloads.py \
  /var/www/a320-pedestal-shop/app.py \
  /var/www/a320-pedestal-shop/i18n.py \
  /var/www/a320-pedestal-shop/templates/konto_downloads.html \
  /var/www/a320-pedestal-shop/templates/admin_downloads.html \
  /var/www/a320-pedestal-shop/templates/_shop_nav.html \
  /var/www/a320-pedestal-shop/templates/admin_base.html \
  /var/www/a320-pedestal-shop/templates/konto_dashboard.html
mkdir -p /var/www/a320-pedestal-shop/data/software
chown -R www-data:www-data /var/www/a320-pedestal-shop/data
chmod 750 /var/www/a320-pedestal-shop/data/software
echo 'client_max_body_size 260m;' > /etc/nginx/conf.d/client-max-body.conf
nginx -t && systemctl reload nginx
systemctl restart a320-pedestal-shop
sleep 2
systemctl is-active a320-pedestal-shop
cd /var/www/a320-pedestal-shop && PYTHONPATH=/var/www/a320-pedestal-shop .venv/bin/python - <<'PY'
from app import app, init_db
init_db()
rules = [r.rule for r in app.url_map.iter_rules() if 'download' in r.rule]
print('routes', rules)
PY
curl -sS -o /dev/null -w 'admin_downloads_http=%{http_code}\\n' -L https://a320-shop.ch/admin/downloads
curl -sS -o /dev/null -w 'konto_downloads_http=%{http_code}\\n' -L https://a320-shop.ch/konto/downloads
"""
_, o, e = c.exec_command(cmd, timeout=120)
out = o.read().decode("utf-8", "replace")
err = e.read().decode("utf-8", "replace")
print(out)
if err.strip():
    print("ERR", err[:2000])
c.close()
print("done")
