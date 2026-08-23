"""Create Pi Desktop backup folders and restart hub."""
from __future__ import annotations

import sys
from pathlib import Path

# reuse connect from deploy
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _deploy_pi_bridge import connect, run


def main() -> int:
    client, host = connect()
    user = "feltypaede"
    script = f"""
set -e
DESK="/home/{user}/Desktop"
[ -d "$DESK" ] || DESK="/home/{user}/Schreibtisch"
mkdir -p "$DESK/PDF BACKUP"
mkdir -p "$DESK/Lieferung Rechnung Backup/Lieferscheine"
mkdir -p "$DESK/Lieferung Rechnung Backup/Rechnungen"
ls -la "$DESK" | grep -E 'PDF|Lieferung' || true
ls -la "$DESK/Lieferung Rechnung Backup"
"""
    run(client, script)
    run(client, f'chmod +x /home/{user}/SkyPanel-Raspi/scripts/setup_backup_folders.sh')
    run(client, 'sudo -n bash -lc \'cd /home/feltypaede/SkyPanel-Raspi && ./scripts/ensure_bridge.sh\'')
    client.close()
    print("pi backup folders + hub ok @", host)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
