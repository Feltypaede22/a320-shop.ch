"""Verify Pi backup folders and restart hub cleanly."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _deploy_pi_bridge import connect, run


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    client, host = connect()
    cmd = r"""
echo HOST=$(hostname)
echo '--- PDF BACKUP ---'
ls -la "$HOME/Desktop/PDF BACKUP" 2>/dev/null || echo missing
echo '--- Lieferscheine ---'
ls "$HOME/Desktop/Lieferung Rechnung Backup/Lieferscheine" 2>/dev/null | wc -l
ls "$HOME/Desktop/Lieferung Rechnung Backup/Lieferscheine" 2>/dev/null | head -5
echo '--- processes ---'
pgrep -af 'skypanel_hub|doc_backup' || echo none
"""
    run(client, cmd)
    # Restart hub via ensure_bridge; ignore unicode print issues by wrapping
    try:
        run(
            client,
            "sudo -n bash -lc 'cd /home/feltypaede/SkyPanel-Raspi && ./scripts/ensure_bridge.sh'",
        )
    except Exception as exc:
        print("ensure_bridge note:", exc)
    run(client, "sleep 8; pgrep -af skypanel_hub || true; ls \"$HOME/Desktop/PDF BACKUP\" | head -5")
    client.close()
    print("done", host)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
