"""Upload fixed skypanel_hub.py and restart bridge on Pi."""
from __future__ import annotations

import sys
import time
from pathlib import Path

import paramiko

PI = "192.168.1.116"
USER = "feltypaede"
ROOT = Path(__file__).resolve().parents[1] / "SkyPanel-Raspi"
LOG = Path(__file__).with_name("_pi_fix2.txt")


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    key = paramiko.Ed25519Key.from_private_key_file(str(Path.home() / ".ssh/id_ed25519"))
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(PI, 22, USER, pkey=key, timeout=15, allow_agent=False, look_for_keys=False)

    sftp = c.open_sftp()
    sftp.put(str(ROOT / "bridges/skypanel_hub.py"), f"/home/{USER}/SkyPanel-Raspi/bridges/skypanel_hub.py")
    for rel in ("scripts/ensure_bridge.sh", "scripts/fix_desktop_launchers.sh"):
        text = (ROOT / rel).read_text(encoding="utf-8").replace("\r\n", "\n")
        with sftp.file(f"/home/{USER}/SkyPanel-Raspi/{rel}", "w") as fh:
            fh.write(text)
    sftp.close()

    def run(cmd: str) -> str:
        _, o, e = c.exec_command(cmd, timeout=90)
        return (o.read() + e.read()).decode("utf-8", "replace")

    lines = [
        run("python3 -m py_compile /home/feltypaede/SkyPanel-Raspi/bridges/skypanel_hub.py && echo SYNTAX_OK"),
        run("pkill -f skypanel_hub.py || true"),
        run("rm -f /home/feltypaede/.config/SkyPanelLager/skypanel_hub.lock"),
        run("sudo systemctl restart skypanel-bridge skypanel-station"),
    ]
    time.sleep(5)
    lines.append(run("systemctl is-active skypanel-bridge skypanel-station"))
    lines.append(run("pgrep -fc skypanel_hub || echo 0"))
    lines.append(run("journalctl -u skypanel-bridge -n 12 --no-pager"))
    lines.append(run("curl -s http://127.0.0.1:8080/api/status | head -c 300"))

    c.close()
    text = "\n\n".join(lines)
    LOG.write_text(text, encoding="utf-8")
    print(text)
    return 0 if "active" in lines[4] and lines[5].strip() == "1" else 1


if __name__ == "__main__":
    raise SystemExit(main())
