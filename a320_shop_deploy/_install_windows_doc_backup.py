"""Windows: Doc-Backup-Bridge in Autostart legen (PC-Ordner fuellen)."""
from __future__ import annotations

import sys
from pathlib import Path

STARTUP = (
    Path.home()
    / "AppData"
    / "Roaming"
    / "Microsoft"
    / "Windows"
    / "Start Menu"
    / "Programs"
    / "Startup"
)
BRIDGE = Path(__file__).resolve().parents[1] / "panel_shop" / "doc_backup_bridge.py"
BAT = STARTUP / "SkyPanel-Doc-Backup.bat"


def main() -> int:
    if not BRIDGE.is_file():
        print("fehlt", BRIDGE)
        return 1
    STARTUP.mkdir(parents=True, exist_ok=True)
    py = sys.executable
    BAT.write_text(
        f'@echo off\r\n'
        f'start "SkyPanel Backup" /MIN "{py}" "{BRIDGE}"\r\n',
        encoding="utf-8",
    )
    # Ordner anlegen
    root = Path.home() / "Desktop" / "a320-shop.ch"
    (root / "PDF BACKUP").mkdir(parents=True, exist_ok=True)
    docs = root / "Liefe rechnung backup"
    (docs / "Lieferscheine").mkdir(parents=True, exist_ok=True)
    (docs / "Rechnungen").mkdir(parents=True, exist_ok=True)
    print("startup", BAT)
    print("folders", root / "PDF BACKUP", docs)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
