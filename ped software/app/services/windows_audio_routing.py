"""Windows-Standard-Audiogeräte umschalten (Pilot / Copilot / Lautsprecher)."""

from __future__ import annotations

import logging
import sys

_log = logging.getLogger(__name__)

# ERole.eConsole = 0, ERole.eCommunications = 2
ROLE_MULTIMEDIA = 0
ROLE_COMMUNICATIONS = 2


def _pycaw_ready() -> bool:
    if sys.platform != "win32":
        return False
    try:
        from pycaw.pycaw import AudioUtilities  # noqa: F401

        return True
    except ImportError:
        return False


def list_audio_devices(*, capture: bool = False) -> list[str]:
    """Alle aktiven Gerätenamen (Ausgabe oder Aufnahme) für die UI-Auswahl."""
    if not _pycaw_ready():
        return []
    from pycaw.constants import EDataFlow
    from pycaw.pycaw import AudioUtilities

    data_flow = EDataFlow.eCapture if capture else EDataFlow.eRender
    names: list[str] = []
    for device in AudioUtilities.GetAllDevices(data_flow.value):
        name = (device.FriendlyName or "").strip()
        if name and name not in names:
            names.append(name)
    return names


def find_device_id(friendly_name: str, *, capture: bool = False) -> str | None:
    """Gerät anhand des Windows-Anzeigenamens suchen (exakt oder Teilstring)."""
    if not _pycaw_ready():
        return None
    from pycaw.constants import EDataFlow
    from pycaw.pycaw import AudioUtilities

    needle = friendly_name.strip().lower()
    if not needle:
        return None

    data_flow = EDataFlow.eCapture if capture else EDataFlow.eRender
    exact: str | None = None
    partial: str | None = None
    for device in AudioUtilities.GetAllDevices(data_flow.value):
        name = (device.FriendlyName or "").strip()
        lowered = name.lower()
        if lowered == needle:
            exact = device.id
            break
        if partial is None and needle in lowered:
            partial = device.id
    return exact or partial


def set_default_endpoint(device_id: str, role: int) -> bool:
    """Windows-Standardgerät für eine Rolle setzen."""
    if not device_id:
        return False
    from pycaw.constants import ERole
    from pycaw.pycaw import AudioUtilities

    try:
        AudioUtilities.SetDefaultDevice(device_id, roles=[ERole(role)])
        return True
    except OSError as exc:
        _log.warning("SetDefaultDevice fehlgeschlagen (role=%s): %s", role, exc)
        return False


def route_windows_audio(
    target: str,
    *,
    pilot_out: str,
    pilot_in: str,
    copilot_out: str,
    copilot_in: str,
    speaker_out: str,
    app_name: str = "",
) -> tuple[bool, str]:
    """
    Ziel umschalten:
    - PILOT / COPILOT: Kommunikation Ausgabe + Mikrofon (Role 2)
    - SPEAKER: Standard-Wiedergabe (Role 0)
    """
    if not _pycaw_ready():
        return False, "pycaw nicht verfügbar"

    normalized = str(target or "").strip().upper()
    if normalized.startswith("VATSIM:"):
        normalized = normalized.split(":", 1)[1].strip()
    if normalized.startswith("IVAO:"):
        normalized = normalized.split(":", 1)[1].strip()

    prefix = f"[{app_name}] " if app_name else ""

    if normalized == "PILOT":
        out_id = find_device_id(pilot_out, capture=False)
        in_id = find_device_id(pilot_in, capture=True)
        if not out_id:
            return False, f"{prefix}Pilot-Ausgabe nicht gefunden: {pilot_out!r}"
        if not in_id:
            return False, f"{prefix}Pilot-Mikrofon nicht gefunden: {pilot_in!r}"
        ok_out = set_default_endpoint(out_id, ROLE_COMMUNICATIONS)
        ok_in = set_default_endpoint(in_id, ROLE_COMMUNICATIONS)
        if ok_out and ok_in:
            return True, f"{prefix}Kommunikation → Pilot"
        return False, f"{prefix}Pilot-Routing fehlgeschlagen"

    if normalized == "COPILOT":
        out_id = find_device_id(copilot_out, capture=False)
        in_id = find_device_id(copilot_in, capture=True)
        if not out_id:
            return False, f"{prefix}Copilot-Ausgabe nicht gefunden: {copilot_out!r}"
        if not in_id:
            return False, f"{prefix}Copilot-Mikrofon nicht gefunden: {copilot_in!r}"
        ok_out = set_default_endpoint(out_id, ROLE_COMMUNICATIONS)
        ok_in = set_default_endpoint(in_id, ROLE_COMMUNICATIONS)
        if ok_out and ok_in:
            return True, f"{prefix}Kommunikation → Copilot"
        return False, f"{prefix}Copilot-Routing fehlgeschlagen"

    if normalized == "SPEAKER":
        out_id = find_device_id(speaker_out, capture=False)
        if not out_id:
            return False, f"{prefix}Lautsprecher nicht gefunden: {speaker_out!r}"
        if set_default_endpoint(out_id, ROLE_MULTIMEDIA):
            return True, f"{prefix}Wiedergabe → Lautsprecher"
        return False, f"{prefix}Lautsprecher-Routing fehlgeschlagen"

    return False, f"{prefix}Unbekanntes Ziel: {target!r}"
