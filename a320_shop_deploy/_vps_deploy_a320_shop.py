"""
Deploy A320 Pedestal Shop to IONOS VPS as a NEW site.
Never deletes /var/www/crew-announcement or existing nginx/php files.
"""
from __future__ import annotations

import os
import secrets
import sys
from pathlib import Path

import paramiko

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HOST = "217.160.54.240"
USER = "root"
PASSWORD = "0tVBsArHqgvvafn"

LOCAL_SHOP = Path(r"C:\Users\skytycoon\Desktop\Test ordner\panel_shop")
REMOTE_WEB = "/var/www/a320-pedestal-shop"
DOMAIN = "a320-shop.ch"
GUNICORN_PORT = "8017"
SKIP_NAMES = {
    "venv",
    "__pycache__",
    "print_output",
    ".git",
    "shop.db",
    "shop.db-journal",
}


def run(client: paramiko.SSHClient, cmd: str, timeout: int = 300) -> tuple[int, str, str]:
    _, stdout, stderr = client.exec_command(cmd, timeout=timeout)
    code = stdout.channel.recv_exit_status()
    out = stdout.read().decode("utf-8", "replace")
    err = stderr.read().decode("utf-8", "replace")
    return code, out, err


def sftp_mkdirs(sftp: paramiko.SFTPClient, remote: str) -> None:
    parts = remote.strip("/").split("/")
    cur = ""
    for p in parts:
        cur += "/" + p
        try:
            sftp.stat(cur)
        except OSError:
            sftp.mkdir(cur)


def upload_tree(sftp: paramiko.SFTPClient, local: Path, remote: str) -> int:
    count = 0
    for root, dirs, files in os.walk(local):
        dirs[:] = [d for d in dirs if d not in SKIP_NAMES]
        rel = os.path.relpath(root, local).replace("\\", "/")
        rdir = remote if rel == "." else f"{remote}/{rel}"
        sftp_mkdirs(sftp, rdir)
        for name in files:
            if name.endswith((".pyc", ".pyo")) or name in SKIP_NAMES:
                continue
            if name.startswith("_test"):
                continue
            lp = Path(root) / name
            rp = f"{rdir}/{name}"
            sftp.put(str(lp), rp)
            count += 1
    return count


NGINX = f"""server {{
    listen 80;
    listen [::]:80;
    server_name {DOMAIN} www.{DOMAIN};

    client_max_body_size 12m;

    location / {{
        proxy_pass http://127.0.0.1:{GUNICORN_PORT};
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }}
}}
"""

SYSTEMD = f"""[Unit]
Description=A320 Pedestal Shop (Flask)
After=network.target

[Service]
User=www-data
Group=www-data
WorkingDirectory={REMOTE_WEB}
EnvironmentFile=/etc/a320-pedestal-shop.env
ExecStart={REMOTE_WEB}/.venv/bin/gunicorn --workers 2 --bind 127.0.0.1:{GUNICORN_PORT} wsgi:application
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
"""


def main() -> int:
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    print("Connecting to VPS...")
    client.connect(HOST, 22, USER, PASSWORD, timeout=45, allow_agent=False, look_for_keys=False)

    code, out, _ = run(client, f"test -d /var/www/crew-announcement && echo CREW_OK")
    print(out.strip())
    if "CREW_OK" not in out:
        print("Abort: crew-announcement missing, refusing to continue.")
        return 1

    run(client, f"mkdir -p {REMOTE_WEB}/print_output")
    sftp = client.open_sftp()
    n = upload_tree(sftp, LOCAL_SHOP, REMOTE_WEB)
    print(f"Uploaded {n} files to {REMOTE_WEB} (crew-announcement untouched)")

    # env file only if missing
    try:
        sftp.stat("/etc/a320-pedestal-shop.env")
        print("Keeping existing /etc/a320-pedestal-shop.env")
    except OSError:
        secret = secrets.token_hex(32)
        with sftp.file("/etc/a320-pedestal-shop.env", "w") as f:
            f.write(f"SHOP_SECRET_KEY={secret}\n")
        print("Created /etc/a320-pedestal-shop.env")

    with sftp.file("/etc/nginx/sites-available/a320-pedestal-shop", "w") as f:
        f.write(NGINX)
    with sftp.file("/etc/systemd/system/a320-pedestal-shop.service", "w") as f:
        f.write(SYSTEMD)
    sftp.close()

    cmds = [
        f"test -x {REMOTE_WEB}/.venv/bin/python || python3 -m venv {REMOTE_WEB}/.venv",
        f"{REMOTE_WEB}/.venv/bin/pip install -U pip wheel",
        f"{REMOTE_WEB}/.venv/bin/pip install -r {REMOTE_WEB}/requirements.txt",
        f"chown -R www-data:www-data {REMOTE_WEB}",
        "chmod 640 /etc/a320-pedestal-shop.env",
        "chown root:www-data /etc/a320-pedestal-shop.env",
        f"test -x {REMOTE_WEB}/.venv/bin/python || python3 -m venv {REMOTE_WEB}/.venv",
        f"{REMOTE_WEB}/.venv/bin/pip install -U pip wheel",
        f"{REMOTE_WEB}/.venv/bin/pip install -r {REMOTE_WEB}/requirements.txt",
        "ln -sfn /etc/nginx/sites-available/a320-pedestal-shop /etc/nginx/sites-enabled/a320-pedestal-shop",
        "nginx -t",
        "systemctl daemon-reload",
        "systemctl enable --now a320-pedestal-shop",
        "systemctl restart a320-pedestal-shop",
        "systemctl reload nginx",
        "systemctl is-active a320-pedestal-shop",
        f"curl -sI -H 'Host: {DOMAIN}' http://127.0.0.1/ | head -15",
        "ls -la /var/www",
        "ls /etc/nginx/sites-enabled",
    ]
    for cmd in cmds:
        print(">>>", cmd[:90])
        code, out, err = run(client, cmd, timeout=180)
        if out.strip():
            print(out[-1500:])
        if err.strip():
            print(err[-800:])
        if code != 0 and "pip" not in cmd:
            print("exit", code)

    client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
