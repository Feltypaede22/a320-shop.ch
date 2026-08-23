"""Backup von data/pcbs.json vor riskanten Operationen."""

from __future__ import annotations

import shutil
from datetime import datetime, timezone
from pathlib import Path

from app.runtime_paths import pcbs_json_path, writable_app_dir


def backup_pcbs_json(
    source: Path | None = None,
    *,
    tag: str = "flash",
) -> Path | None:
    src = source or pcbs_json_path()
    if not src.is_file():
        return None
    backup_dir = writable_app_dir("SkyPanel") / "backups" / "pcbs"
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    safe_tag = "".join(c if c.isalnum() or c in "-_" else "_" for c in tag)[:32]
    target = backup_dir / f"pcbs_{stamp}_{safe_tag}.json"
    shutil.copy2(src, target)
    pointer = writable_app_dir("SkyPanel") / "backups" / "LETZTES_BACKUP.txt"
    pointer.write_text(
        f"{target}\n{datetime.now(timezone.utc).isoformat()}\n",
        encoding="utf-8",
    )
    return target
