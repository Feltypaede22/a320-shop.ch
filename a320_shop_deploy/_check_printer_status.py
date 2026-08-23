"""Check printer connection state on VPS."""
from __future__ import annotations

import json
import paramiko

HOST = "217.160.54.240"
ROOT_PW = "0tVBsArHqgvvafn"
REMOTE = "/var/www/a320-pedestal-shop"

SCRIPT = """
import json
import sqlite3

from warehouse import get_laser_state, get_printer_state, printer_is_online

conn = sqlite3.connect("shop.db")
conn.row_factory = sqlite3.Row
out = {}
for key in ("p1s", "p1p"):
    st = get_printer_state(conn, key)
    d = dict(st) if st else {}
    out[key] = {
        "online_db": d.get("online"),
        "online": printer_is_online(st) if st else False,
        "gcode_state": d.get("gcode_state"),
        "last_seen": d.get("last_seen"),
        "filename": d.get("filename"),
        "message": d.get("message"),
    }
try:
    ls = get_laser_state(conn)
    out["laser"] = dict(ls) if ls else None
except Exception as exc:
    out["laser_error"] = str(exc)
print(json.dumps(out, ensure_ascii=False))
"""


def main() -> None:
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(HOST, 22, "root", ROOT_PW, timeout=40, allow_agent=False, look_for_keys=False)
    path = "/tmp/printer_check.py"
    sftp = c.open_sftp()
    with sftp.file(path, "w") as fh:
        fh.write(SCRIPT)
    sftp.close()
    _, stdout, stderr = c.exec_command(
        f"cd {REMOTE} && PYTHONPATH={REMOTE} .venv/bin/python {path}",
        timeout=60,
    )
    out = stdout.read().decode("utf-8", "replace")
    err = stderr.read().decode("utf-8", "replace")
    out_path = __file__.replace("_check_printer_status.py", "_printer_status.json")
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(out)
    if err.strip():
        with open(out_path + ".err", "w", encoding="utf-8") as fh:
            fh.write(err[:800])
    c.close()


if __name__ == "__main__":
    main()
