"""Session-Zustand für Crash-Recovery."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone

from app.services.settings_manager import SettingsManager


@dataclass
class SessionSnapshot:
    fenix_connect_running: bool = False
    current_nav_index: int = 1
    timestamp: str = ""

    @classmethod
    def from_settings(cls, settings: SettingsManager) -> SessionSnapshot:
        raw = settings.session_snapshot_raw()
        if not raw:
            return cls()
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            return cls()
        if not isinstance(payload, dict):
            return cls()
        return cls(
            fenix_connect_running=bool(payload.get("fenix_connect_running")),
            current_nav_index=int(payload.get("current_nav_index", 1)),
            timestamp=str(payload.get("timestamp", "")),
        )


class AppSessionState:
    def __init__(self, settings: SettingsManager) -> None:
        self._settings = settings

    def mark_clean_exit(self) -> None:
        self._settings.set_session_clean_exit(True)
        self._settings.set_session_snapshot_raw("")

    def mark_running(
        self,
        *,
        fenix_connect_running: bool,
        nav_index: int,
    ) -> None:
        snap = SessionSnapshot(
            fenix_connect_running=fenix_connect_running,
            current_nav_index=nav_index,
            timestamp=datetime.now(timezone.utc).isoformat(),
        )
        self._settings.set_session_clean_exit(False)
        self._settings.set_session_snapshot_raw(json.dumps(asdict(snap)))

    def should_offer_recovery(self) -> SessionSnapshot | None:
        if self._settings.session_clean_exit():
            return None
        snap = SessionSnapshot.from_settings(self._settings)
        if not snap.fenix_connect_running and snap.current_nav_index <= 0:
            return None
        return snap

    def clear_recovery(self) -> None:
        self.mark_clean_exit()
