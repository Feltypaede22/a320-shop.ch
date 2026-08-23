#!/usr/bin/env python3
"""Einmal-Deploy: korrekte LAN-IPs + App-Dateien auf den Pi, Service neu starten."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PI_HOST = os.environ.get("PI_HOST", "192.168.1.118")
PI_USER = os.environ.get("PI_USER", "feltypaede")
PC_IP = os.environ.get("FLUSI_PC_IP", "192.168.1.106")
PI_IP = os.environ.get("PI_DASHBOARD_IP", "192.168.1.118")

CANDIDATE_DIRS = (
    "~/cockpit-display",
    "~/Desktop/home-cockpit",
    "~/home-cockpit",
    "/home/pi/cockpit-display",
)

UPLOAD_PATHS = (
    "main.py",
    "config.py",
    "requirements.txt",
    "setup.sh",
    "start_cockpit.sh",
    "gui",
    "modules",
    "deploy",
)


def _ask_password() -> str:
    env_pw = os.environ.get("PI_SSH_PASSWORD", "").strip()
    if env_pw:
        return env_pw
    try:
        import tkinter as tk
        from tkinter import simpledialog

        root = tk.Tk()
        root.withdraw()
        try:
            root.attributes("-topmost", True)
        except Exception:
            pass
        pw = simpledialog.askstring(
            "Raspberry Pi SSH",
            f"Passwort für {PI_USER}@{PI_HOST}\n(nur einmal für Deploy)",
            show="*",
            parent=root,
        )
        root.destroy()
        if not pw:
            raise SystemExit("Abgebrochen — kein Passwort.")
        return pw
    except SystemExit:
        raise
    except Exception:
        import getpass

        return getpass.getpass(f"SSH-Passwort {PI_USER}@{PI_HOST}: ")


def _sftp_put_dir(sftp, local: Path, remote: str) -> None:
    try:
        sftp.stat(remote)
    except OSError:
        sftp.mkdir(remote)
    for item in sorted(local.iterdir(), key=lambda p: p.name):
        if item.name.startswith(".") or item.name == "__pycache__":
            continue
        rpath = f"{remote}/{item.name}"
        if item.is_dir():
            _sftp_put_dir(sftp, item, rpath)
        else:
            sftp.put(str(item), rpath)


def _service_text(remote_dir: str) -> str:
    return f"""[Unit]
Description=Home Cockpit Door Display (PySide6)
After=network-online.target graphical.target
Wants=network-online.target

[Service]
Type=simple
User={PI_USER}
Group={PI_USER}
WorkingDirectory={remote_dir}

Environment=DISPLAY=:0
Environment=WAYLAND_DISPLAY=wayland-0
Environment=XAUTHORITY=/home/{PI_USER}/.Xauthority
Environment=QT_QPA_PLATFORM=xcb
Environment=PYTHONUNBUFFERED=1
Environment=HOME_COCKPIT_OFFLINE=0
Environment=HOME_COCKPIT_AUTO_BRIDGE=0
Environment=HOME_COCKPIT_FULLSCREEN=1
Environment=HOME_COCKPIT_HIDE_CURSOR=1
Environment=SHELLY_IP=192.168.1.50
Environment=SHELLY_FAN_IP=192.168.1.51
Environment=FLUSI_PC_IP={PC_IP}
Environment=BRIDGE_CMD_HOST={PC_IP}
Environment=BRIDGE_CMD_PORT=5006
Environment=PI_DASHBOARD_IP={PI_IP}
Environment=DOOR_DISPLAY_HOSTS={PI_IP},127.0.0.1

ExecStart={remote_dir}/.venv/bin/python {remote_dir}/main.py

Restart=always
RestartSec=5
TimeoutStopSec=15

StandardOutput=journal
StandardError=journal

[Install]
WantedBy=graphical.target
"""


def main() -> int:
    import paramiko

    password = _ask_password()
    # Windows-Konsole: UTF-8 erzwingen
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    print(f"[1/6] SSH {PI_USER}@{PI_HOST} ...", flush=True)
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        client.connect(
            PI_HOST,
            username=PI_USER,
            password=password,
            timeout=15,
            allow_agent=False,
            look_for_keys=False,
        )
    except Exception as exc:
        print(f"SSH-Login fehlgeschlagen: {exc}", flush=True)
        return 1

    def run(cmd: str, check: bool = True, use_sudo: bool = False) -> tuple[int, str, str]:
        if use_sudo:
            # sudo -S liest Passwort von stdin
            full = f"sudo -S -p '' bash -lc {repr(cmd)}"
            print(f"  $ sudo … {cmd[:80]}", flush=True)
            stdin, stdout, stderr = client.exec_command(full, timeout=180)
            stdin.write(password + "\n")
            stdin.flush()
            stdin.channel.shutdown_write()
        else:
            print(f"  $ {cmd}", flush=True)
            stdin, stdout, stderr = client.exec_command(cmd, timeout=180)
        out = stdout.read().decode("utf-8", "replace")
        err = stderr.read().decode("utf-8", "replace")
        code = stdout.channel.recv_exit_status()
        if out.strip():
            print(out.rstrip(), flush=True)
        if err.strip() and "password" not in err.lower():
            print(err.rstrip(), flush=True)
        if check and code != 0:
            raise RuntimeError(f"cmd failed ({code}): {cmd}\n{err}")
        return code, out, err

    print("[2/6] Installationspfad suchen ...", flush=True)
    remote_dir = ""
    for cand in CANDIDATE_DIRS:
        code, out, _ = run(
            f'bash -lc \'d=$(eval echo {cand}); if [ -e "$d/main.py" ] || [ -d "$d" ]; then echo "$d"; fi\'',
            check=False,
        )
        hit = [ln.strip() for ln in (out or "").splitlines() if ln.strip()]
        if hit:
            remote_dir = hit[-1]
            break
    if not remote_dir:
        remote_dir = f"/home/{PI_USER}/Desktop/home-cockpit"
        run(f'mkdir -p "{remote_dir}"')
    print(f"  -> {remote_dir}", flush=True)

    print("[3/6] Dateien hochladen ...", flush=True)
    sftp = client.open_sftp()
    try:
        sftp.stat(remote_dir)
    except OSError:
        run(f'mkdir -p "{remote_dir}"')
    for rel in UPLOAD_PATHS:
        local = ROOT / rel
        if not local.exists():
            print(f"  skip missing {rel}", flush=True)
            continue
        remote = f"{remote_dir}/{rel}"
        if local.is_dir():
            _sftp_put_dir(sftp, local, remote)
        else:
            sftp.put(str(local), remote)
        print(f"  ok {rel}", flush=True)

    # Service-Datei mit echten Pfaden/IPs schreiben
    svc_remote = f"{remote_dir}/deploy/cockpit-display.service"
    try:
        sftp.stat(f"{remote_dir}/deploy")
    except OSError:
        run(f'mkdir -p "{remote_dir}/deploy"')
    with sftp.file(svc_remote, "w") as fh:
        fh.write(_service_text(remote_dir))
    print(f"  ok service -> {svc_remote}", flush=True)
    sftp.close()

    print("[4/6] venv sicherstellen ...", flush=True)
    run(
        f'bash -lc \'cd "{remote_dir}" && '
        f'if [ ! -x .venv/bin/python ]; then python3 -m venv .venv; fi && '
        f'.venv/bin/pip install -q -r requirements.txt\'',
        check=False,
    )

    print("[5/6] systemd installieren + restart ...", flush=True)
    code, _, _ = run(
        f"install -m 644 {svc_remote} /etc/systemd/system/cockpit-display.service && "
        f"systemctl daemon-reload && "
        f"systemctl enable cockpit-display.service && "
        f"systemctl restart cockpit-display.service && "
        f"sleep 2 && systemctl --no-pager --full status cockpit-display.service | head -n 30",
        check=False,
        use_sudo=True,
    )
    if code != 0:
        print("[warn] systemd fehlgeschlagen - Fallback nohup main.py", flush=True)
        run(
            f'bash -lc \'pkill -f "{remote_dir}/main.py" || true; '
            f'cd "{remote_dir}" && '
            f'nohup .venv/bin/python main.py >/tmp/cockpit-display.log 2>&1 & sleep 1; '
            f'tail -n 30 /tmp/cockpit-display.log || true\'',
            check=False,
        )

    print("[6/6] SSH-Pubkey installieren ...", flush=True)
    pub = Path.home() / ".ssh" / "id_ed25519.pub"
    if pub.is_file():
        key = pub.read_text(encoding="utf-8").strip()
        run(
            "bash -lc 'mkdir -p ~/.ssh && chmod 700 ~/.ssh && "
            "touch ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys && "
            f"grep -qxF \"{key}\" ~/.ssh/authorized_keys || echo \"{key}\" >> ~/.ssh/authorized_keys'",
            check=False,
        )

    run(
        "bash -lc 'systemctl show cockpit-display -p Environment --no-pager 2>/dev/null "
        "| tr \" \" \"\\n\" | grep -E \"FLUSI_PC_IP|BRIDGE_CMD|PI_DASHBOARD|DOOR_DISPLAY\" || true; "
        "hostname -I; ss -uln | grep -E \":5005|:37202\" || true'",
        check=False,
    )
    client.close()
    print("DONE - Pi aktualisiert.", flush=True)
    print(f"  FLUSI_PC_IP={PC_IP}  PI={PI_IP}  DIR={remote_dir}", flush=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"FEHLER: {exc}", file=sys.stderr, flush=True)
        raise SystemExit(1)
