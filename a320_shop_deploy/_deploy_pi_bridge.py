"""Deploy SkyPanel-Raspi auf Pi und starte genau eine Bridge."""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import paramiko

ROOT = Path(__file__).resolve().parents[1] / "SkyPanel-Raspi"
PI_HOSTS = [
    h.strip()
    for h in os.environ.get(
        "PI_HOSTS", "192.168.1.118,192.168.1.199,192.168.1.238"
    ).split(",")
    if h.strip()
]
PI_USER = os.environ.get("PI_USER", "feltypaede")
PI_DIR = os.environ.get("PI_DIR", "~/SkyPanel-Raspi")
KEY_PATH = Path.home() / ".ssh" / "id_ed25519"

UPLOAD = (
    "bridges",
    "station",
    "scripts",
    "secrets",
    "install.sh",
    "requirements.txt",
    "config.json",
    "config.example.json",
)


def connect() -> tuple[paramiko.SSHClient, str]:
    key = paramiko.Ed25519Key.from_private_key_file(str(KEY_PATH))
    last_err = ""
    for host in PI_HOSTS:
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            client.connect(
                host,
                username=PI_USER,
                pkey=key,
                timeout=12,
                allow_agent=False,
                look_for_keys=False,
            )
            print(f"SSH OK: {PI_USER}@{host}")
            return client, host
        except Exception as exc:
            last_err = f"{host}: {exc}"
            print(f"  skip {host} — {exc}")
    raise RuntimeError(f"Kein Pi erreichbar ({last_err})")


def run(client: paramiko.SSHClient, cmd: str, sudo: bool = False) -> str:
    if sudo:
        cmd = f"sudo -n bash -lc {repr(cmd)}"
    print(f"  $ {cmd[:120]}")
    _, stdout, stderr = client.exec_command(cmd, timeout=180)
    out = stdout.read().decode("utf-8", "replace")
    err = stderr.read().decode("utf-8", "replace")
    code = stdout.channel.recv_exit_status()
    if out.strip():
        print(out.rstrip())
    if err.strip() and code != 0:
        print(err.rstrip())
    if code != 0:
        raise RuntimeError(f"exit {code}: {cmd}")
    return out


def sftp_put_dir(sftp: paramiko.SFTPClient, local: Path, remote: str) -> None:
    try:
        sftp.stat(remote)
    except OSError:
        sftp.mkdir(remote)
    for item in sorted(local.iterdir()):
        if item.name.startswith(".") or item.name == "__pycache__":
            continue
        rpath = f"{remote}/{item.name}"
        if item.is_dir():
            sftp_put_dir(sftp, item, rpath)
        else:
            sftp.put(str(item), rpath)


def main() -> int:
    if not ROOT.is_dir():
        print(f"Fehlt: {ROOT}")
        return 1
    client, host = connect()
    remote = PI_DIR.replace("~", f"/home/{PI_USER}")
    sftp = client.open_sftp()
    run(client, f'mkdir -p "{remote}"')
    for rel in UPLOAD:
        local = ROOT / rel
        if not local.exists():
            print(f"skip {rel}")
            continue
        remote_path = f"{remote}/{rel}"
        if local.is_dir():
            sftp_put_dir(sftp, local, remote_path)
        else:
            sftp.put(str(local), remote_path)
        print(f"ok {rel}")
    sftp.close()

    run(client, f'chmod +x "{remote}/install.sh" "{remote}/scripts/"*.sh')
    run(
        client,
        f'find "{remote}/scripts" -name "*.sh" -exec sed -i "s/\\r$//" {{}} \\;',
    )
    run(
        client,
        f'cd "{remote}" && ./scripts/ensure_bridge.sh',
        sudo=True,
    )
    time.sleep(3)
    run(
        client,
        "systemctl is-active skypanel-bridge skypanel-station; "
        "pgrep -fc skypanel_hub || echo 0; "
        f"curl -s http://127.0.0.1:8080/api/status | head -c 200 || true",
    )
    client.close()
    print(f"Fertig — Pi {host}, Bridge via systemd.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"FEHLER: {exc}", file=sys.stderr)
        raise SystemExit(1)
