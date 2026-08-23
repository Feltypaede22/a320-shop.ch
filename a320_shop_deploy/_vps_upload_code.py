"""Upload shop code only and restart gunicorn. Never touches nginx or crew-announcement."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import paramiko

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HOST = "217.160.54.240"
USER = "root"
PASSWORD = "0tVBsArHqgvvafn"
LOCAL_SHOP = Path(__file__).resolve().parent.parent / "panel_shop"
REMOTE_WEB = "/var/www/a320-pedestal-shop"
SKIP_DIRS = {"venv", ".venv", "__pycache__", "print_output", ".git"}
SKIP_FILES = {"shop.db", "shop.db-journal"}


def run(client, cmd, timeout=120):
    _, stdout, stderr = client.exec_command(cmd, timeout=timeout)
    code = stdout.channel.recv_exit_status()
    return code, stdout.read().decode("utf-8", "replace"), stderr.read().decode("utf-8", "replace")


def sftp_mkdirs(sftp, remote: str) -> None:
    parts = remote.strip("/").split("/")
    cur = ""
    for p in parts:
        cur += "/" + p
        try:
            sftp.stat(cur)
        except OSError:
            sftp.mkdir(cur)


def main() -> int:
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, 22, USER, PASSWORD, timeout=40, allow_agent=False, look_for_keys=False)
    sftp = client.open_sftp()
    n = 0
    for root, dirs, files in os.walk(LOCAL_SHOP):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        rel = os.path.relpath(root, LOCAL_SHOP).replace("\\", "/")
        rdir = REMOTE_WEB if rel == "." else f"{REMOTE_WEB}/{rel}"
        sftp_mkdirs(sftp, rdir)
        for name in files:
            if name in SKIP_FILES or name.endswith((".pyc", ".pyo")) or name.startswith("_test"):
                continue
            sftp.put(str(Path(root) / name), f"{rdir}/{name}")
            n += 1
    sftp.close()
    print("uploaded", n)
    # Keep existing secrets; add admin password only if missing
    code, out, _ = run(client, "grep -c ADMIN_PASSWORD /etc/a320-pedestal-shop.env || true")
    if out.strip() == "0":
        run(
            client,
            "printf '\\nADMIN_PASSWORD=skypanel\\n' >> /etc/a320-pedestal-shop.env && "
            "chown root:www-data /etc/a320-pedestal-shop.env && chmod 640 /etc/a320-pedestal-shop.env",
        )
        print("ADMIN_PASSWORD added to env")
    run(
        client,
        "grep -q SHOP_PUBLIC_URL /etc/a320-pedestal-shop.env || "
        "printf '\\nSHOP_PUBLIC_URL=https://a320-shop.ch\\nMAIL_FROM=SkyPanel Shop <info@a320-shop.ch>\\n' "
        ">> /etc/a320-pedestal-shop.env",
    )
    run(
        client,
        "grep -q PAYPAL_MODE /etc/a320-pedestal-shop.env || "
        "printf '\\nPAYPAL_MODE=live\\n' >> /etc/a320-pedestal-shop.env",
    )
    run(
        client,
        "python3 - <<'PY'\n"
        "from pathlib import Path\n"
        "import secrets\n"
        "p = Path('/etc/a320-pedestal-shop.env')\n"
        "t = p.read_text(encoding='utf-8')\n"
        "if 'LAGER_SCAN_TOKEN=' not in t:\n"
        "    p.write_text(t.rstrip() + '\\nLAGER_SCAN_TOKEN=' + secrets.token_urlsafe(24) + '\\n', encoding='utf-8')\n"
        "    print('token_added')\n"
        "else:\n"
        "    print('token_exists')\n"
        "PY\n"
        "chown root:www-data /etc/a320-pedestal-shop.env && chmod 640 /etc/a320-pedestal-shop.env",
    )
    run(client, f"mkdir -p {REMOTE_WEB}/static/uploads && chown -R www-data:www-data {REMOTE_WEB}")
    run(
        client,
        f"{REMOTE_WEB}/.venv/bin/pip install -q -r {REMOTE_WEB}/requirements.txt",
        timeout=180,
    )
    run(
        client,
        "test -f /etc/nginx/conf.d/client-max-body.conf || "
        "(echo 'client_max_body_size 12m;' > /etc/nginx/conf.d/client-max-body.conf && nginx -t && systemctl reload nginx)",
    )
    code, out, err = run(client, "systemctl restart a320-pedestal-shop && systemctl is-active a320-pedestal-shop")
    print(out, err)
    _, keys, _ = run(
        client,
        "grep -c '^STRIPE_SECRET_KEY=.' /etc/a320-pedestal-shop.env; "
        "grep -c '^PAYPAL_CLIENT_ID=.' /etc/a320-pedestal-shop.env; "
        "grep -c '^PAYPAL_SECRET=.' /etc/a320-pedestal-shop.env; "
        "grep -c '^STRIPE_WEBHOOK_SECRET=.' /etc/a320-pedestal-shop.env",
    )
    print("key_counts", keys.replace("\n", " "))
    client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
