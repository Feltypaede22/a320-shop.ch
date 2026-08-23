"""Restart Pi hub so Backup-Bridge client_id=raspi aktiv ist."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _deploy_pi_bridge import connect, run


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    client, host = connect()
    try:
        run(
            client,
            "sudo -n bash -lc 'cd /home/feltypaede/SkyPanel-Raspi && ./scripts/ensure_bridge.sh'",
        )
    except Exception as exc:
        print("ensure note:", type(exc).__name__, exc)
    run(
        client,
        "journalctl -u skypanel-bridge -n 15 --no-pager | grep -i backup || true; "
        "ls \"$HOME/Desktop/PDF BACKUP\" 2>/dev/null | head -3; "
        "ls \"$HOME/Desktop/Lieferung Rechnung Backup/Lieferscheine\" 2>/dev/null | wc -l",
    )
    client.close()
    print("done", host)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
