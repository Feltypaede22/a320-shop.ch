"""Deploy SkyPanel to Pi and ensure single bridge instance."""
from __future__ import annotations

import sys
import time
from pathlib import Path

import paramiko

PI_HOST = "192.168.1.116"
PI_USER = "feltypaede"
PI_DIR = "/home/feltypaede/SkyPanel-Raspi"
ROOT = Path(__file__).resolve().parents[1] / "SkyPanel-Raspi"
KEY = Path.home() / ".ssh" / "id_ed25519"

UPLOAD = (
    "bridges",
    "station",
    "scripts",
    "secrets",
    "install.sh",
    "requirements.txt",
    "config.json",
)


def connect() -> paramiko.SSHClient:
    key = paramiko.Ed25519Key.from_private_key_file(str(KEY))
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(
        PI_HOST,
        22,
        PI_USER,
        pkey=key,
        timeout=15,
        allow_agent=False,
        look_for_keys=False,
    )
    return c


def run(c: paramiko.SSHClient, cmd: str, sudo: bool = False) -> tuple[int, str]:
    if sudo:
        cmd = f"sudo -n bash -lc {repr(cmd)}"
    _, stdout, stderr = c.exec_command(cmd, timeout=180)
    out = stdout.read().decode("utf-8", "replace")
    err = stderr.read().decode("utf-8", "replace")
    code = stdout.channel.recv_exit_status()
    return code, (out + ("\n" + err if err.strip() else "")).strip()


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
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    log_path = Path(__file__).with_name("_pi_fix_bridge.log")
    lines: list[str] = []

    def log(msg: str) -> None:
        lines.append(msg)
        print(msg)

    c = connect()
    log(f"SSH OK {PI_USER}@{PI_HOST}")

    sftp = c.open_sftp()
    run(c, f'mkdir -p "{PI_DIR}"')
    for rel in UPLOAD:
        local = ROOT / rel
        if not local.exists():
            log(f"skip missing {rel}")
            continue
        remote = f"{PI_DIR}/{rel}"
        if local.is_dir():
            sftp_put_dir(sftp, local, remote)
        else:
            sftp.put(str(local), remote)
        log(f"upload ok {rel}")
    sftp.close()

    run(c, f'chmod +x "{PI_DIR}/install.sh" "{PI_DIR}/scripts/"*.sh')

    # Stop duplicate hubs, deploy config, restart systemd once
    code, out = run(
        c,
        f'cd "{PI_DIR}" && ./scripts/ensure_bridge.sh',
        sudo=True,
    )
    log(out)
    if code != 0:
        log(f"ensure_bridge exit {code}")

    time.sleep(4)
    _, status = run(
        c,
        "systemctl is-active skypanel-bridge skypanel-station; "
        "pgrep -fc skypanel_hub || echo 0; "
        "curl -s http://127.0.0.1:8080/api/status | head -c 250",
    )
    log("STATUS:\n" + status)

    _, journal = run(
        c,
        "journalctl -u skypanel-bridge -n 15 --no-pager",
    )
    log("JOURNAL:\n" + journal)

    c.close()
    log_path.write_text("\n".join(lines), encoding="utf-8")

    if "active" not in status.splitlines()[0]:
        log("WARN: bridge not active")
        return 1
    hub_count = status.splitlines()[1].strip() if len(status.splitlines()) > 1 else "?"
    log(f"Hub processes: {hub_count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
