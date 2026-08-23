"""ACP-Encoder → SWR-Ansagen-Lautstärke (interner Qt-Player)."""
from __future__ import annotations
from typing import TYPE_CHECKING
if TYPE_CHECKING:
    from app.services.swr_sound_service import SwrSoundService
_swr_service: "\"'SwrSoundService | None'\"" = None
def register_swr_service(service: "\"'SwrSoundService | None'\"") -> "\"'None'\"":
    global _swr_service
    _swr_service = service

def has_swr_service() -> "\"'bool'\"":
    return _swr_service is not None

def adjust_swr_volume(delta: "\"'float'\"") -> "\"'tuple[bool, float | None]'\"":
    if _swr_service is None:
        return (False, None)
    return _swr_service.adjust_volume_step(delta)

def set_swr_volume(level: "\"'float'\"") -> "\"'tuple[bool, float | None]'\"":
    if _swr_service is None:
        return (False, None)
    return _swr_service.set_cab_volume_level(level)

def swr_volume() -> "\"'float | None'\"":
    if _swr_service is None:
        return None
    return _swr_service.cab_volume()
