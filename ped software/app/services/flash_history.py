"""Persistente Flash-Historie."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from app.runtime_paths import flash_history_path

MAX_ENTRIES = 50


@dataclass
class FlashHistoryEntry:
    timestamp: str
    profile_key: str
    profile_label: str
    serial_port: str
    panel_detected: str = ""
    hardware_sn: str = ""
    success: bool = True
    message: str = ""


class FlashHistory:
    def __init__(self, path: Path | None = None) -> None:
        self._path = path or flash_history_path()

    def entries(self) -> list[FlashHistoryEntry]:
        if not self._path.is_file():
            return []
        try:
            payload = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        if not isinstance(payload, list):
            return []
        result: list[FlashHistoryEntry] = []
        for item in payload:
            if isinstance(item, dict):
                result.append(
                    FlashHistoryEntry(
                        timestamp=str(item.get("timestamp", "")),
                        profile_key=str(item.get("profile_key", "")),
                        profile_label=str(item.get("profile_label", "")),
                        serial_port=str(item.get("serial_port", "")),
                        panel_detected=str(item.get("panel_detected", "")),
                        hardware_sn=str(item.get("hardware_sn", "")),
                        success=bool(item.get("success", True)),
                        message=str(item.get("message", "")),
                    )
                )
        return result

    def append(self, entry: FlashHistoryEntry) -> None:
        items = self.entries()
        items.insert(0, entry)
        items = items[:MAX_ENTRIES]
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(
            json.dumps([asdict(e) for e in items], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    @staticmethod
    def now_iso() -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
