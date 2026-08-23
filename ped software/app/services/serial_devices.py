from __future__ import annotations

import json
import re
import subprocess
import sys
import threading
import time
import weakref
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass

from app.services.app_runtime import debug_event
from app.services.mega_flasher import MEGA_VID_PIDS
from app.services.flasher import (
    PICO_VID_PIDS,
    PRO_MICRO_APPLICATION_PIDS,
    PRO_MICRO_BOOTLOADER_PIDS,
    PRO_MICRO_VID_PIDS,
)

try:
    import serial
    from serial.tools import list_ports
except ImportError:
    serial = None
    list_ports = None

_FLASH_LOCK = threading.Lock()
_FLASH_GLOBAL_LOCK = False

# Cache für list_ports.comports() — Windows-USB-Scan dauert 50-200ms.
# 1s TTL: USB-Änderungen werden innerhalb einer Sekunde erkannt.
_COMPORTS_CACHE_LOCK = threading.Lock()
_COMPORTS_CACHE: tuple[float, list] | None = None
_COMPORTS_CACHE_TTL = 1.0


def _cached_comports() -> list:
    """list_ports.comports() mit 1s-Cache — verhindert wiederholte 50-200ms USB-Scans."""
    global _COMPORTS_CACHE
    if list_ports is None:
        return []
    now = time.monotonic()
    with _COMPORTS_CACHE_LOCK:
        if _COMPORTS_CACHE is not None and now - _COMPORTS_CACHE[0] < _COMPORTS_CACHE_TTL:
            return _COMPORTS_CACHE[1]
    result = list(list_ports.comports())
    with _COMPORTS_CACHE_LOCK:
        _COMPORTS_CACHE = (time.monotonic(), result)
    return result


def invalidate_comports_cache() -> None:
    """Cache explizit ungültig machen — nach USB-Ereignis aufrufen."""
    global _COMPORTS_CACHE
    with _COMPORTS_CACHE_LOCK:
        _COMPORTS_CACHE = None
    invalidate_com_port_access_cache()


def usb_topology_hub_prefix(usb_serial: str) -> str:
    """7&C1E2003&0&3 → 7&C1E2003 (Windows verschiebt oft nur das &0&N-Suffix)."""
    s = (usb_serial or "").strip().upper()
    match = re.match(r"^(\d+&[A-F0-9]+)&0&", s)
    return match.group(1) if match else ""


def usb_topology_serials_match(stored: str, live: str) -> bool:
    """Exakter Treffer oder gleicher USB-Root-Port (&0&N) am Hub.

    Nur Hub-Prefix reicht nicht: am selben Hub hängen oft RMP (&0&3),
    WXR (&0&1), ECAM (&0&4) — sonst COM-Kreuzverdrahtung.
    """
    left = (stored or "").strip().upper()
    right = (live or "").strip().upper()
    if not left or not right:
        return False
    if left == right:
        return True
    topo = re.match(r"^(\d+&[A-F0-9]+&0&)(\d+)$", left)
    live_topo = re.match(r"^(\d+&[A-F0-9]+&0&)(\d+)$", right)
    if topo and live_topo:
        return topo.group(1) == live_topo.group(1) and topo.group(2) == live_topo.group(2)
    hub = usb_topology_hub_prefix(left)
    return bool(hub and hub == usb_topology_hub_prefix(right))


def release_ports_for_hotplug(removed_ports: Iterable[str] | None = None) -> None:
    """Nach USB-Abzug/Replug: Caches + Quarantäne freigeben, damit Ports sofort wieder öffnen.

    Ohne removed_ports: alle Quarantänen leeren (nur Hotplug-Pfad).
    Mit removed_ports: nur die abgezogenen COMs freigeben + Live-Registry säubern.
    """
    invalidate_comports_cache()
    invalidate_windows_scan_cache()
    if removed_ports is None:
        with _PORT_OWNER_LOCK:
            _PORT_QUARANTINE_UNTIL.clear()
        invalidate_com_port_access_cache()
        return
    for port_name in removed_ports:
        norm = _normalize_port_name(str(port_name or ""))
        if not norm:
            continue
        clear_live_port_module(norm)
        release_port_ownership(norm, None, quarantine_ms=0)
_FLASH_LOCKED_PORTS: set[str] = set()

# Live-Zuordnung COM-Port -> Panel (+ EEPROM-SN), gepflegt von Fenix-Bridge.
_LIVE_PORT_LOCK = threading.Lock()
_LIVE_PORT_MODULES: dict[str, str] = {}
_LIVE_PORT_HARDWARE_SN: dict[str, str] = {}
_PORT_OWNER_LOCK = threading.Lock()
_PORT_OWNERS: dict[str, str] = {}
_PORT_QUARANTINE_UNTIL: dict[str, float] = {}
DEFAULT_PORT_QUARANTINE_MS = 650

# Kurzer Cache fuer das Ergebnis nativer CreateFile/open()-Sonden.
# Ohne Cache loesen Bridge-Attach + pcb_manager + pro_micro_port_mode bei
# belegten Ports Dutzende native Opens pro Sekunde aus — auf Windows/CPython
# 3.12 beobachtet als access violation (0xC0000005) in serial_devices.
_ACCESS_CACHE_LOCK = threading.Lock()
_ACCESS_CACHE: dict[str, tuple[float, "ComPortAccessInfo"]] = {}
# Busy nur kurz cachen — lange TTL + Quarantäne bei jedem PermissionError
# hat die Panels in einer Clear/Retry-Schleife gehalten (nie „verbunden“).
_ACCESS_CACHE_BUSY_TTL_S = 0.35
_ACCESS_CACHE_AVAILABLE_TTL_S = 0.20
_ACCESS_CACHE_MISSING_TTL_S = 0.50

# Prozessweiter Native-Open-Gate: maximal EIN CreateFile/open() gleichzeitig,
# NUR pro Port ein Lock — kein globaler Open-Gate mehr.
# Ein hängender COM5 darf COM25/ACP/CPT-DOOR NICHT blockieren (User-Anforderung).
_PORT_OPEN_LOCKS_GUARD = threading.Lock()
_PORT_OPEN_LOCKS: dict[str, threading.Lock] = {}
_BUSY_EXTERNAL_QUARANTINE_S = 3.0
_HARD_HANG_QUARANTINE_S = 20.0


@dataclass(frozen=True)
class PanelProbeResult:
    panel: str
    hardware_sn: str = ""
    firmware_version: str = ""
    firmware_family: str = ""
    is_maq: bool = False


@dataclass(frozen=True)
class ComPortAccessInfo:
    """COM-Port erreichbar / belegt / fehlt — vor Bootloader-Diagnose."""

    status: str  # available | busy_external | busy_internal | missing
    message: str = ""


def _serial_access_error_is_busy(exc: BaseException) -> bool:
    if isinstance(exc, PermissionError):
        return True
    for attr in ("errno", "winerror"):
        code = getattr(exc, attr, None)
        if code in (5, 13, 32):
            return True
    cause = exc.__cause__
    if cause is not None and cause is not exc and _serial_access_error_is_busy(cause):
        return True
    text = str(exc)
    upper = text.upper()
    return (
        "PERMISSION" in upper
        or "PERMISSIONERROR" in upper
        or "ZUGRIFF" in upper
        or "ACCESS" in upper
        or "DENIED" in upper
        or "BELEGT" in upper
        or "IN USE" in upper
        or "VERWENDET" in upper
        or "SHARING VIOLATION" in upper
        or "ANOTHER PROCESS" in upper
        or "WINERROR 5" in upper
        or "WINERROR 32" in upper
        or "[ERROR 5]" in upper
        or "[ERROR 32]" in upper
    )


def _com_port_busy_external_message(port: str) -> str:
    return (
        f"{port}: Zugriff verweigert — Arduino IDE (Serial Monitor), PuTTY "
        "oder andere COM-App schließen, dann Fenix Connect neu starten."
    )


def _access_cache_ttl(status: str) -> float:
    if status in ("busy_external", "busy_internal"):
        return _ACCESS_CACHE_BUSY_TTL_S
    if status == "missing":
        return _ACCESS_CACHE_MISSING_TTL_S
    return _ACCESS_CACHE_AVAILABLE_TTL_S


def _get_cached_com_port_access(port: str) -> ComPortAccessInfo | None:
    now = time.monotonic()
    with _ACCESS_CACHE_LOCK:
        entry = _ACCESS_CACHE.get(port)
        if entry is None:
            return None
        stamp, info = entry
        if now - stamp >= _access_cache_ttl(info.status):
            _ACCESS_CACHE.pop(port, None)
            return None
        return info


def _store_cached_com_port_access(port: str, info: ComPortAccessInfo) -> ComPortAccessInfo:
    with _ACCESS_CACHE_LOCK:
        _ACCESS_CACHE[port] = (time.monotonic(), info)
    return info


def invalidate_com_port_access_cache(port_name: str | None = None) -> None:
    """Verwirft Busy/Available-Sonden-Cache (nach Open-Erfolg oder Ownership-Wechsel)."""
    with _ACCESS_CACHE_LOCK:
        if port_name is None:
            _ACCESS_CACHE.clear()
            return
        norm = _normalize_port_name(port_name)
        if norm:
            _ACCESS_CACHE.pop(norm, None)


def _port_open_lock(port: str) -> threading.Lock:
    with _PORT_OPEN_LOCKS_GUARD:
        lock = _PORT_OPEN_LOCKS.get(port)
        if lock is None:
            lock = threading.Lock()
            _PORT_OPEN_LOCKS[port] = lock
        return lock


def mark_com_port_externally_busy(
    port_name: str,
    *,
    seconds: float | None = None,
) -> ComPortAccessInfo:
    """Busy nach PermissionError: Quarantäne + Cache — kein weiteres CreateFile."""
    port = _normalize_port_name(port_name)
    info = ComPortAccessInfo("busy_external", _com_port_busy_external_message(port or port_name))
    if not port:
        return info
    # Laufende Quarantäne nicht bei jedem Retry neu starten (RMP-Reconnect-Loop).
    if com_port_quarantine_remaining_s(port) <= 0.0:
        quarantine_stuck_port(
            port,
            seconds=_BUSY_EXTERNAL_QUARANTINE_S if seconds is None else max(0.5, float(seconds)),
        )
    _store_cached_com_port_access(port, info)
    return info


def native_open_precheck(
    port_name: str,
    *,
    allow_owner: str | None = None,
    ignore_access_cache: bool = False,
) -> ComPortAccessInfo | None:
    """Ohne CreateFile: None = Open erlaubt, sonst Busy/Missing-Info.

    allow_owner: wenn gesetzt und gleich dem aktuellen Owner, gilt der Port
    als freigegeben für genau diesen Open-Aufruf. Nötig, weil die Bridge
    acquire_port_ownership(\"fenix_bridge\") *vor* dem Open setzt — ohne
    Ausnahme würde der Precheck sich selbst als busy_internal blockieren
    und kein Panel jemals verbinden (RMP/ACP im Boot-Hänger).

    ignore_access_cache: bei langem Ghost-Busy (Port ist frei, Cache sagt
    busy_external) den Soft-Cache überspringen — sonst hängt RMP-FO ewig.
    """
    port = _normalize_port_name(port_name)
    if not port:
        return ComPortAccessInfo("missing", "Kein COM-Port angegeben.")
    owner = current_port_owner(port)
    if owner and (not allow_owner or owner != allow_owner):
        return ComPortAccessInfo(
            "busy_internal",
            f"{port} wird von {owner} blockiert — Fenix Connect/Flash beenden "
            "und erneut verbinden.",
        )
    with _PORT_OWNER_LOCK:
        quarantine_until = _PORT_QUARANTINE_UNTIL.get(port, 0.0)
        if quarantine_until > time.monotonic():
            remaining_ms = int(max(0.0, quarantine_until - time.monotonic()) * 1000)
            return ComPortAccessInfo(
                "busy_internal",
                f"{port} wird gerade freigegeben — noch ca. {remaining_ms} ms warten.",
            )
    if is_flash_session_active():
        with _FLASH_LOCK:
            if _FLASH_GLOBAL_LOCK or port in _FLASH_LOCKED_PORTS:
                return ComPortAccessInfo(
                    "busy_internal",
                    f"{port} ist durch Firmware-Flash blockiert — Flashen beenden "
                    "und Fenix Connect neu starten.",
                )
    with _LIVE_PORT_LOCK:
        live_panel = _LIVE_PORT_MODULES.get(port)
        if live_panel:
            return ComPortAccessInfo(
                "busy_internal",
                f"{port} wird von Fenix Bridge gehalten ({live_panel}) — "
                "Verbindung trennen und erneut starten.",
            )
    if not ignore_access_cache:
        cached = _get_cached_com_port_access(port)
        if cached is not None and cached.status in (
            "busy_external",
            "busy_internal",
            "missing",
        ):
            return cached
    return None


class ComPortBusyError(PermissionError):
    """Native Open verweigert — Port ist belegt oder quarantäniert."""

    def __init__(self, access: ComPortAccessInfo):
        self.access = access
        super().__init__(access.message or "COM-Port belegt")


def _open_serial_handle_dtr_safe(
    port_name: str,
    *,
    timeout: float = 0.12,
    allow_owner: str | None = None,
):
    """COM öffnen ohne DTR-Reset — ausschliesslich über den Native-Open-Gate."""
    if serial is None or not port_name:
        return None
    port = _normalize_port_name(port_name)
    blocked = native_open_precheck(port, allow_owner=allow_owner)
    if blocked is not None:
        raise ComPortBusyError(blocked)

    handle = serial.Serial()
    handle.port = port
    handle.baudrate = 115200
    handle.timeout = timeout
    handle.write_timeout = timeout
    handle.dsrdtr = False
    handle.rtscts = False
    handle.dtr = False

    port_lock = _port_open_lock(port)
    with port_lock:
        blocked = native_open_precheck(port, allow_owner=allow_owner)
        if blocked is not None:
            raise ComPortBusyError(blocked)
        try:
            handle.open()
        except (PermissionError, OSError, serial.SerialException) as exc:
            # Kein Quarantäne-Mark bei PermissionError — das hat RMP/ACP
            # in einer Endlos-Clear-Schleife gehalten. Nur kurzer Cache.
            if _serial_access_error_is_busy(exc):
                info = ComPortAccessInfo(
                    "busy_external",
                    _com_port_busy_external_message(port),
                )
                _store_cached_com_port_access(port, info)
                raise ComPortBusyError(info) from exc
            raise
    invalidate_com_port_access_cache(port)
    return handle


def describe_com_port_access(
    port_name: str,
    *,
    force: bool = False,
) -> ComPortAccessInfo:
    """Prüft ob COM geöffnet werden kann — unterscheidet Busy vs. fehlend."""
    port = _normalize_port_name(port_name)
    if not port:
        return ComPortAccessInfo("missing", "Kein COM-Port angegeben.")

    if force:
        # Ghost-Busy brechen: Soft-Cache + Quarantäne weg (auch aktive).
        # Ohne das bleibt RMP-FO/COM5 nach mark_com_port_externally_busy
        # als busy_internal „wird gerade freigegeben“, obwohl CreateFile ginge.
        invalidate_com_port_access_cache(port)
        with _PORT_OWNER_LOCK:
            _PORT_QUARANTINE_UNTIL.pop(port, None)

    # Hart: Owner/Quarantäne/Flash/Live/Busy-Cache — NIEMALS CreateFile dagegen.
    blocked = native_open_precheck(port, ignore_access_cache=bool(force))
    if blocked is not None:
        return blocked
    if not force:
        cached = _get_cached_com_port_access(port)
        if cached is not None:
            return cached

    windows_ports = windows_com_port_names(force=True)
    if port not in windows_ports:
        # Fallback: manche Ports erscheinen kurz nicht in comports(), lassen sich aber öffnen.
        if serial is not None and _quick_port_openable(port, _use_access_cache=False):
            return _store_cached_com_port_access(port, ComPortAccessInfo("available", ""))
        visible = ", ".join(sorted(windows_ports - {"COM1"})) or "keiner"
        return _store_cached_com_port_access(
            port,
            ComPortAccessInfo(
                "missing",
                f"{port} ist in Windows nicht sichtbar (sichtbar: {visible}). "
                "USB prüfen und Tab PCBs → Aktualisieren.",
            ),
        )

    if serial is None:
        return ComPortAccessInfo("missing", f"{port} — pyserial nicht verfügbar.")

    handle = None
    try:
        handle = _open_serial_handle_dtr_safe(port, timeout=0.05)
        return _store_cached_com_port_access(port, ComPortAccessInfo("available", ""))
    except ComPortBusyError as exc:
        return _store_cached_com_port_access(port, exc.access)
    except (PermissionError, serial.SerialException, OSError) as exc:
        if _serial_access_error_is_busy(exc) or port in windows_ports:
            return _store_cached_com_port_access(
                port,
                ComPortAccessInfo("busy_external", _com_port_busy_external_message(port)),
            )
        return _store_cached_com_port_access(
            port,
            ComPortAccessInfo(
                "missing",
                f"{port} nicht erreichbar ({exc}).",
            ),
        )
    finally:
        if handle is not None and getattr(handle, "is_open", False):
            safe_close_serial(handle)


def is_com_port_busy(port_name: str) -> bool:
    return describe_com_port_access(port_name).status in {
        "busy_external",
        "busy_internal",
    }


def set_live_port_module(port_name: str, module_name: str) -> None:
    norm = _normalize_port_name(port_name)
    if not norm or not module_name:
        return
    with _LIVE_PORT_LOCK:
        _LIVE_PORT_MODULES[norm] = module_name
    invalidate_com_port_access_cache(norm)


def set_live_port_identity(
    port_name: str,
    module_name: str,
    *,
    hardware_sn: str = "",
) -> None:
    norm = _normalize_port_name(port_name)
    if not norm or not module_name:
        return
    sn = normalize_hardware_serial(hardware_sn)
    with _LIVE_PORT_LOCK:
        _LIVE_PORT_MODULES[norm] = module_name
        if sn:
            _LIVE_PORT_HARDWARE_SN[norm] = sn
        else:
            _LIVE_PORT_HARDWARE_SN.pop(norm, None)


def clear_live_port_module(port_name: str) -> None:
    norm = _normalize_port_name(port_name)
    if not norm:
        return
    with _LIVE_PORT_LOCK:
        _LIVE_PORT_MODULES.pop(norm, None)
        _LIVE_PORT_HARDWARE_SN.pop(norm, None)


def clear_live_port_registry() -> None:
    """Alle Live-Port-Einträge löschen (z. B. nach Absturz ohne Bridge-Stop)."""
    with _LIVE_PORT_LOCK:
        _LIVE_PORT_MODULES.clear()
        _LIVE_PORT_HARDWARE_SN.clear()


def force_release_all_ports() -> None:
    """Alle COM-Ports freigeben (Notfall-Cleanup beim Bridge-Start).

    Panel-Hub-ACP-Sidecar bleibt erhalten — sonst COM31/COM36 „blockiert“ nach
    FenixBridge-Connect, während der Sidecar-Thread den Handle noch hält.
    """
    clear_live_port_registry()
    with _PORT_OWNER_LOCK:
        preserved = {
            port: owner
            for port, owner in _PORT_OWNERS.items()
            if owner == "panel_hub_acp"
        }
        _PORT_OWNERS.clear()
        _PORT_OWNERS.update(preserved)
        for port in list(_PORT_QUARANTINE_UNTIL.keys()):
            if port not in preserved:
                _PORT_QUARANTINE_UNTIL.pop(port, None)
    invalidate_com_port_access_cache()


def clear_stale_fenix_port_locks(port_name: str) -> None:
    """Veraltete Fenix-Bridge-Sperren entfernen (nach Stop/Timeout)."""
    port = _normalize_port_name(port_name)
    if not port:
        return
    clear_live_port_module(port)
    release_port_ownership(port, "fenix_bridge", quarantine_ms=0)
    with _PORT_OWNER_LOCK:
        _PORT_QUARANTINE_UNTIL.pop(port, None)


def prepare_port_for_hardware_diag(port_name: str) -> ComPortAccessInfo:
    """Port für HW-Diag vorbereiten — stale Locks löschen und Verfügbarkeit prüfen."""
    port = _normalize_port_name(port_name)
    if not port:
        return ComPortAccessInfo("missing", "Kein COM-Port angegeben.")

    clear_stale_fenix_port_locks(port)
    access = describe_com_port_access(port)
    if access.status == "available":
        return access

    if access.status == "busy_internal":
        clear_live_port_registry()
        release_port_ownership(port, None, quarantine_ms=0)
        with _PORT_OWNER_LOCK:
            _PORT_QUARANTINE_UNTIL.pop(port, None)
        access = describe_com_port_access(port)
    return access


def live_port_module(port_name: str) -> str | None:
    norm = _normalize_port_name(port_name)
    if not norm:
        return None
    with _LIVE_PORT_LOCK:
        return _LIVE_PORT_MODULES.get(norm)


def live_port_hardware_sn(port_name: str) -> str | None:
    norm = _normalize_port_name(port_name)
    if not norm:
        return None
    with _LIVE_PORT_LOCK:
        return _LIVE_PORT_HARDWARE_SN.get(norm)


def live_port_modules_snapshot() -> dict[str, str]:
    with _LIVE_PORT_LOCK:
        return dict(_LIVE_PORT_MODULES)


def live_port_identities_snapshot() -> dict[str, PanelProbeResult]:
    with _LIVE_PORT_LOCK:
        return {
            port: PanelProbeResult(
                panel=panel,
                hardware_sn=_LIVE_PORT_HARDWARE_SN.get(port, ""),
            )
            for port, panel in _LIVE_PORT_MODULES.items()
        }


def _prune_port_owner_state(now: float | None = None) -> None:
    stamp = time.monotonic() if now is None else now
    expired = [
        port
        for port, until in _PORT_QUARANTINE_UNTIL.items()
        if until <= stamp
    ]
    for port in expired:
        _PORT_QUARANTINE_UNTIL.pop(port, None)


def current_port_owner(port_name: str) -> str:
    norm = _normalize_port_name(port_name)
    if not norm:
        return ""
    with _PORT_OWNER_LOCK:
        _prune_port_owner_state()
        return _PORT_OWNERS.get(norm, "")


def acquire_port_ownership(
    port_name: str,
    owner: str,
    *,
    force: bool = False,
) -> tuple[bool, str]:
    norm = _normalize_port_name(port_name)
    owner_name = str(owner or "").strip()
    if not norm:
        return False, "Kein COM-Port angegeben."
    if not owner_name:
        return False, "Kein Port-Besitzer angegeben."
    with _PORT_OWNER_LOCK:
        now = time.monotonic()
        _prune_port_owner_state(now)
        current = _PORT_OWNERS.get(norm, "")
        quarantine_until = _PORT_QUARANTINE_UNTIL.get(norm, 0.0)
        if current and current != owner_name and not force:
            return False, f"{norm} wird bereits von {current} verwendet."
        if quarantine_until > now and current != owner_name and not force:
            remaining_ms = int(max(0.0, quarantine_until - now) * 1000)
            return False, (
                f"{norm} wird gerade freigegeben. "
                f"Noch ca. {remaining_ms} ms warten."
            )
        _PORT_OWNERS[norm] = owner_name
        _PORT_QUARANTINE_UNTIL.pop(norm, None)
    invalidate_com_port_access_cache(norm)
    return True, ""


def release_port_ownership(
    port_name: str,
    owner: str | None = None,
    *,
    quarantine_ms: int = DEFAULT_PORT_QUARANTINE_MS,
) -> None:
    norm = _normalize_port_name(port_name)
    owner_name = str(owner or "").strip()
    if not norm:
        return
    with _PORT_OWNER_LOCK:
        _prune_port_owner_state()
        current = _PORT_OWNERS.get(norm, "")
        if owner_name and current and current != owner_name:
            return
        _PORT_OWNERS.pop(norm, None)
        if quarantine_ms > 0:
            _PORT_QUARANTINE_UNTIL[norm] = (
                time.monotonic() + (quarantine_ms / 1000.0)
            )
        else:
            _PORT_QUARANTINE_UNTIL.pop(norm, None)
    invalidate_com_port_access_cache(norm)


def com_port_quarantine_remaining_s(port_name: str) -> float:
    """Restzeit der Port-Quarantäne in Sekunden (0 = frei)."""
    norm = _normalize_port_name(port_name)
    if not norm:
        return 0.0
    with _PORT_OWNER_LOCK:
        _prune_port_owner_state()
        until = _PORT_QUARANTINE_UNTIL.get(norm, 0.0)
    return max(0.0, until - time.monotonic())


def quarantine_stuck_port(
    port_name: str,
    *,
    seconds: float = 15.0,
    force: bool = False,
) -> None:
    """Markiert einen Port als vorübergehend blockiert (z. B. nach einem
    Hard-Open/Write-Timeout), ohne einen regulären Owner zu setzen -- verhindert,
    dass ein Aufrufer sofort erneut versucht, denselben (vermutlich auf
    Treiberebene haengenden) Port zu oeffnen.

    Wichtig: Eine bereits laufende Quarantäne wird NICHT bei jedem Retry
    verlängert (force=False) — sonst booten Panels wie RMP links/rechts in
    einer Endlosschleife „wird gerade freigegeben“.
    """
    norm = _normalize_port_name(port_name)
    if not norm:
        return
    now = time.monotonic()
    new_until = now + max(0.0, float(seconds))
    with _PORT_OWNER_LOCK:
        _PORT_OWNERS.pop(norm, None)
        current = _PORT_QUARANTINE_UNTIL.get(norm, 0.0)
        if not force and current > now:
            return
        if force:
            _PORT_QUARANTINE_UNTIL[norm] = max(current, new_until)
        else:
            _PORT_QUARANTINE_UNTIL[norm] = new_until
    invalidate_com_port_access_cache(norm)


class HardOpenTimeout(OSError):
    """Ein nativer Serial-Aufruf (open/write/flush) ist nicht innerhalb des
    erlaubten Hard-Timeouts zurueckgekehrt -- der Treiber/USB-Handle haengt
    vermutlich auf Betriebssystemebene. Erbt bewusst von OSError, damit
    bestehende "except (serial.SerialException, OSError, ...)"-Aufrufer diese
    Situation automatisch wie jeden anderen Verbindungsfehler behandeln."""


_PORT_GUARD_REGISTRY_LOCK = threading.Lock()
_PORT_WRITE_GUARDS: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()


class _PortWriteGuard:
    """Serialisiert write/flush fuer EINEN Port mit Hard-Timeout.

    Bei Timeout: Lock bleibt gehalten bis der Worker zurueckkehrt (max. +2s).
    Kein CancelIoEx — das hat auf Pro-Micro-CDC ERROR_BAD_COMMAND (winerror 22)
    und Windows-USB-„Doing“ ausgeloest.
    """

    def __init__(self, port, hard_timeout_s: float) -> None:
        self.port = port
        self.hard_timeout_s = max(0.05, float(hard_timeout_s))
        self.lock = threading.Lock()
        self.poisoned = False
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="SerialGuard")

    def run(self, func, *args, **kwargs):
        if self.poisoned:
            raise HardOpenTimeout(
                f"Serial-Port {getattr(self.port, 'port', '?')} nach "
                "Write-Hang gesperrt (kein weiterer Write)."
            )
        future = self._executor.submit(func, *args, **kwargs)
        try:
            return future.result(timeout=self.hard_timeout_s)
        except TimeoutError:
            # Lock halten bis Write zurueckkehrt — verhindert Parallel-WriteFile.
            try:
                return future.result(timeout=2.0)
            except TimeoutError:
                self.poisoned = True
                raise HardOpenTimeout(
                    f"Serial-Aufruf auf {getattr(self.port, 'port', '?')} nach "
                    f"{self.hard_timeout_s:.2f}s nicht zurueckgekehrt (Treiber haengt)."
                ) from None


def install_write_hard_timeout_guard(port, *, hard_timeout_s: float = 0.35) -> None:
    """Aktiviert den Hard-Timeout-Schutz fuer write()/flush() auf diesem Port
    (siehe _PortWriteGuard). Muss einmalig direkt nach dem Oeffnen des Ports
    aufgerufen werden -- danach nutzen guarded_write_nowait()/guarded_flush()
    automatisch diesen Schutz."""
    with _PORT_GUARD_REGISTRY_LOCK:
        _PORT_WRITE_GUARDS[port] = _PortWriteGuard(port, hard_timeout_s)


def _write_guard_for(port) -> "_PortWriteGuard | None":
    with _PORT_GUARD_REGISTRY_LOCK:
        return _PORT_WRITE_GUARDS.get(port)


def guarded_write_nowait(port, data: bytes):
    """port.write(data), aber mit Hard-Timeout falls install_write_hard_timeout_guard()
    fuer diesen Port aktiv ist -- wirft HardOpenTimeout statt fuer immer zu
    blockieren, wenn der native Write-Call auf Treiberebene haengt."""
    guard = _write_guard_for(port)
    if guard is None:
        return port.write(data)
    with guard.lock:
        return guard.run(port.write, data)


def guarded_flush(port) -> None:
    """port.flush(), aber mit demselben Hard-Timeout-Schutz wie guarded_write_nowait()
    -- flush() wartet auf das tatsaechliche Verschicken ausstehender Bytes und kann
    bei einem sterbenden Port ebenso haengen bleiben wie write()."""
    guard = _write_guard_for(port)
    if guard is None:
        port.flush()
        return
    with guard.lock:
        guard.run(port.flush)


def guarded_write_flush(port, data: bytes) -> int:
    """Synchroner write+flush unter demselben Port-Lock — fuer ACP-LED-Frames.

    guarded_write_nowait()+separater flush() kann auf einem belasteten USB-Hub
    Bytes im OS-Puffer lassen; hier wird explizit bis flush() gewartet.
    """
    guard = _write_guard_for(port)
    if guard is None:
        written = port.write(data)
        port.flush()
        return int(written or 0)
    with guard.lock:
        written = int(guard.run(port.write, data) or 0)
        guard.run(port.flush)
        return written


def guarded_in_waiting(port) -> int:
    """port.in_waiting, aber gegen denselben Lock wie guarded_write_nowait()
    synchronisiert. Die native in_waiting-Property ruft intern ClearCommError()
    direkt auf dem Handle auf -- ungesichert waere das eine Race-Condition
    gegen den dedizierten Write-Guard-Thread desselben Handles. Bewusst OHNE
    eigenen Hard-Timeout (kein Executor-Roundtrip) -- in_waiting selbst haengt
    in der Praxis nicht und wird sehr haeufig (~1ms-Takt) abgefragt."""
    guard = _write_guard_for(port)
    if guard is None:
        return int(port.in_waiting)
    with guard.lock:
        return int(port.in_waiting)


def guarded_reset_input_buffer(port) -> None:
    """port.reset_input_buffer(), synchronisiert gegen denselben Lock wie
    guarded_write_nowait() -- siehe guarded_in_waiting() fuer den Race-Grund."""
    guard = _write_guard_for(port)
    if guard is None:
        port.reset_input_buffer()
        return
    with guard.lock:
        port.reset_input_buffer()


def open_configured_serial_with_hard_timeout(
    port,
    *,
    hard_timeout_s: float = 0.6,
    allow_owner: str | None = None,
) -> None:
    """port.open() mit Hard-Timeout — nur Port-Lock (kein globaler Gate).

    open() kann im nativen Win32-Call fuer immer haengen bleiben, wenn der Port
    auf Treiberebene in einem kaputten Zustand ist. Wirft HardOpenTimeout statt
    den Aufrufer-Thread fuer immer zu blockieren; der zugrunde liegende
    Open-Versuch bleibt in diesem Fall als Orphan-Thread zurueck.
    Andere COM-Ports bleiben davon unberührt.

    allow_owner: siehe native_open_precheck — Bridge übergibt \"fenix_bridge\".
    """
    port_name = _normalize_port_name(getattr(port, "port", "") or "")
    if port_name:
        blocked = native_open_precheck(port_name, allow_owner=allow_owner)
        if blocked is not None:
            raise ComPortBusyError(blocked)

    def _do_open():
        port.open()

    port_lock = _port_open_lock(port_name) if port_name else threading.Lock()
    with port_lock:
        if port_name:
            blocked = native_open_precheck(port_name, allow_owner=allow_owner)
            if blocked is not None:
                raise ComPortBusyError(blocked)
        executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="SerialOpenGuard")
        try:
            future = executor.submit(_do_open)
            try:
                future.result(timeout=max(0.05, float(hard_timeout_s)))
            except TimeoutError:
                if port_name:
                    quarantine_stuck_port(
                        port_name,
                        seconds=_HARD_HANG_QUARANTINE_S,
                        force=True,
                    )
                raise HardOpenTimeout(
                    f"Serial-Open auf {port_name or '?'} nach "
                    f"{hard_timeout_s:.2f}s nicht zurueckgekehrt (Treiber haengt)."
                ) from None
        except (PermissionError, OSError) as exc:
            if port_name and _serial_access_error_is_busy(exc):
                info = ComPortAccessInfo(
                    "busy_external",
                    _com_port_busy_external_message(port_name),
                )
                _store_cached_com_port_access(port_name, info)
                raise ComPortBusyError(info) from exc
            raise
        finally:
            executor.shutdown(wait=False)
    if port_name:
        invalidate_com_port_access_cache(port_name)


_WINDOWS_SCAN_CACHE: tuple[float, dict, set, set] | None = None
_WINDOWS_SCAN_TTL_SECONDS = 0.0
_DIAGNOSE_CACHE: tuple[float, str] | None = None
_DIAGNOSE_CACHE_TTL_SECONDS = 20.0

_USB_SERIAL_HINTS = (
    "USB SERIAL",
    "USB-ENHANCED-SERIAL",
    "USB SERIELL",
    "CDC",
    "CH340",
    "CP210",
    "FTDI",
    "UART BRIDGE",
)


def _is_probably_builtin_port(
    port_name: str,
    *,
    hwid: str = "",
    description: str = "",
) -> bool:
    if (port_name or "").strip().upper() == "COM1":
        return True
    return _is_builtin_com_port(hwid, description)


def resolve_usb_identity(hwid: str = "", serial_number: str = "") -> str:
    """Stabile USB-ID: Seriennummer oder Windows-PNP-Instanz (z. B. 8&15588ADF&0&4)."""
    serial = (serial_number or "").strip()
    if serial:
        return serial.upper()
    pnp = (hwid or "").strip()
    if not pnp or "\\" not in pnp:
        return ""
    tail = pnp.rsplit("\\", 1)[-1].strip()
    if not tail or tail.upper().startswith("VID_"):
        return ""
    return tail.upper()


def _is_builtin_com_port(hwid: str, description: str) -> bool:
    hwid_upper = (hwid or "").upper()
    if "ACPI" in hwid_upper or "PNP0501" in hwid_upper:
        return True
    if (description or "").strip().lower() == "kommunikationsanschluss":
        return True
    return False


def _classify_serial_port(
    *,
    vid: int | None,
    pid: int | None,
    description: str,
    hwid: str,
    usb_serial: str,
    known_usb_serials: set[str],
) -> str | None:
    description_upper = description.upper()
    hwid_upper = hwid.upper()
    serial_key = usb_serial.upper()

    if _is_builtin_com_port(hwid, description):
        return None

    if serial_key and serial_key in known_usb_serials:
        if "VID_2341" in hwid_upper or "VID_1B4F" in hwid_upper:
            return "pro_micro"
        if "VID_2E8A" in hwid_upper:
            return "pico"
        return "generic"

    if (vid, pid) in MEGA_VID_PIDS:
        return "arduino_mega"
    if "MEGA 2560" in description_upper or description_upper.startswith("MEGA"):
        return "arduino_mega"
    if (vid, pid) in PRO_MICRO_VID_PIDS:
        return "pro_micro"
    if (vid, pid) in PICO_VID_PIDS:
        return "pico"
    if "PICO" in description_upper or "RP2" in description_upper:
        return "pico"
    if "ARDUINO" in description_upper or "LEONARDO" in description_upper:
        return "pro_micro"
    if "32U4" in description_upper or "SPARKFUN" in description_upper:
        return "pro_micro"
    if "MAQ" in description_upper or "PRO MICRO" in description_upper:
        return "pro_micro"
    if "VID_2E8A" in hwid_upper:
        return "pico"
    if "VID_2341" in hwid_upper or "VID_1B4F" in hwid_upper:
        return "pro_micro"
    if any(hint in description_upper for hint in _USB_SERIAL_HINTS):
        return "generic"
    return None


_RE_VID_PID = re.compile(r"VID_([0-9A-F]{4}).*PID_([0-9A-F]{4})", re.IGNORECASE)


def _parse_vid_pid_from_pnp(pnp_id: str) -> tuple[int | None, int | None]:
    match = _RE_VID_PID.search(pnp_id or "")
    if not match:
        return None, None
    try:
        return int(match.group(1), 16), int(match.group(2), 16)
    except ValueError:
        return None, None


def _run_powershell_json(script: str, *, timeout: float = 8.0) -> object | None:
    # Deaktiviert, da PowerShell-Aufrufe massive GUI-Freezes verursachen.
    return None


def _windows_scan_snapshot(*, force: bool = False) -> tuple[dict, set, set]:
    # Deaktiviert, da PowerShell-Aufrufe massive GUI-Freezes verursachen.
    # serial.tools.list_ports.comports() ist ausreichend für die Hardware-Erkennung.
    return {}, set(), set()


def windows_com_port_names(*, force: bool = False) -> set[str]:
    """Sichtbare COM-Ports — nutzt pyserial comports (PowerShell/WMI deaktiviert)."""
    if force:
        invalidate_comports_cache()
    if list_ports is None:
        return set()
    return {
        (entry.device or "").strip().upper()
        for entry in _cached_comports()
        if (entry.device or "").strip()
    }


def _windows_registry_com_ports() -> set[str]:
    _wmi, registry_ports, _names = _windows_scan_snapshot()
    return set(registry_ports)


def _windows_registry_com_ports_uncached() -> set[str]:
    if sys.platform != "win32":
        return set()
    payload = _run_powershell_json(
        r"$p = Get-ItemProperty 'HKLM:\HARDWARE\DEVICEMAP\SERIALCOMM' -ErrorAction SilentlyContinue; "
        r"if (-not $p) { '[]' } else { "
        r"$p.PSObject.Properties | Where-Object { $_.Name -notmatch '^PS' } | "
        r"ForEach-Object { $_.Value } | ConvertTo-Json -Compress }",
        timeout=4.0,
    )
    if isinstance(payload, str):
        return {payload.strip().upper()} if payload.strip() else set()
    if isinstance(payload, list):
        return {str(item).strip().upper() for item in payload if str(item).strip()}
    return set()


def _windows_get_port_names() -> set[str]:
    _wmi, _registry, port_names = _windows_scan_snapshot()
    return set(port_names)


def _windows_get_port_names_uncached() -> set[str]:
    if sys.platform != "win32":
        return set()
    payload = _run_powershell_json(
        r"[System.IO.Ports.SerialPort]::GetPortNames() | ConvertTo-Json -Compress",
        timeout=4.0,
    )
    if isinstance(payload, str):
        return {payload.strip().upper()} if payload.strip() else set()
    if isinstance(payload, list):
        return {str(item).strip().upper() for item in payload if str(item).strip()}
    return set()


def _windows_wmi_com_metadata() -> dict[str, dict[str, str | int | None]]:
    wmi_meta, _registry, _names = _windows_scan_snapshot()
    return dict(wmi_meta)


def _windows_wmi_com_metadata_uncached() -> dict[str, dict[str, str | int | None]]:
    if sys.platform != "win32":
        return {}
    # WICHTIG: PowerShell ist ZU LANGSAM und friert die GUI ein!
    # Wir deaktivieren das hier komplett, um die Performance zu retten.
    return {}


def _quick_port_openable(
    port_name: str,
    *,
    _use_access_cache: bool = True,
) -> bool:
    """Prüft ob ein COM-Port existiert — OHNE DTR zu setzen (verhindert Pro Micro Reset)."""
    if serial is None or not port_name:
        return False
    port = _normalize_port_name(port_name)
    if _use_access_cache:
        blocked = native_open_precheck(port)
        if blocked is not None:
            return False
        cached = _get_cached_com_port_access(port)
        if cached is not None:
            return cached.status == "available"
    handle = None
    try:
        handle = _open_serial_handle_dtr_safe(port, timeout=0.05)
        _store_cached_com_port_access(port, ComPortAccessInfo("available", ""))
        return True
    except ComPortBusyError:
        return False
    except (serial.SerialException, OSError, PermissionError) as exc:
        if _serial_access_error_is_busy(exc):
            _store_cached_com_port_access(
                port,
                ComPortAccessInfo("busy_external", _com_port_busy_external_message(port)),
            )
        return False
    finally:
        if handle is not None and getattr(handle, "is_open", False):
            try:
                handle.close()
            except OSError:
                pass


def _discover_openable_ports(candidates: Iterable[str], *, max_workers: int = 1) -> list[str]:
    """Sequenziell über den Native-Open-Gate — nie parallele CreateFile-Stürme."""
    pending = sorted({port.strip().upper() for port in candidates if port and port.strip()})
    if not pending:
        return []
    found: list[str] = []
    # max_workers bewusst auf 1 begrenzt (Gate + Crash-Schutz). Parameter bleibt
    # API-kompatibel, wird aber nicht mehr für Parallel-Opens genutzt.
    del max_workers
    for port in pending:
        try:
            if _quick_port_openable(port):
                found.append(port)
        except Exception:
            pass
    return found


def _collect_windows_port_candidates(*, extra_ports: Iterable[str]) -> set[str]:
    candidates = set()
    candidates.update(_windows_registry_com_ports())
    candidates.update(_windows_get_port_names())
    candidates.update(_windows_wmi_com_metadata().keys())
    candidates.update(port.strip().upper() for port in extra_ports if port and port.strip())
    return candidates


@dataclass
class SerialPortInfo:
    port: str
    description: str
    vid: int | None
    pid: int | None
    usb_serial: str
    controller: str

    @property
    def identity_key(self) -> str:
        if self.usb_serial:
            return f"usb:{self.usb_serial}"
        return f"port:{self.port}"


def _make_serial_port_info(
    port_name: str,
    *,
    description: str = "",
    hwid: str = "",
    vid: int | None = None,
    pid: int | None = None,
    usb_serial: str = "",
    known_usb_serials: set[str],
) -> SerialPortInfo | None:
    controller = _classify_serial_port(
        vid=vid,
        pid=pid,
        description=description,
        hwid=hwid,
        usb_serial=usb_serial,
        known_usb_serials=known_usb_serials,
    )
    if controller is None:
        # Robustheits-Fallback:
        # Manche USB-Seriell-Adapter liefern unvollständige VID/PID/Description
        # und wurden dadurch fälschlich als "built-in" verworfen.
        # COM3+ darf als generic weiterlaufen und wird später per Probe identifiziert.
        if not _is_builtin_com_port(hwid, description):
            controller = "generic"
        else:
            upper_port = (port_name or "").strip().upper()
            if upper_port.startswith("COM"):
                try:
                    num = int(upper_port[3:])
                except ValueError:
                    num = 0
                if num >= 3:
                    controller = "generic"
    if controller is None:
        return None
    return SerialPortInfo(
        port=port_name,
        description=description,
        vid=vid,
        pid=pid,
        usb_serial=usb_serial,
        controller=controller,
    )


def list_serial_ports(
    *,
    known_usb_serials: Iterable[str] | None = None,
    extra_ports: Iterable[str] | None = None,
    wide_fallback: bool = True,
) -> list[SerialPortInfo]:
    if list_ports is None:
        return []

    known = {serial.strip().upper() for serial in (known_usb_serials or []) if serial.strip()}
    devices: list[SerialPortInfo] = []
    seen_ports: set[str] = set()
    usb_count = 0
    # WIM/Registry Abfragen sind extrem langsam, wir deaktivieren das WMI-Backup 
    # für flüssigere Performance. comports() liefert in 99% der Fälle genug Infos.
    wmi_meta = _windows_wmi_com_metadata() if sys.platform == "win32" else {}

    for entry in _cached_comports():
        port_name = (entry.device or "").strip().upper()
        if not port_name or port_name in seen_ports:
            continue

        vid = getattr(entry, "vid", None)
        pid = getattr(entry, "pid", None)
        description = entry.description or ""
        hwid = entry.hwid or ""
        
        # Merge WMI fallback
        if port_name in wmi_meta:
            meta = wmi_meta[port_name]
            if not description:
                description = meta.get("description", "")
            if not hwid:
                hwid = meta.get("hwid", "")

        usb_serial = resolve_usb_identity(
            hwid,
            (getattr(entry, "serial_number", None) or ""),
        )

        info = _make_serial_port_info(
            port_name,
            description=description,
            hwid=hwid,
            vid=vid,
            pid=pid,
            usb_serial=usb_serial,
            known_usb_serials=known,
        )
        if info is None:
            continue

        seen_ports.add(port_name)
        devices.append(info)
        if not _is_builtin_com_port(hwid, description):
            usb_count += 1

    return devices


def safe_close_serial(handle) -> None:
    """Pro Micro: DTR/RTS vor Close niedrig — sonst USB-Reset („Doing“) + Bootloader."""
    if handle is None or not getattr(handle, "is_open", False):
        return
    try:
        handle.dsrdtr = False
        handle.rtscts = False
    except (OSError, AttributeError, TypeError):
        pass
    try:
        handle.dtr = False
        handle.rts = False
    except (OSError, AttributeError, TypeError):
        pass
    # Windows: DTR/RTS zusätzlich per EscapeCommFunction — pyserial allein
    # reicht bei manchen 32U4/CH340-Stacks nicht, Close pulst trotzdem Reset.
    try:
        import ctypes
        from ctypes import wintypes

        os_handle = getattr(handle, "_port_handle", None) or getattr(
            handle, "_handle", None
        )
        if os_handle:
            # CLRDTR=6, CLRRTS=4 (winbase.h)
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.EscapeCommFunction.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            kernel32.EscapeCommFunction.restype = wintypes.BOOL
            for code in (6, 4):
                try:
                    kernel32.EscapeCommFunction(wintypes.HANDLE(int(os_handle)), code)
                except Exception:
                    pass
    except Exception:
        pass
    try:
        time.sleep(0.08)
        handle.close()
    except Exception:
        pass


def _pro_micro_panel_firmware_confirmed(port_name: str) -> bool:
    """Strengere Prüfung als pro_micro_firmware_alive — verhindert Bootloader-Falschtreffer."""
    if pro_micro_firmware_alive(port_name, timeout=1.0):
        return True
    identity = probe_panel_identity(port_name, timeout=1.5)
    return bool(identity and identity.panel)


def _serial_line_indicates_panel_firmware(line: str) -> bool:
    from app.services.maq_ident import ident_line_indicates_panel_firmware

    if ident_line_indicates_panel_firmware(line):
        return True
    if _parse_panel_line(line):
        return True
    if '"status"' in line.lower() and '"ready"' in line.lower():
        return True
    upper = line.upper()
    if "IN1:" in upper and "IN2:" in upper:
        return True
    if "IDENT:" in upper and any(
        token in upper
        for token in ("ACP", "WXR", "MAQ", "RMP", "PED-WXR", "CTRL-WXR", "CPT_DOOR")
    ):
        return True
    return False


def serial_handle_panel_responds(handle, timeout: float = 1.0) -> bool:
    """Firmware-Probe auf bereits geöffnetem Port (Bridge hält Ownership)."""
    if handle is None or not getattr(handle, "is_open", False):
        return False
    try:
        handle.reset_input_buffer()
        handle.write(b"VER;\n")
        handle.write(b"REQ;\n")
        handle.write(b'{"probe":1}\n')
        handle.flush()
        time.sleep(0.12)
        deadline = time.monotonic() + max(0.35, timeout)
        while time.monotonic() < deadline:
            raw = handle.readline()
            if not raw:
                continue
            line = raw.decode("utf-8", errors="ignore").strip()
            if _serial_line_indicates_panel_firmware(line):
                return True
    except (serial.SerialException, OSError, PermissionError, AttributeError):
        return False
    return False


def pro_micro_firmware_alive(port_name: str, timeout: float = 1.2) -> bool:
    """True wenn Panel-Firmware auf dem Port antwortet (JSON oder Feltypaede REQ)."""
    if serial is None or not port_name or is_port_blocked_for_probe(port_name):
        return False
    access = describe_com_port_access(port_name)
    if access.status in ("busy_external", "busy_internal"):
        return False

    handle = None
    try:
        handle = _open_serial_handle_dtr_safe(port_name, timeout=0.12)
        handle.reset_input_buffer()
        handle.write(b"VER;\n")
        handle.write(b"REQ;\n")
        handle.write(b'{"probe":1}\n')
        handle.flush()
        time.sleep(0.12)
        deadline = time.monotonic() + max(0.35, timeout)
        while time.monotonic() < deadline:
            raw = handle.readline()
            if not raw:
                continue
            line = raw.decode("utf-8", errors="ignore").strip()
            if _serial_line_indicates_panel_firmware(line):
                return True
    except (serial.SerialException, OSError, PermissionError):
        return False
    finally:
        if handle is not None and getattr(handle, "is_open", False):
            safe_close_serial(handle)
    return False


def com_port_attach_blocked(
    port_name: str,
    *,
    allow_owner: str | None = None,
    ignore_access_cache: bool = False,
) -> ComPortAccessInfo | None:
    """Busy/Missing soft — kein CreateFile vor dem echten Bridge-Open.

    describe_com_port_access() öffnet kurz → DTR-Reset auf Pro Micro → USB-Ding
    und ggf. Caterina. Busy erkennt der spätere Open selbst (PermissionError).

    allow_owner: Ownership die der Connect-Pfad bewusst gesetzt hat (fenix_bridge)
    darf den Soft-Check nicht als busy_internal blockieren — sonst hängt OHP/RMP
    in „kurz belegt“, obwohl nur wir selbst reserviert haben.
    """
    port = _normalize_port_name(port_name)
    if not port:
        return ComPortAccessInfo("missing", "Kein COM-Port angegeben.")
    blocked = native_open_precheck(
        port,
        allow_owner=allow_owner,
        ignore_access_cache=ignore_access_cache,
    )
    if blocked is not None:
        return blocked
    if not ignore_access_cache:
        cached = _get_cached_com_port_access(port)
        if cached is not None and cached.status in (
            "busy_external",
            "busy_internal",
            "missing",
        ):
            return cached
    windows_ports = windows_com_port_names()
    if port not in windows_ports:
        return ComPortAccessInfo(
            "missing",
            f"{port} ist in Windows nicht sichtbar.",
        )
    return None


def _pro_micro_mode_if_port_busy(port_name: str, default: str) -> str:
    """Busy nur soft prüfen — kein CreateFile (DTR-Reset / USB-Ding)."""
    blocked = native_open_precheck(port_name)
    if blocked is not None and blocked.status in ("busy_external", "busy_internal"):
        debug_event(
            "usb.promicro.mode.exit",
            port=str(port_name),
            mode="busy",
            reason=str(blocked.status),
        )
        return "busy"
    cached = _get_cached_com_port_access(_normalize_port_name(port_name))
    if cached is not None and cached.status in ("busy_external", "busy_internal"):
        debug_event(
            "usb.promicro.mode.exit",
            port=str(port_name),
            mode="busy",
            reason=str(cached.status),
        )
        return "busy"
    return default


def pro_micro_port_mode(port_name: str, *, fast: bool = False) -> str:
    """application | bootloader | busy | missing | unknown

    fast=True: Kein blockierendes pro_micro_firmware_alive/probe — nur VID/PID.
    Muss von Bridge-Worker-Thread verwendet werden, damit kein UI-Freeze entsteht.
    Bekannte Bootloader-PID → sofort „bootloader", bekannte Application-PID →
    sofort „application", alles andere → „unknown" (wird beim nächsten Retry
    mit fast=False nochmals geprüft, z.B. vom Flasher-Tab oder Hintergrund-Thread).
    """
    #region debug-point wxr-acp-detect:port-mode-enter
    debug_event("usb.promicro.mode.enter", port=str(port_name), fast=bool(fast))
    #endregion
    if list_ports is None or not port_name:
        #region debug-point wxr-acp-detect:port-mode-unknown-preconditions
        debug_event(
            "usb.promicro.mode.exit",
            port=str(port_name),
            mode="unknown",
            reason="missing_list_ports_or_port",
        )
        #endregion
        return "unknown"
    target = port_name.strip().upper()
    vid: int | None = None
    pid: int | None = None
    for entry in _cached_comports():
        port = (entry.device or "").strip().upper()
        if port != target:
            continue
        vid = getattr(entry, "vid", None)
        pid = getattr(entry, "pid", None)
        break
    else:
        meta = _windows_wmi_com_metadata().get(target, {})
        vid = meta.get("vid")  # type: ignore[assignment]
        pid = meta.get("pid")  # type: ignore[assignment]
        if vid is None and pid is None:
            if fast:
                # Im Bridge-Worker keine blockierende Firmware-Probe — Port wird als
                # „missing" gewertet und erst beim nächsten Retry erneut versucht.
                #region debug-point wxr-acp-detect:port-mode-missing-fast
                debug_event(
                    "usb.promicro.mode.exit",
                    port=str(port_name),
                    mode="missing",
                    reason="fast_no_vid_pid",
                )
                #endregion
                return "missing"
            if _quick_port_openable(target):
                if pro_micro_firmware_alive(port_name):
                    #region debug-point wxr-acp-detect:port-mode-application-openable
                    debug_event(
                        "usb.promicro.mode.exit",
                        port=str(port_name),
                        mode="application",
                        reason="openable_alive_without_vid_pid",
                    )
                    #endregion
                    return "application"
            busy_mode = _pro_micro_mode_if_port_busy(port_name, "missing")
            if busy_mode == "busy":
                return "busy"
            #region debug-point wxr-acp-detect:port-mode-missing
            debug_event(
                "usb.promicro.mode.exit",
                port=str(port_name),
                mode="missing",
                reason="no_vid_pid_and_not_openable",
            )
            #endregion
            return "missing"

    if vid is None or pid is None:
        if fast:
            #region debug-point wxr-acp-detect:port-mode-unknown-fast-no-vidpid
            debug_event(
                "usb.promicro.mode.exit",
                port=str(port_name),
                mode="unknown",
                reason="fast_incomplete_vid_pid",
            )
            #endregion
            return "unknown"
        if _quick_port_openable(target) and pro_micro_firmware_alive(port_name):
            #region debug-point wxr-acp-detect:port-mode-application-no-vidpid
            debug_event(
                "usb.promicro.mode.exit",
                port=str(port_name),
                mode="application",
                reason="alive_without_complete_vid_pid",
            )
            #endregion
            return "application"
        #region debug-point wxr-acp-detect:port-mode-unknown-no-vidpid
        debug_event(
            "usb.promicro.mode.exit",
            port=str(port_name),
            mode="unknown",
            reason="incomplete_vid_pid",
        )
        #endregion
        return "unknown"
    if (vid, pid) in PRO_MICRO_APPLICATION_PIDS:
        #region debug-point wxr-acp-detect:port-mode-application
        debug_event(
            "usb.promicro.mode.exit",
            port=str(port_name),
            mode="application",
            vid=int(vid),
            pid=int(pid),
        )
        #endregion
        return _pro_micro_mode_if_port_busy(port_name, "application")
    if (vid, pid) in PRO_MICRO_BOOTLOADER_PIDS:
        # Echte Bootloader-PID (0x9203/0x9207/…) — kein firmware_alive-Open.
        # Früher: 0x9206 falsch als BL → Open/Close-Probe → DTR + USB-Ding.
        #region debug-point wxr-acp-detect:port-mode-bootloader
        debug_event(
            "usb.promicro.mode.exit",
            port=str(port_name),
            mode="bootloader",
            vid=int(vid),
            pid=int(pid),
            reason="bootloader_pid" + ("_fast" if fast else ""),
        )
        #endregion
        return _pro_micro_mode_if_port_busy(port_name, "bootloader")
    if (vid, pid) in PRO_MICRO_VID_PIDS:
        if pid == 0x9205:
            #region debug-point wxr-acp-detect:port-mode-application-9205
            debug_event(
                "usb.promicro.mode.exit",
                port=str(port_name),
                mode="application",
                vid=int(vid),
                pid=int(pid),
                reason="pid_9205",
            )
            #endregion
            return "application"
        if fast:
            # Im Bridge-Worker-Thread keine blockierende Firmware-Probe.
            # „unknown" → Bridge versucht es mit safe open (kein pro_micro_firmware_alive).
            #region debug-point wxr-acp-detect:port-mode-unknown-fast-known-vid
            debug_event(
                "usb.promicro.mode.exit",
                port=str(port_name),
                mode="unknown",
                vid=int(vid),
                pid=int(pid),
                reason="fast_known_vid_pid_no_probe",
            )
            #endregion
            return "unknown"
        if pro_micro_firmware_alive(port_name, timeout=1.0):
            #region debug-point wxr-acp-detect:port-mode-application-alive
            debug_event(
                "usb.promicro.mode.exit",
                port=str(port_name),
                mode="application",
                vid=int(vid),
                pid=int(pid),
                reason="alive_on_known_vid_pid",
            )
            #endregion
            return "application"
        if _pro_micro_panel_firmware_confirmed(port_name):
            #region debug-point wxr-acp-detect:port-mode-application-confirmed-known
            debug_event(
                "usb.promicro.mode.exit",
                port=str(port_name),
                mode="application",
                vid=int(vid),
                pid=int(pid),
                reason="confirmed_panel_fw_on_known_vid_pid",
            )
            #endregion
            return "application"
        #region debug-point wxr-acp-detect:port-mode-bootloader-known
        debug_event(
            "usb.promicro.mode.exit",
            port=str(port_name),
            mode="bootloader",
            vid=int(vid),
            pid=int(pid),
            reason="known_vid_pid_but_not_alive",
        )
        #endregion
        return _pro_micro_mode_if_port_busy(port_name, "bootloader")
    #region debug-point wxr-acp-detect:port-mode-unknown-final
    debug_event(
        "usb.promicro.mode.exit",
        port=str(port_name),
        mode="unknown",
        vid=int(vid),
        pid=int(pid),
        reason="unmatched_vid_pid",
    )
    #endregion
    return "unknown"


def diagnose_com_ports(*, quick: bool = False) -> tuple[list[str], str]:
    """Alle Windows-COM-Ports für Fehlermeldungen (z. B. wenn Pro Micro fehlt)."""
    global _DIAGNOSE_CACHE
    if quick:
        now = time.monotonic()
        if (
            _DIAGNOSE_CACHE is not None
            and now - _DIAGNOSE_CACHE[0] < _DIAGNOSE_CACHE_TTL_SECONDS
        ):
            return [], _DIAGNOSE_CACHE[1]

    if list_ports is None:
        return [], "pyserial nicht installiert."

    raw_lines: list[str] = []
    usb_count = 0
    for device in list_serial_ports(wide_fallback=False):
        if _is_probably_builtin_port(device.port, description=device.description):
            continue
        usb_count += 1
        vid_txt = f"{device.vid:04X}" if device.vid is not None else "????"
        pid_txt = f"{device.pid:04X}" if device.pid is not None else "????"
        label = device.description or "USB"
        raw_lines.append(f"{device.port} ({label} VID {vid_txt}:{pid_txt})")

    ghost_count = 0
    present_pro_micro = 0
    if sys.platform == "win32" and not quick:
        ghost_count = int(
            _run_powershell_json(
                r"(Get-PnpDevice -ErrorAction SilentlyContinue | "
                r"Where-Object { $_.Status -eq 'Unknown' -and $_.InstanceId -match 'VID_1B4F' }).Count",
                timeout=3.0,
            )
            or 0
        )
        present_payload = _run_powershell_json(
            r"Get-PnpDevice -PresentOnly -ErrorAction SilentlyContinue | "
            r"Where-Object { $_.InstanceId -match 'VID_1B4F' } | "
            r"Select-Object -ExpandProperty FriendlyName | ConvertTo-Json -Compress",
            timeout=3.0,
        )
        if isinstance(present_payload, str) and present_payload.strip():
            present_pro_micro = 1
        elif isinstance(present_payload, list):
            present_pro_micro = len(present_payload)

    if usb_count == 0:
        hints = [
            "Windows meldet keinen USB-COM-Port — nur den internen COM1.",
            "Pro Micro ist am USB nicht sichtbar.",
            "USB-Hub mit Datenkabel nutzen, Panel 5 s abziehen und wieder einstecken.",
            "Geräte-Manager prüfen: „Serielles USB-Gerät (COMxx)“ mit VID 1B4F.",
        ]
        if present_pro_micro > 0:
            hints.append(
                f"USB-Gerät VID 1B4F ist sichtbar ({present_pro_micro}×), "
                "aber kein COM-Treiber aktiv — Kabel/Hub wechseln oder Port neu zuweisen."
            )
        if ghost_count >= 3:
            hints.append(
                f"{ghost_count} alte COM-Einträge im System — Geräte-Manager: "
                "„Ausgeblendete Geräte anzeigen“, graue „Serielles USB-Gerät“ deinstallieren."
            )
        summary = " ".join(hints)
        if quick:
            _DIAGNOSE_CACHE = (time.monotonic(), summary)
        return raw_lines, summary
    summary = f"{usb_count} USB-COM-Port(s) gefunden."
    if quick:
        _DIAGNOSE_CACHE = (time.monotonic(), summary)
    return raw_lines, summary


def is_com_port_openable(port_name: str) -> bool:
    return _quick_port_openable(port_name)


def resolve_serial_port_device(
    port_name: str,
    *,
    known_usb_serials: Iterable[str] | None = None,
) -> SerialPortInfo | None:
    """Findet SerialPortInfo auch wenn pyserial.comports() den Port nicht liefert."""
    port = _normalize_port_name(port_name)
    if not port:
        return None

    known = {serial.strip().upper() for serial in (known_usb_serials or []) if serial.strip()}
    for device in list_serial_ports(
        known_usb_serials=known,
        extra_ports=[port],
        wide_fallback=False,
    ):
        if device.port == port:
            return device

    windows_ports = windows_com_port_names(force=True)
    wmi_meta = _windows_wmi_com_metadata()
    meta = wmi_meta.get(port, {})
    vid = meta.get("vid")  # type: ignore[assignment]
    pid = meta.get("pid")  # type: ignore[assignment]
    description = str(meta.get("description") or "USB COM")
    hwid = str(meta.get("hwid") or "")
    if (
        port not in windows_ports
        and not is_com_port_openable(port)
        and vid is None
        and pid is None
    ):
        return None

    controller = _classify_serial_port(
        vid=vid,  # type: ignore[arg-type]
        pid=pid,  # type: ignore[arg-type]
        description=description,
        hwid=hwid,
        usb_serial="",
        known_usb_serials=known,
    )
    if controller is None:
        controller = "pro_micro" if "VID_1B4F" in hwid.upper() or "VID_2341" in hwid.upper() else "generic"
    return SerialPortInfo(
        port=port,
        description=description,
        vid=vid,  # type: ignore[arg-type]
        pid=pid,  # type: ignore[arg-type]
        usb_serial="",
        controller=controller,
    )


def port_connect_hint(port_name: str) -> str | None:
    """Kurzer Hinweis wenn ein COM-Port nicht geöffnet werden kann."""
    access = describe_com_port_access(port_name)
    if access.status == "available":
        return None
    if access.message:
        return access.message
    return "COM-Port nicht erreichbar."


PANEL_ALIASES = {
    "OHP-RMP1": "RMP",
    "PED RMP": "RMP",
    "PED-RMP": "RMP",
    "CTRL-PED-ACP": "ACP",
    "PED ACP": "ACP",
    "PED-ACP": "ACP",
    "CTRL-WXR": "PED-WXR",
    "CTRL-ECAM": "PED-ECAM-SW",
    "ECAM": "PED-ECAM-SW",
    "ATC-TCAS": "ATC-TCAS",
    "PED ATC-TCAS": "ATC-TCAS",
    "PED-ATC-TCAS": "ATC-TCAS",
    "TCAS": "ATC-TCAS",
    "WXR": "PED-WXR",
    "SPEED-BRAKE": "SPEED-BRAKE",
    "SPEED BRAKE": "SPEED-BRAKE",
    "SPD-BRK": "SPEED-BRAKE",
    "SPEED": "SPEED-BRAKE",
    "HYD FUEL": "Hyd Fuel",
    "HYD FUEL OHP": "Hyd Fuel",
    "OHP-AIR-COND": "OHP-AIR-COND",
    "OHP AIR COND": "OHP-AIR-COND",
    "AIR COND": "OHP-AIR-COND",
    "AIR-COND": "OHP-AIR-COND",
    "OHP-LIGHT": "OHP-LIGHT",
    "OHP LIGHT": "OHP-LIGHT",
    "OHP_EXT_LT": "OHP-LIGHT",
    "OHP-EXT-LT": "OHP-LIGHT",
    "FLOOD-LT": "FLOOD-LT",
    "FLOOD-INTEG": "FLOOD-LT",
    "FLOOD/INTEG LT": "FLOOD-LT",
    "INT-LT": "FLOOD-LT",
    "CPT-DOOR": "CPT-DOOR",
    "CPT_DOOR": "CPT-DOOR",
    "CPT DOOR": "CPT-DOOR",
    "MIP HYD-PRS": "MIP-HYD-PRS",
    "MIP-HYD-PRS": "MIP-HYD-PRS",
    "CHRONO": "Chrono",
    "AUTOBRAKE": "Autobrake",
    "HYD-PRS": "MIP-HYD-PRS",
    "ACCU PRESS": "MIP-HYD-PRS",
    "ACCU-PRESS": "MIP-HYD-PRS",
    "ACCU_PRESS": "MIP-HYD-PRS",
    "ACP 1 CPT": "ACP",
    "ACP1 CPT": "ACP",
    "ACP CPT": "ACP",
    "ACP-1-CPT": "ACP",
    # "RMP CPT" ist die reale IDENT-Kennung der Captain-RMP-Firmware
    # (siehe firmware-rmp/RMP/RMP.ino: PANEL_IDENT = "RMP CPT, v1.8 ...").
    # War hier faelschlich auf "RMP-FO" gemappt -- dadurch wurde die Captain-
    # RMP dauerhaft als First-Officer-Board erkannt (siehe canonical_module_name
    # weiter unten fuer den zugehoerigen Zweitfehler) und auf die FO-LVars
    # gebunden, waehrend die echte FO-RMP mit denselben LVars kollidierte.
    "RMP CPT": "RMP",
    "RMP 2 CPT": "RMP-FO",
    "RMP2 CPT": "RMP-FO",
    "RMP-2": "RMP-FO",
    "RMP FO": "RMP-FO",
    "ACP FO": "ACP-FO",
    "ACP-2": "ACP-FO",
    "ACP2": "ACP-FO",
}

_PANEL_TOKEN_MAP: tuple[tuple[str, str], ...] = (
    ("MIP HYD-PRS", "MIP-HYD-PRS"),
    ("MIP-HYD-PRS", "MIP-HYD-PRS"),
    ("HYD-PRS", "MIP-HYD-PRS"),
    ("ACCU PRESS", "MIP-HYD-PRS"),
    ("ACCU-PRESS", "MIP-HYD-PRS"),
    ("CPT_DOOR", "CPT-DOOR"),
    ("CPT-DOOR", "CPT-DOOR"),
    ("CPT DOOR", "CPT-DOOR"),
    ("DOOR", "CPT-DOOR"),
    ("PED-ENG-START", "PED-ENG-START"),
    ("ENG-START", "PED-ENG-START"),
    ("PED-ECAM-SW", "PED-ECAM-SW"),
    ("CTRL-ECAM", "PED-ECAM-SW"),
    ("ATC-TCAS", "ATC-TCAS"),
    ("PED ATC-TCAS", "ATC-TCAS"),
    ("PED-WXR", "PED-WXR"),
    ("CTRL-WXR", "PED-WXR"),
    ("CTRL-PED-ACP", "ACP"),
    ("PED ACP", "ACP"),
    ("PED-ACP", "ACP"),
    ("OHP-RMP1", "RMP"),
    ("PED RMP", "RMP"),
    ("RMP", "RMP"),
    ("HYD FUEL OHP", "Hyd Fuel"),
    ("HYD FUEL", "Hyd Fuel"),
    ("OHP-AIR-COND", "OHP-AIR-COND"),
    ("OHP AIR COND", "OHP-AIR-COND"),
    ("AIR-COND", "OHP-AIR-COND"),
    ("AIR COND", "OHP-AIR-COND"),
    ("OHP-LIGHT", "OHP-LIGHT"),
    ("OHP LIGHT", "OHP-LIGHT"),
    ("OHP_EXT_LT", "OHP-LIGHT"),
    ("OHP-EXT-LT", "OHP-LIGHT"),
    ("CHRONO", "Chrono"),
    ("AUTOBRAKE", "Autobrake"),
    ("FLOOD/INTEG LT", "FLOOD-LT"),
    ("FLOOD-LT", "FLOOD-LT"),
    ("FLOOD-INTEG", "FLOOD-LT"),
    ("FELTYPAEDE", "PED-ECAM-SW"),
    ("ECAM", "PED-ECAM-SW"),
    ("TCAS", "ATC-TCAS"),
    ("ATC", "ATC-TCAS"),
    ("SPEED-BRAKE", "SPEED-BRAKE"),
    ("SPEED BRAKE", "SPEED-BRAKE"),
    ("SPD-BRK", "SPEED-BRAKE"),
    ("SPEED", "SPEED-BRAKE"),
    ("WXR", "PED-WXR"),
    ("ACP", "ACP"),
    ("MAQ", "PED-ECAM-SW"),
)

_IDENT_PANEL_RE = re.compile(r"IDENT:\s*([^;\r\n]+)", re.IGNORECASE)
_JSON_PANEL_RE = re.compile(r'"panel"\s*:\s*"([^"]+)"', re.IGNORECASE)
_HARDWARE_SN_IDENT_RE = re.compile(
    r"(?:^|[,;\s])SN:\s*([A-Za-z][A-Za-z0-9_-]*-[0-9A-Fa-f]+)",
    re.IGNORECASE,
)
_HARDWARE_SN_CFG_RE = re.compile(
    r"(?:CFG:)?SN[=:](?:LOADED|NEW|NEW_[A-Z_]+|UPGRADE_[A-Z0-9]+|OK):"
    r"([A-Za-z][A-Za-z0-9_-]*-[0-9A-Fa-f]+)",
    re.IGNORECASE,
)
_HARDWARE_SN_SET_OK_RE = re.compile(
    r"SET\s+SN:OK:\s*([A-Za-z][A-Za-z0-9_-]*-[0-9A-Fa-f]+)",
    re.IGNORECASE,
)
_EEPROM_SN_RE = re.compile(
    r"^[A-Z][A-Z0-9_]*-[0-9A-F]{6,8}$",
    re.IGNORECASE,
)


def normalize_hardware_serial(value: str) -> str:
    return (value or "").strip().upper()


def is_eeprom_hardware_serial(value: str) -> bool:
    cleaned = normalize_hardware_serial(value)
    if not cleaned:
        return False
    return bool(_EEPROM_SN_RE.match(cleaned))


def parse_hardware_serial_line(line: str) -> str:
    """EEPROM-SN aus IDENT/VER/REQ, CFG:SN:… oder SET SN:OK:… extrahieren."""
    if not line or not line.strip():
        return ""
    for pattern in (
        _HARDWARE_SN_IDENT_RE,
        _HARDWARE_SN_CFG_RE,
        _HARDWARE_SN_SET_OK_RE,
    ):
        match = pattern.search(line)
        if match:
            return normalize_hardware_serial(match.group(1))
    return ""


def normalize_panel_name(name: str) -> str:
    cleaned = name.strip()
    if not cleaned:
        return ""
    if cleaned in PANEL_ALIASES:
        return PANEL_ALIASES[cleaned]
    upper = cleaned.upper()
    for alias, module in PANEL_ALIASES.items():
        if alias.upper() == upper:
            return module
    return cleaned


def canonical_module_name(name: str) -> str:
    """Legacy-Namen (ACP 1 CPT, RMP CPT, …) auf Bridge-Module normalisieren."""
    normalized = normalize_panel_name(name)
    upper = (normalized or name or "").strip().upper()
    if not upper:
        return ""
    if upper in {"ACP", "ACP-FO", "RMP", "RMP-FO"}:
        return upper
    if "ACP" in upper:
        if any(token in upper for token in ("FO", "COPILOT", "FIRST OFFICER", "ACP2", "ACP-2", "ACP 2")):
            return "ACP-FO"
        return "ACP"
    if "RMP" in upper:
        if any(token in upper for token in ("FO", "COPILOT", "FIRST OFFICER", "RMP2", "RMP-2", "RMP 2")):
            return "RMP-FO"
        # Frueher stand hier zusaetzlich: alles was auf " CPT" endet (und nicht
        # "RMP1" enthaelt) -> "RMP-FO". Das war exakt umgekehrt: ein Board, das
        # sich als "...CPT" meldet, IST die Captain-Seite und muss "RMP" sein
        # (siehe PANEL_ALIASES weiter oben fuer den dazugehoerigen Erstfehler).
        return "RMP"
    return normalized


def panel_matches_board_module(probed_panel: str, board_module: str) -> bool:
    """Firmware meldet oft nur „RMP“/„ACP“ — passt zu CPT- und FO-Boards."""
    probed = canonical_module_name(probed_panel) or normalize_panel_name(probed_panel)
    board = canonical_module_name(board_module) or normalize_panel_name(board_module)
    if not probed or not board:
        return False
    if probed == board:
        return True
    if probed == "RMP" and board in ("RMP", "RMP-FO"):
        return True
    if probed == "ACP" and board in ("ACP", "ACP-FO"):
        return True
    # Falsch geflashte FO-Firmware auf Captain-Board (oder umgekehrt):
    # physisch dasselbe ACP-Panel — Seat trennt die Bridge per SN/Mapping.
    if probed in ("ACP", "ACP-FO") and board in ("ACP", "ACP-FO"):
        return True
    # Autobrake kann noch Feltypaede/ECAM-IDENT melden — Chrono NICHT
    # (Chrono hat eigenes IDENT „Chrono“; PED-ECAM-SW≠Chrono).
    if probed == "PED-ECAM-SW" and board == "Autobrake":
        return True
    return False


def panel_name_from_ident_text(text: str) -> str | None:
    """Panel aus IDENT-Text (BigMAQ, Feltypaede, JSON-Firmware, …)."""
    if not text or not text.strip():
        return None
    upper = text.upper()
    # Expliziter Panel-Name steht vor dem Komma — vor generischem „Feltypaede“-Token.
    head = text.split(",")[0].strip()
    if head:
        head_panel = normalize_panel_name(head)
        if head_panel and head_panel.upper() not in ("FELTYPAEDE", "MAQ"):
            return head_panel
    if "RMP" in upper and ("MAQ" in upper or "V1." in upper or "V2." in upper):
        return normalize_panel_name("RMP")
    if "CPT_DOOR" in upper or "CPT-DOOR" in upper:
        return normalize_panel_name("CPT-DOOR")
    for token, module in _PANEL_TOKEN_MAP:
        if token not in upper:
            continue
        if token == "MAQ" and "RMP" in upper:
            return normalize_panel_name("RMP")
        if token == "DOOR" and "RMP" in upper:
            continue
        return normalize_panel_name(module)
    direct = normalize_panel_name(text.strip())
    return direct or None


def is_ecam_serial_status_line(line: str) -> bool:
    """Feltypaede/BigMAQ/MAQ Text-Status (POT/IN/PUSH)."""
    upper = line.upper()
    if "IN1:" not in upper or "IN2:" not in upper:
        return False
    return any(token in upper for token in ("POT1:", "POT2:", "IN3:", "IN4:", "PUSH;"))


def invalidate_windows_scan_cache() -> None:
    global _WINDOWS_SCAN_CACHE, _DIAGNOSE_CACHE
    _WINDOWS_SCAN_CACHE = None
    _DIAGNOSE_CACHE = None


def _normalize_port_name(port_name: str) -> str:
    return port_name.strip().upper()


def parse_com_port_input(text: str) -> str:
    """Extrahiert COMxx aus Dropdown-Text oder freier Eingabe."""
    cleaned = (text or "").strip().upper()
    if not cleaned:
        return ""
    if cleaned.startswith("COM"):
        token = cleaned.split()[0].split("—")[0].split("-")[0].strip()
        if token.startswith("COM") and token[3:].isdigit():
            return token
    match = re.search(r"\bCOM\d+\b", cleaned, re.IGNORECASE)
    return match.group(0).upper() if match else ""


def begin_flash_session(port_name: str | None = None) -> None:
    """Blockiert Serial-Probes in der App, damit COM-Ports fürs Flashen frei bleiben."""
    with _FLASH_LOCK:
        global _FLASH_GLOBAL_LOCK
        if port_name:
            _FLASH_LOCKED_PORTS.add(_normalize_port_name(port_name))
        else:
            _FLASH_GLOBAL_LOCK = True


def end_flash_session(port_name: str | None = None) -> None:
    with _FLASH_LOCK:
        global _FLASH_GLOBAL_LOCK
        if port_name:
            _FLASH_LOCKED_PORTS.discard(_normalize_port_name(port_name))
        else:
            _FLASH_GLOBAL_LOCK = False
            _FLASH_LOCKED_PORTS.clear()


def is_flash_session_active() -> bool:
    with _FLASH_LOCK:
        return _FLASH_GLOBAL_LOCK or bool(_FLASH_LOCKED_PORTS)


def is_port_blocked_for_probe(port_name: str) -> bool:
    if not port_name:
        return False
    norm = _normalize_port_name(port_name)
    with _LIVE_PORT_LOCK:
        if norm in _LIVE_PORT_MODULES:
            return True
    with _PORT_OWNER_LOCK:
        _prune_port_owner_state()
        if norm in _PORT_OWNERS:
            return True
        quarantine_until = _PORT_QUARANTINE_UNTIL.get(norm, 0.0)
        if quarantine_until > time.monotonic():
            return True
    with _FLASH_LOCK:
        if _FLASH_GLOBAL_LOCK:
            return True
        return norm in _FLASH_LOCKED_PORTS


def controller_matches(board_controller: str, device: SerialPortInfo) -> bool:
    if board_controller == "arduino_mega":
        return device.controller in {"arduino_mega", "generic"}
    if board_controller == "pro_micro":
        return device.controller in {"pro_micro", "generic"}
    return device.controller in {"pico", "generic"}


def _reset_pro_micro(handle) -> None:
    try:
        handle.dtr = False
        time.sleep(0.05)
        handle.dtr = True
        time.sleep(0.05)
        handle.dtr = False
    except OSError:
        pass


def parse_panel_probe_line(line: str) -> PanelProbeResult | None:
    from app.services.maq_ident import parse_maq_ident_line

    ident = parse_maq_ident_line(line)
    if ident is not None:
        return PanelProbeResult(
            panel=ident.panel,
            hardware_sn=ident.hardware_sn,
            firmware_version=ident.firmware_version,
            firmware_family=ident.firmware_family,
            is_maq=ident.is_maq,
        )
    if '"panel"' in line.lower() or '"status"' in line.lower():
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            payload = None
        if isinstance(payload, dict):
            panel = normalize_panel_name(str(payload.get("panel", "")))
            if panel:
                hardware_sn = normalize_hardware_serial(
                    str(payload.get("sn") or payload.get("SN") or "")
                )
                fw = str(payload.get("fw") or payload.get("version") or "").strip()
                return PanelProbeResult(
                    panel=panel,
                    hardware_sn=hardware_sn,
                    firmware_version=fw,
                )
    panel = _parse_panel_line(line)
    if not panel:
        return None
    hardware_sn = parse_hardware_serial_line(line)
    return PanelProbeResult(panel=panel, hardware_sn=hardware_sn)


def _parse_panel_line(line: str) -> str | None:
    if not line or not line.strip():
        return None

    if '"panel"' in line.lower():
        json_match = _JSON_PANEL_RE.search(line)
        if json_match:
            panel = normalize_panel_name(json_match.group(1))
            if panel:
                return panel
        if '"ready"' in line.lower():
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                payload = None
            if isinstance(payload, dict):
                panel = normalize_panel_name(str(payload.get("panel", "")))
                if panel:
                    return panel

    upper = line.upper()
    lower = line.lower()
    if "IDENT:" in upper:
        ident_match = _IDENT_PANEL_RE.search(line)
        if ident_match:
            panel = panel_name_from_ident_text(ident_match.group(1))
            if panel:
                return panel

    if is_ecam_serial_status_line(line):
        return "PED-ECAM-SW"

    if upper.startswith("PUSH;") and "IN1:" in upper and "IN2:" in upper:
        return "PED-ECAM-SW"

    if "IN1:" in upper and "IN2:" in upper:
        if "A0:" in upper:
            return "CPT-DOOR"
        if "RT1:" in upper or "RT2:" in upper:
            return "RMP"
        if "POT1:" not in upper and "IN3:" not in upper:
            if '"panel"' in lower and '"rmp"' in lower:
                return "RMP"

    if re.match(r"^MUX\d+:", line.strip(), re.IGNORECASE):
        return "ACP"

    return None


def probe_panel_identity(
    port_name: str,
    timeout: float = 2.0,
    *,
    soft_reset: bool = False,
) -> PanelProbeResult | None:
    #region debug-point wxr-acp-detect:probe-enter
    debug_event(
        "usb.panel_probe.enter",
        port=str(port_name),
        timeout=float(timeout),
        soft_reset=bool(soft_reset),
    )
    #endregion
    if serial is None or not port_name:
        #region debug-point wxr-acp-detect:probe-exit-no-serial
        debug_event(
            "usb.panel_probe.exit",
            port=str(port_name),
            outcome="no_serial_or_port",
        )
        #endregion
        return None
    if is_port_blocked_for_probe(port_name):
        #region debug-point wxr-acp-detect:probe-exit-blocked
        debug_event(
            "usb.panel_probe.exit",
            port=str(port_name),
            outcome="blocked",
        )
        #endregion
        return None
    blocked = native_open_precheck(port_name)
    if blocked is not None:
        debug_event(
            "usb.panel_probe.exit",
            port=str(port_name),
            outcome="precheck_blocked",
            status=str(blocked.status),
        )
        return None

    handle = None
    best: PanelProbeResult | None = None
    try:
        # Native Open ausschliesslich über den Gatekeeper (kein paralleles CreateFile).
        handle = _open_serial_handle_dtr_safe(port_name, timeout=0.12)
        if handle is None:
            return None
        if soft_reset:
            _reset_pro_micro(handle)
            time.sleep(1.35)
        else:
            handle.reset_input_buffer()

        try:
            handle.write(b"VER;\n")
            handle.write(b"REQ;\n")
            handle.write(b'{"probe":1}\n')
            handle.flush()
        except OSError:
            pass
        time.sleep(0.45)
        deadline = time.monotonic() + timeout
        ident_deadline = time.monotonic() + min(timeout, 1.0)
        while time.monotonic() < deadline:
            raw = handle.readline()
            if not raw:
                if time.monotonic() < ident_deadline:
                    try:
                        handle.write(b"REQ;\n")
                        handle.flush()
                    except OSError:
                        pass
                continue
            line = raw.decode("utf-8", errors="ignore").strip()
            if not line:
                continue
            #region debug-point wxr-acp-detect:probe-line
            debug_event(
                "usb.panel_probe.line",
                port=str(port_name),
                line=str(line[:160]),
            )
            #endregion
            parsed = parse_panel_probe_line(line)
            if parsed is None:
                continue
            if parsed.hardware_sn:
                #region debug-point wxr-acp-detect:probe-exit-hw-sn
                debug_event(
                    "usb.panel_probe.exit",
                    port=str(port_name),
                    outcome="hardware_sn",
                    panel=str(parsed.panel),
                    hardware_sn=str(parsed.hardware_sn),
                )
                #endregion
                return parsed
            if best is None:
                best = parsed
    except ComPortBusyError as exc:
        debug_event(
            "usb.panel_probe.exit",
            port=str(port_name),
            outcome="busy",
            status=str(exc.access.status),
        )
        return None
    except AttributeError as exc:
        # pyserial serialwin32: _overlapped_read ist None → … has no attribute 'hEvent'
        # typisch wenn Bridge denselben COM parallel öffnet/schließt.
        debug_event(
            "usb.panel_probe.exit",
            port=str(port_name),
            outcome="overlapped_race",
            error=str(exc),
        )
        return None
    except (serial.SerialException, OSError, PermissionError) as exc:
        if _serial_access_error_is_busy(exc):
            # Soft-Cache statt Quarantäne — sonst blockieren Probes die Bridge-Attaches.
            norm = _normalize_port_name(port_name)
            if norm:
                _store_cached_com_port_access(
                    norm,
                    ComPortAccessInfo(
                        "busy_external",
                        f"{norm} ist belegt (Probe).",
                    ),
                )
        #region debug-point wxr-acp-detect:probe-exit-exception
        debug_event(
            "usb.panel_probe.exit",
            port=str(port_name),
            outcome="exception",
            error=str(exc),
        )
        #endregion
        return None
    finally:
        if handle and getattr(handle, "is_open", False):
            safe_close_serial(handle)
    #region debug-point wxr-acp-detect:probe-exit-final
    debug_event(
        "usb.panel_probe.exit",
        port=str(port_name),
        outcome="best" if best is not None else "none",
        panel=str(best.panel) if best is not None else "",
        hardware_sn=str(best.hardware_sn) if best is not None else "",
    )
    #endregion
    return best


def probe_panel_name(
    port_name: str,
    timeout: float = 2.0,
    *,
    soft_reset: bool = False,
) -> str | None:
    identity = probe_panel_identity(
        port_name,
        timeout=timeout,
        soft_reset=soft_reset,
    )
    return identity.panel if identity else None


def _parse_atc_firmware_line(line: str) -> str | None:
    if not line:
        return None
    upper = line.upper()
    if "IDENT:" in upper and "ATC" in upper:
        return "maq"
    if '"STATUS"' in upper and '"READY"' in upper:
        return "json"
    if '"PANEL"' in upper and "ATC" in upper:
        return "json"
    if "IN1:" in upper and "IN2:" in upper:
        return "maq"
    panel = _parse_panel_line(line)
    if panel and normalize_panel_name(panel) == "ATC-TCAS":
        return "json"
    return None


def read_atc_firmware_mode_from_port(handle, timeout: float = 2.5) -> str | None:
    """Liest ATC-Firmware-Modus von einem bereits geöffneten COM-Port."""
    if handle is None or not getattr(handle, "is_open", False):
        return None
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            raw = handle.readline()
        except (serial.SerialException, OSError, PermissionError):
            return None
        if not raw:
            continue
        line = raw.decode("utf-8", errors="ignore").strip()
        mode = _parse_atc_firmware_line(line)
        if mode:
            return mode
    return None


def detect_atc_firmware_mode(port_name: str, timeout: float = 2.5) -> str | None:
    """Erkennt ATC-Firmware: 'maq' (ATC.ino), 'json' (Fenix FW 2.x) oder None."""
    if serial is None or not port_name or is_port_blocked_for_probe(port_name):
        return None
    if native_open_precheck(port_name) is not None:
        return None

    handle = None
    try:
        handle = _open_serial_handle_dtr_safe(port_name, timeout=0.12)
        if handle is None:
            return None
        handle.reset_input_buffer()
        handle.write(b"REQ;\nVER;\n")
        handle.write(b'{"probe":1}\n')
        handle.flush()
        return read_atc_firmware_mode_from_port(handle, timeout=timeout)
    except ComPortBusyError:
        return None
    except (serial.SerialException, OSError, PermissionError) as exc:
        if _serial_access_error_is_busy(exc):
            norm = _normalize_port_name(port_name)
            if norm:
                _store_cached_com_port_access(
                    norm,
                    ComPortAccessInfo(
                        "busy_external",
                        f"{norm} ist belegt (Firmware-Probe).",
                    ),
                )
        return None
    finally:
        if handle and getattr(handle, "is_open", False):
            safe_close_serial(handle)
