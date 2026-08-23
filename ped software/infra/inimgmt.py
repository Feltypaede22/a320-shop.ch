from __future__ import annotations

import shutil
from pathlib import Path


def _rolling_backup(path: str, keep: int = 3, debug=None, i18n=None) -> None:
    """Einfache rotierende Sicherung: .bak1 ... .bakN."""
    src = Path(path)
    if not src.exists():
        return
    keep_n = max(1, int(keep))
    for idx in range(keep_n, 0, -1):
        bak = src.with_suffix(src.suffix + f".bak{idx}")
        if idx == keep_n:
            if bak.exists():
                bak.unlink(missing_ok=True)
            continue
        prev = src.with_suffix(src.suffix + f".bak{idx}")
        nxt = src.with_suffix(src.suffix + f".bak{idx+1}")
        if prev.exists():
            shutil.copy2(prev, nxt)
    shutil.copy2(src, src.with_suffix(src.suffix + ".bak1"))

