from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

_log = logging.getLogger(__name__)

from PySide6.QtCore import QObject, QTimer, Signal

from app.models.hardware import HardwareConfig
from app.models.pcb import PcbBoard
from app.runtime_paths import pcbs_json_path
from app.services.app_runtime import debug_event
from app.services import serial_devices as _serial_devices
from app.services.serial_devices import (
    SerialPortInfo,
    canonical_module_name,
    controller_matches,
    current_port_owner,
    invalidate_windows_scan_cache,
    is_eeprom_hardware_serial,
    is_flash_session_active,
    is_port_blocked_for_probe,
    list_serial_ports,
    normalize_hardware_serial,
    normalize_panel_name,
    panel_matches_board_module,
    probe_panel_identity,
    is_com_port_busy,
    port_connect_hint,
    pro_micro_firmware_alive,
    pro_micro_port_mode,
    resolve_serial_port_device,
    usb_topology_hub_prefix,
    usb_topology_serials_match,
)
from app.services.usb_device_registry import module_for_device, reload_usb_registry

PROBE_TIMEOUT_SECONDS = 1.5
AUTO_PROBE_TIMEOUT_SECONDS = 1.5
HOT_PLUG_PROBE_TIMEOUT = 1.2
VERIFY_TIMEOUT_SECONDS = 1.2
VERIFY_CACHE_TTL_SECONDS = 45.0
BOOTLOADER_BIND_MODULES = frozenset(
    {
        "PED-WXR",
        "PED-ECAM-SW",
        "ATC-TCAS",
        "RMP",
        "RMP-FO",
        "SPEED-BRAKE",
        "MIP-HYD-PRS",
    }
)
SAVE_DEBOUNCE_SECONDS = 0.45
PORTS_CACHE_TTL_SECONDS = 2.0
PORTS_CACHE_TTL_IDLE_SECONDS = 5.0
# COM-Ports flackern unter Windows kurz in comports() — ohne Grace/Sticky
# räumt sync_disconnects die Zuordnung ab und die UI zeigt „Ports weg“.
PORT_ABSENT_GRACE_SECONDS = 25.0
PORT_SEEN_STICKY_SECONDS = 45.0

LEGACY_MODULE_NAMES = {
    "OHP-RMP1": "RMP",
    "CTRL-PED-ACP": "ACP",
    "ACP 1 CPT": "ACP",
    "ACP1 CPT": "ACP",
    "ACP CPT": "ACP",
    "RMP CPT": "RMP",
    "RMP 2 CPT": "RMP-FO",
    "RMP2 CPT": "RMP-FO",
}


@dataclass
class SerialScanRow:
    port: str
    description: str
    usb_serial: str
    controller: str
    panel: str = ""
    hardware_sn: str = ""
    firmware: str = ""
    status: str = "visible"  # visible | busy | ok | no_reply
    assigned_board_id: str = ""
    assigned_board_name: str = ""
    suggested_board_id: str = ""


@dataclass
class SerialScanSaveItem:
    port: str
    usb_serial: str
    controller: str
    panel_name: str
    board_id: str = ""
    create_new: bool = False


class PcbManager(QObject):
    boards_changed = Signal()
    com_port_migrated = Signal(str, str, str)  # board label, old COM, new COM
    scan_started = Signal()
    scan_finished = Signal()
    _scan_complete = Signal()

    def __init__(self, storage_path: str | Path | None = None) -> None:
        super().__init__()
        self._storage_path = Path(storage_path or pcbs_json_path())
        self._boards: list[PcbBoard] = []
        self._refresh_lock = threading.Lock()
        self._verify_cache: dict[str, tuple[str, str, str, float]] = {}
        self._ports_cache: tuple[list[SerialPortInfo], float] | None = None
        self._save_timer: threading.Timer | None = None
        self._save_lock = threading.Lock()
        self._scan_running = False
        self._scan_pending = False
        self._scan_pending_args: tuple[bool, bool, bool, bool] | None = None
        self._last_scan_at = 0.0
        self._bridge_active_board_ids: set[str] = set()
        self._pending_mark_online: set[str] = set()
        self._sim_connected = False
        self._missing_port_warned_at: dict[str, float] = {}
        self._port_absent_since: dict[str, float] = {}
        self._recently_seen_ports: dict[str, float] = {}
        self._probe_skip_modules: frozenset[str] = frozenset()
        self._scan_complete.connect(self._on_scan_finished)
        self._load()
        self._migrate_legacy_names()

    def set_probe_skip_modules(self, modules: set[str] | frozenset[str]) -> None:
        """Panel-Hub: ACP-Sidecar hält COM — PCB darf diese Module nicht per Probe öffnen."""
        self._probe_skip_modules = frozenset(
            str(m).strip().upper() for m in modules if str(m).strip()
        )

    @property
    def bridge_active_board_ids(self) -> frozenset[str]:
        return frozenset(self._bridge_active_board_ids)

    @property
    def sim_connected(self) -> bool:
        return self._sim_connected

    @property
    def boards(self) -> list[PcbBoard]:
        return list(self._boards)

    @property
    def is_scanning(self) -> bool:
        return self._scan_running

    @property
    def last_scan_at(self) -> float:
        return self._last_scan_at

    def cancel_pending_refresh(self) -> None:
        self._scan_pending = False

    def wait_until_idle(self, timeout: float = 12.0) -> bool:
        deadline = time.monotonic() + max(0.5, timeout)
        while self._scan_running and time.monotonic() < deadline:
            time.sleep(0.08)
        return not self._scan_running

    def register_from_hardware(
        self,
        config: HardwareConfig,
        *,
        refresh: bool = False,
        display_name: str = "",
    ) -> PcbBoard:
        existing = self._find_by_source(config.source_file)
        module_name = normalize_panel_name(config.module_name)
        if existing is None and module_name:
            for board in self._boards:
                if (
                    board.module_name == module_name
                    and board.controller == config.controller
                ):
                    existing = board
                    break
        if existing:
            existing.module_name = module_name
            existing.device_count = len(config.devices)
            existing.controller = config.controller
            if display_name and (
                not existing.name.strip()
                or existing.name.strip() == existing.module_name.strip()
            ):
                existing.name = display_name
            board = existing
        else:
            board = PcbBoard.from_hardware(config)
            board.module_name = module_name
            if display_name:
                board.name = display_name
            self._boards.append(board)

        if refresh:
            self.request_refresh(auto_identify=True)
        else:
            self._schedule_save()
        self.boards_changed.emit()
        return board

    def ensure_board_for_module(
        self,
        module_name: str,
        *,
        display_name: str = "",
        source_file: str = "",
        controller: str = "pro_micro",
        device_count: int = 0,
    ) -> PcbBoard:
        module_name = normalize_panel_name(module_name)
        for board in self._boards:
            if board.module_name == module_name:
                if display_name and (not board.name.strip() or board.name == board.module_name):
                    board.name = display_name
                    self._schedule_save()
                    self.boards_changed.emit()
                return board

        board = PcbBoard(
            id=str(uuid.uuid4()),
            name=display_name or module_name,
            module_name=module_name,
            source_file=source_file,
            device_count=device_count,
            module_serial=module_name,
            controller=controller,
        )
        self._boards.append(board)
        self._schedule_save()
        self.boards_changed.emit()
        return board

    def get_board(self, board_id: str) -> PcbBoard | None:
        return self._find_by_id(board_id)

    def persist_module_serial(self, board_id: str, hardware_sn: str) -> None:
        """EEPROM-SN aus Firmware-IDENT dauerhaft speichern (pcbs.json)."""
        board = self._find_by_id(board_id)
        if board is None:
            return
        sn = normalize_hardware_serial(hardware_sn)
        if not sn or not is_eeprom_hardware_serial(sn):
            return
        if normalize_hardware_serial(board.module_serial) == sn:
            return
        board.module_serial = sn
        self._clear_hardware_sn_from_other_boards(board, sn)
        self._schedule_save()
        self.boards_changed.emit()

    def rename_board(self, board_id: str, new_name: str) -> bool:
        board = self._find_by_id(board_id)
        cleaned = new_name.strip()
        if board is None or not cleaned:
            return False
        board.name = cleaned
        self._schedule_save(flush=True)
        self.boards_changed.emit()
        return True

    def remove_board(self, board_id: str) -> bool:
        before = len(self._boards)
        self._boards = [board for board in self._boards if board.id != board_id]
        if len(self._boards) == before:
            return False
        self._schedule_save(flush=True)
        self.boards_changed.emit()
        return True

    def available_ports(self, controller: str | None = None) -> list[SerialPortInfo]:
        ports = self._list_ports_cached()
        if controller is None:
            return ports
        return [port for port in ports if controller_matches(controller, port)]

    def discover_serial_ports(
        self,
        *,
        probe: bool = True,
        bridge_running: bool = False,
    ) -> list[SerialScanRow]:
        """Alle sichtbaren COM-Ports — optional mit Firmware-Probe."""
        from app.services.serial_devices import invalidate_windows_scan_cache

        invalidate_windows_scan_cache()
        self._ports_cache = None
        devices = self._list_ports_cached()
        rows: list[SerialScanRow] = []
        live = _serial_devices.live_port_modules_snapshot()

        for device in devices:
            assigned = self._board_for_port(device.port)
            panel = ""
            hardware_sn = ""
            firmware = ""
            status = "visible"
            suggested_id = ""

            if assigned:
                suggested_id = assigned.id

            if probe:
                if bridge_running and device.port in live:
                    status = "busy"
                elif is_com_port_busy(device.port):
                    status = "busy"
                else:
                    identity = self._probe_port_identity(
                        device.port,
                        AUTO_PROBE_TIMEOUT_SECONDS,
                    )
                    if identity:
                        panel = identity.panel
                        hardware_sn = identity.hardware_sn
                        firmware = identity.firmware_version
                        status = "ok"
                        suggested = self._suggest_board_for_scan(
                            device,
                            panel,
                            hardware_sn,
                        )
                        if suggested is not None:
                            suggested_id = suggested.id
                    elif status != "busy":
                        status = "no_reply"

            if not suggested_id and assigned is None:
                suggested = self._suggest_board_for_scan(device, panel, hardware_sn)
                if suggested is not None:
                    suggested_id = suggested.id

            rows.append(
                SerialScanRow(
                    port=device.port,
                    description=device.description,
                    usb_serial=device.usb_serial,
                    controller=device.controller,
                    panel=panel,
                    hardware_sn=hardware_sn,
                    firmware=firmware,
                    status=status,
                    assigned_board_id=assigned.id if assigned else "",
                    assigned_board_name=assigned.name if assigned else "",
                    suggested_board_id=suggested_id,
                )
            )
        return rows

    def apply_serial_scan(
        self,
        items: list[SerialScanSaveItem],
        *,
        mapping_sources: dict[str, str] | None = None,
    ) -> list[tuple[bool, str]]:
        """COM-Zuordnungen aus dem Serial-Scan speichern."""
        results: list[tuple[bool, str]] = []
        sources = mapping_sources or {}
        for item in items:
            board_id = item.board_id
            if item.create_new and item.panel_name:
                board = self.ensure_board_for_module(
                    item.panel_name,
                    controller=item.controller or "pro_micro",
                    source_file=sources.get(item.panel_name, ""),
                )
                board_id = board.id
            if not board_id:
                results.append((False, f"{item.port}: kein Ziel-Panel gewählt"))
                continue
            ok, msg = self.assign_serial_port(
                board_id,
                item.port,
                item.usb_serial,
            )
            if not ok:
                ok, msg = self.force_bind_port(
                    board_id,
                    item.port,
                    usb_serial=item.usb_serial,
                )
            results.append((ok, msg))
        if items:
            self._schedule_save(flush=True)
            self.boards_changed.emit()
        return results

    def _board_for_port(self, port_name: str) -> PcbBoard | None:
        cleaned = (port_name or "").strip().upper()
        if not cleaned:
            return None
        for board in self._boards:
            if (board.serial_port or "").strip().upper() == cleaned:
                return board
        return None

    def _suggest_board_for_scan(
        self,
        device: SerialPortInfo,
        panel: str,
        hardware_sn: str,
    ) -> PcbBoard | None:
        panel = normalize_panel_name(panel)
        if hardware_sn and is_eeprom_hardware_serial(hardware_sn):
            match = self._find_board_by_hardware_sn(hardware_sn, panel_name=panel)
            if match is not None:
                return match
        if panel:
            typed = [board for board in self._boards if board.module_name == panel]
            if len(typed) == 1:
                return typed[0]
            unbound = [
                board
                for board in typed
                if not board.usb_connected or not board.serial_port
            ]
            if len(unbound) == 1:
                return unbound[0]
        for board in self._boards:
            if board.usb_connected and board.serial_port:
                continue
            if panel and board.module_name == panel:
                return board
            if controller_matches(board.controller, device):
                if not board.serial_port:
                    return board
        return None

    def has_unidentified_ports(self) -> bool:
        assigned = {
            board.serial_port
            for board in self._boards
            if board.usb_connected and board.serial_port
        }
        for device in self._list_ports_cached():
            if device.port in assigned:
                continue
            if not any(controller_matches(board.controller, device) for board in self._boards):
                continue
            return True
        return False

    def request_refresh(
        self,
        *,
        auto_identify: bool = True,
        phased: bool = False,
        bridge_running: bool = False,
        bridge_live_only: bool = False,
    ) -> bool:
        if is_flash_session_active():
            return False
        # Wenn bereits ein Scan läuft, nicht blockieren.
        if self._scan_running:
            self._scan_pending_args = (auto_identify, phased, bridge_running, bridge_live_only)
            return False
        if auto_identify and bridge_running and not bridge_live_only:
            # Bridge versucht selbst aktiv, ihre Boards zu verbinden — auch wenn
            # noch KEIN Port "live" ist (z. B. mitten in einer Verbindungs-Retry-
            # Schleife nach einem Neustart)! Vorher hing diese Bedingung
            # zusaetzlich an live_port_modules_snapshot() (nur "irgendwas ist
            # schon verbunden") — genau in der kritischen Phase, in der ALLE
            # Boards noch um die Verbindung ringen (also nichts live ist), blieb
            # dieses Flag also False und PCBManager fing an, GENAU DIESELBEN
            # COM-Ports zusaetzlich invasiv zu proben (oeffnen+schreiben+lesen)
            # wie die Bridge selbst. Diese Doppel-Proberei war live beobachtbar
            # (siehe bridge_run.log): PCBManager las erfolgreich "EEPROM-SN ... "
            # von einem Board, waehrend die Bridge das SELBE Board im selben
            # Moment als "im Bootloader" meldete -- ein reiner Kontention-
            # Fehlalarm durch zwei gleichzeitige Serial-Zugriffe, kein echtes
            # Bootloader-Problem. Kein volles Proben mehr, solange die Bridge
            # laeuft (nur neue/unbekannte Ports via bridge_live_only).
            auto_identify = False
        debug_event(
            "pcb.refresh.requested",
            auto_identify=bool(auto_identify),
            phased=bool(phased),
            bridge_running=bool(bridge_running),
            bridge_live_only=bool(bridge_live_only),
            scan_running=bool(self._scan_running),
        )
        self._scan_running = True
        self.scan_started.emit()

        def _run_scan():
            try:
                if not bridge_running:
                    from app.services.serial_devices import clear_live_port_registry

                    clear_live_port_registry()
                self._ports_cache = None
                self.sync_disconnects(emit=False)
                if bridge_running:
                    # _reconcile_by_live_bridge() ist rein passiv (liest nur die
                    # von der Bridge selbst schon veroeffentlichte Live-Registry,
                    # kein eigener Serial-I/O) -- die MUSS auch laufen, wenn
                    # auto_identify oben wegen bridge_running=True auf False
                    # gesetzt wurde, sonst erfaehrt PCBManager nie, welche Boards
                    # die Bridge inzwischen erfolgreich verbunden hat.
                    self._reconcile_by_live_bridge(self._list_ports_cached())
                if auto_identify:
                    devices = self._list_ports_cached()
                    live_ports = _serial_devices.live_port_modules_snapshot()
                    if not bridge_running:
                        self._reconcile_by_live_bridge(devices)
                    self._reconcile_last_serial_ports(devices)
                    needs_probe = self._needs_port_probe(devices, live_ports)
                    needs_eeprom = self._boards_missing_com_assignment()
                    if needs_probe or needs_eeprom:
                        self._reconcile_by_hardware_sn(devices)
                        if needs_probe:
                            self._reconcile_by_usb_serial(devices)
                            self._reconcile_by_usb_id(devices)
                            self._reconcile_ports_by_probe(
                                devices,
                                probe_timeout=AUTO_PROBE_TIMEOUT_SECONDS,
                                only_unassigned=bridge_live_only,
                            )
                    self._dedupe_serial_port_assignments()
                self._scan_complete.emit()
            except Exception as exc:
                # hEvent/NoneType = pyserial-Race (Probe vs. Bridge-Open) — kein Crash
                _log.error("Scan-Fehler: %s", exc, exc_info=True)
                self._scan_complete.emit()

        threading.Thread(target=_run_scan, daemon=True).start()
        return True

    def _on_scan_finished(self) -> None:
        """Scan abgeschlossen - UI-Update im Hauptthread."""
        self._scan_running = False
        self._last_scan_at = time.monotonic()
        self.scan_finished.emit()
        if self._scan_pending_args:
            args = self._scan_pending_args
            self._scan_pending_args = None
            self.request_refresh(
                auto_identify=args[0],
                phased=args[1],
                bridge_running=args[2],
                bridge_live_only=args[3],
            )

    def request_bridge_reconcile(self) -> bool:
        return self.request_refresh(
            auto_identify=True,
            bridge_running=True,
            bridge_live_only=True,
        )

    def _port_is_bootloader(self, port: str, *, fast: bool = True) -> bool:
        cleaned = (port or "").strip()
        if not cleaned:
            return False
        mode = pro_micro_port_mode(cleaned, fast=fast)
        if mode == "bootloader":
            return True
        if fast and mode == "unknown":
            return pro_micro_port_mode(cleaned, fast=False) == "bootloader"
        return False

    def _board_bootloader_pending(self, board: PcbBoard, port: str | None = None) -> bool:
        if normalize_panel_name(board.module_name) not in BOOTLOADER_BIND_MODULES:
            return False
        check_port = (port or board.serial_port or "").strip()
        return bool(check_port) and self._port_is_bootloader(check_port, fast=True)

    def _find_device_by_usb_topology(
        self,
        board: PcbBoard,
        devices: list[SerialPortInfo],
    ) -> SerialPortInfo | None:
        """Gleiches USB-Gerät auf neuem COM — exakt oder Hub-Prefix (&0&N)."""
        board_usb = (board.usb_serial or "").strip().upper()
        if not board_usb or "&" not in board_usb:
            return None
        exact = [
            device
            for device in devices
            if (device.usb_serial or "").strip().upper() == board_usb
            and controller_matches(board.controller, device)
        ]
        if len(exact) == 1:
            return exact[0]
        hub = usb_topology_hub_prefix(board_usb)
        if not hub:
            return None
        hub_matches = [
            device
            for device in devices
            if usb_topology_hub_prefix((device.usb_serial or "")) == hub
            and controller_matches(board.controller, device)
        ]
        if not hub_matches:
            return None
        if len(hub_matches) == 1:
            return hub_matches[0]
        last = (
            (board.last_serial_port or board.serial_port or "").strip().upper()
        )
        if last:
            for device in hub_matches:
                if (device.port or "").strip().upper() == last:
                    return device
        current = (board.serial_port or "").strip().upper()
        for device in hub_matches:
            if (device.port or "").strip().upper() == current:
                return device
        return None

    def _apply_board_port_migration(
        self,
        board: PcbBoard,
        device: SerialPortInfo,
    ) -> bool:
        old_port = (board.serial_port or "").strip()
        new_port = (device.port or "").strip()
        if not new_port or old_port.upper() == new_port.upper():
            return False
        other = self._board_on_port(new_port)
        if other is not None and other.id != board.id:
            return False
        board.last_serial_port = old_port or board.last_serial_port
        board.serial_port = new_port
        if device.usb_serial:
            board.usb_serial = device.usb_serial
        board.usb_connected = True
        if old_port:
            self._verify_cache.pop(old_port, None)
        label = (board.name or board.module_name or board.id or "?").strip()
        _log.info(
            "[PCBManager] COM-Migration: %s %s → %s",
            label,
            old_port or "?",
            new_port,
        )
        self.com_port_migrated.emit(label, old_port or "?", new_port)
        return True

    def _reconcile_com_renumbering(
        self,
        devices: list[SerialPortInfo],
    ) -> bool:
        """Windows hat COM-Nummern geändert — Zuordnung per USB-Topologie aktualisieren."""
        changed = False
        for board in self._boards:
            device = self._find_device_by_usb_topology(board, devices)
            if device is None:
                continue
            current = (board.serial_port or "").strip()
            if not current or current.upper() == (device.port or "").strip().upper():
                if device.usb_serial and (
                    (board.usb_serial or "").strip().upper()
                    != (device.usb_serial or "").strip().upper()
                ):
                    board.usb_serial = device.usb_serial
                    changed = True
                continue
            if self._apply_board_port_migration(board, device):
                changed = True
        return changed

    def sync_disconnects(self, *, emit: bool = True) -> bool:
        devices = self._list_ports_cached()
        now = time.monotonic()
        available = {device.port for device in devices}
        for port in available:
            self._recently_seen_ports[port] = now
        # Kurze comports()-Löcher: Port gilt weiter als sichtbar.
        sticky = {
            port
            for port, seen_at in list(self._recently_seen_ports.items())
            if now - seen_at <= PORT_SEEN_STICKY_SECONDS
        }
        stale_sticky = [
            port
            for port, seen_at in self._recently_seen_ports.items()
            if now - seen_at > PORT_SEEN_STICKY_SECONDS
        ]
        for port in stale_sticky:
            self._recently_seen_ports.pop(port, None)
        effective_available = available | sticky

        changed = self._reconcile_com_renumbering(devices)

        by_usb_serial: dict[str, SerialPortInfo] = {}
        for device in devices:
            key = (device.usb_serial or "").strip().upper()
            if key:
                by_usb_serial[key] = device

        for board in self._boards:
            if not board.usb_connected:
                self._port_absent_since.pop(board.id, None)
                continue

            port_key = (board.serial_port or "").strip().upper()

            # Port kurz nicht in comports() — Grace, nicht sofort offline.
            if port_key and port_key not in effective_available:
                # Bridge hält den Port offen → Zuordnung NIEMALS verwerfen
                # (sonst fliegen COMs aus der Hub-UI, obwohl Panel live ist).
                if (
                    _serial_devices.live_port_module(port_key)
                    or current_port_owner(port_key) == "fenix_bridge"
                ):
                    self._port_absent_since.pop(board.id, None)
                    if not board.usb_connected:
                        board.usb_connected = True
                        changed = True
                    continue
                first_miss = self._port_absent_since.setdefault(board.id, now)
                if now - first_miss < PORT_ABSENT_GRACE_SECONDS:
                    continue
                # Soft-Offline: COM behalten (Sticky) — nur Flag aus.
                old_port = board.serial_port
                if old_port:
                    board.last_serial_port = old_port
                if board.usb_connected or board.msfs_active:
                    board.usb_connected = False
                    board.msfs_active = False
                    changed = True
                self._port_absent_since.pop(board.id, None)
                continue

            self._port_absent_since.pop(board.id, None)

            usb_key = (board.usb_serial or "").strip().upper()
            if usb_key and usb_key in by_usb_serial:
                device = by_usb_serial[usb_key]
                # Bei Busy/Bridge-Lock keine Firmware-Probe — sonst false Negatives.
                if (
                    is_port_blocked_for_probe(device.port)
                    or is_com_port_busy(device.port)
                    or _serial_devices.live_port_module(device.port)
                    or current_port_owner(device.port) == "fenix_bridge"
                ):
                    if device.port != board.serial_port:
                        old_port = board.serial_port
                        board.last_serial_port = old_port or board.last_serial_port
                        board.serial_port = device.port
                        if old_port:
                            self._verify_cache.pop(old_port, None)
                        changed = True
                    continue
                if not self._port_firmware_matches_board(
                    device.port, board.module_name
                ):
                    if self._port_is_bootloader(device.port, fast=True):
                        if normalize_panel_name(board.module_name) in BOOTLOADER_BIND_MODULES:
                            if device.port != board.serial_port:
                                old_port = board.serial_port
                                board.last_serial_port = old_port or board.last_serial_port
                                board.serial_port = device.port
                                if old_port:
                                    self._verify_cache.pop(old_port, None)
                                changed = True
                            continue
                    # Probe negativ, USB-Gerät aber noch da: Zuordnung behalten
                    # (Busy/Quarantäne darf COM nicht „verschwinden“ lassen).
                    continue
                if device.port != board.serial_port:
                    old_port = board.serial_port
                    board.last_serial_port = old_port or board.last_serial_port
                    board.serial_port = device.port
                    if old_port:
                        self._verify_cache.pop(old_port, None)
                    changed = True
                continue

            # Port noch sichtbar (oder sticky) → USB-Topologie prüfen (COM-Renummerierung).
            if port_key and port_key in effective_available:
                topo = self._find_device_by_usb_topology(board, devices)
                if topo and (topo.port or "").strip().upper() != port_key:
                    if self._apply_board_port_migration(board, topo):
                        changed = True
                continue

            migrated = self._migrate_board_by_vid_pid(board, devices, available)
            if migrated:
                changed = True
                continue

            if not board.serial_port:
                last_port = (board.last_serial_port or "").strip().upper()
                if last_port and last_port in effective_available:
                    board.serial_port = last_port
                    board.last_serial_port = last_port
                    changed = True
                    continue

            # Wirklich kein Port in Scan — Soft-Offline, COM-String behalten
            # (sonst speichert pcbs.json serial_port="" und Hub zeigt „Kein COM“).
            if board.serial_port:
                board.last_serial_port = board.serial_port
            if board.usb_connected or board.msfs_active:
                board.usb_connected = False
                board.msfs_active = False
                changed = True

        if changed:
            self._schedule_save()
            if emit:
                self.boards_changed.emit()
        return changed

    def _migrate_board_by_vid_pid(
        self,
        board: PcbBoard,
        devices: list[SerialPortInfo],
        available: set[str],
    ) -> bool:
        """COM-Wechsel per VID/PID, wenn nur ein passendes Board dieses Moduls existiert."""
        candidates = [
            device
            for device in devices
            if device.port in available
            and device.port != board.serial_port
            and controller_matches(board.controller, device)
            and module_for_device(
                vid=device.vid,
                pid=device.pid,
                description=device.description,
            )
            == board.module_name
        ]
        if not candidates:
            return False
        if board.usb_serial:
            matched = [
                device
                for device in candidates
                if device.usb_serial
                and usb_topology_serials_match(board.usb_serial, device.usb_serial)
            ]
            if len(matched) == 1:
                device = matched[0]
            elif matched:
                return False
            else:
                topo = self._find_device_by_usb_topology(board, devices)
                if topo is not None and topo.port in {
                    item.port for item in candidates
                }:
                    device = topo
                else:
                    module_boards = [
                        item
                        for item in self._boards
                        if item.module_name == board.module_name
                    ]
                    if len(module_boards) != 1 or len(candidates) != 1:
                        return False
                    device = candidates[0]
        else:
            module_boards = [
                item for item in self._boards if item.module_name == board.module_name
            ]
            if len(module_boards) != 1 or len(candidates) != 1:
                return False
            device = candidates[0]

        return self._apply_board_port_migration(board, device)

    def sync_stale_pro_micro_bindings(self, *, emit: bool = True) -> bool:
        """Nur Bootloader-Einträge behalten — kein Alive-Probe (blockiert durch laufende Bridge)."""
        return False

    def assign_serial_port(
        self,
        board_id: str,
        port_name: str,
        usb_serial: str = "",
    ) -> tuple[bool, str]:
        board = self._find_by_id(board_id)
        if board is None:
            return False, "PCB nicht gefunden."

        cleaned_port = port_name.strip().upper()
        if not cleaned_port:
            board.serial_port = ""
            board.usb_serial = ""
            board.usb_connected = False
            board.msfs_active = False
            self._schedule_save(flush=True)
            self.boards_changed.emit()
            return True, "Zuweisung entfernt."

        device = self._find_device(cleaned_port)
        if device is None:
            return False, f"COM-Port {cleaned_port} nicht gefunden."
        if not controller_matches(board.controller, device):
            return False, "Controller-Typ passt nicht zu diesem COM-Port."

        if is_com_port_busy(cleaned_port):
            hint = port_connect_hint(cleaned_port)
            return False, hint or f"{cleaned_port}: COM-Port belegt."

        identity = self._probe_port_identity(cleaned_port, PROBE_TIMEOUT_SECONDS)
        panel = identity.panel if identity else None
        probed_sn = identity.hardware_sn if identity else ""
        if not panel and self._can_exclusive_bind(board, device):
            panel = board.module_name
        if (
            not panel
            and board.last_serial_port
            and board.last_serial_port.strip().upper() == cleaned_port
            and (
                pro_micro_firmware_alive(cleaned_port, timeout=1.0)
                or pro_micro_port_mode(cleaned_port) in {"application", "unknown"}
            )
        ):
            panel = board.module_name
        if not panel:
            panel = self._guess_panel_from_last_serial_port(cleaned_port, device)
        if not panel:
            return (
                False,
                "Firmware antwortet nicht — bitte Panel-Firmware neu flashen "
                f"(erwartet: {board.module_name}).",
            )
        if panel != board.module_name:
            return (
                False,
                f"Falsches Panel: COM-Port meldet „{panel}“, "
                f"erwartet wird „{board.module_name}“.",
            )
        if (
            is_eeprom_hardware_serial(board.module_serial)
            and probed_sn
            and normalize_hardware_serial(board.module_serial)
            != normalize_hardware_serial(probed_sn)
        ):
            return (
                False,
                f"Falsche Seriennummer: erwartet {board.module_serial}, "
                f"Firmware meldet {probed_sn}.",
            )

        self._clear_port_assignments(cleaned_port)
        self._bind_board(board, device, panel, hardware_sn=probed_sn)
        self._remember_probe(
            cleaned_port,
            panel,
            device.usb_serial,
            hardware_sn=probed_sn,
        )
        self._schedule_save(flush=True)
        self.boards_changed.emit()
        return True, f"Online: {board.name} = {panel} auf {cleaned_port}"

    def force_bind_port(
        self,
        board_id: str,
        port_name: str,
        usb_serial: str = "",
        hardware_sn: str = "",
    ) -> tuple[bool, str]:
        """Bindet einen COM-Port ohne Firmware-Probe (z. B. direkt nach Flash)."""
        board = self._find_by_id(board_id)
        if board is None:
            return False, "PCB nicht gefunden."

        cleaned_port = port_name.strip().upper()
        if not cleaned_port:
            return False, "Kein COM-Port angegeben."

        device = self._find_device(cleaned_port)
        if device is None:
            return False, f"COM-Port {cleaned_port} nicht gefunden."
        if not controller_matches(board.controller, device):
            return False, "Controller-Typ passt nicht zu diesem COM-Port."

        self._clear_port_assignments(cleaned_port)
        self._bind_board(
            board,
            device,
            board.module_name,
            hardware_sn=hardware_sn,
        )
        if usb_serial:
            board.usb_serial = usb_serial
        self._remember_probe(cleaned_port, board.module_name, board.usb_serial, hardware_sn=hardware_sn)
        self._schedule_save(flush=True)
        self.boards_changed.emit()
        sn_note = ""
        if hardware_sn and is_eeprom_hardware_serial(hardware_sn):
            sn_note = f" · EEPROM {hardware_sn}"
        return True, f"Online: {board.name} auf {cleaned_port}{sn_note}"

    def try_bind_port(
        self,
        board_id: str,
        port_name: str,
        *,
        usb_serial: str = "",
    ) -> tuple[bool, str]:
        """Bindet einen Port wenn das Gerät sichtbar ist (z. B. nach Pro-Micro-Reboot)."""
        self._ports_cache = None
        return self.force_bind_port(board_id, port_name, usb_serial=usb_serial)

    def refresh_connections(
        self,
        auto_identify: bool = True,
        *,
        probe: bool = True,
        probe_only_unassigned: bool = False,
        bridge_running: bool = False,
    ) -> None:
        if is_flash_session_active():
            return
        debug_event(
            "pcb.refresh.enter",
            auto_identify=bool(auto_identify),
            probe=bool(probe),
            probe_only_unassigned=bool(probe_only_unassigned),
            bridge_running=bool(bridge_running),
        )
        with self._refresh_lock:
            debug_event(
                "pcb.refresh.locked",
                auto_identify=bool(auto_identify),
                probe=bool(probe),
                probe_only_unassigned=bool(probe_only_unassigned),
                bridge_running=bool(bridge_running),
            )
            reload_usb_registry()
            before = self._connection_snapshot()
            
            import time
            cache_is_fresh = False
            if hasattr(self, '_ports_cache') and self._ports_cache is not None:
                _, cached_at = self._ports_cache
                if time.monotonic() - cached_at < 1.0:  
                    cache_is_fresh = True
            
            if not cache_is_fresh:
                self._ports_cache = None
                
            debug_event("pcb.refresh.stage", stage="before_sync_disconnects")
            self.sync_disconnects(emit=False)
            debug_event("pcb.refresh.stage", stage="after_sync_disconnects")
            self._emit_connection_changes(before)
            before = self._connection_snapshot()
            if not auto_identify:
                debug_event("pcb.refresh.exit", auto_identify=False, bridge_running=bool(bridge_running))
                return

            debug_event("pcb.refresh.stage", stage="before_list_ports")
            devices = self._list_ports_cached()
            debug_event("pcb.refresh.stage", stage="after_list_ports", device_count=int(len(devices)))
            #region debug-point wxr-acp-detect:refresh-visible-ports
            debug_event(
                "pcb.refresh.visible_ports",
                device_count=int(len(devices)),
                ports=[
                    {
                        "port": str(device.port),
                        "desc": str(device.description),
                        "vid": int(device.vid) if device.vid is not None else None,
                        "pid": int(device.pid) if device.pid is not None else None,
                        "usb_serial": str(device.usb_serial),
                    }
                    for device in devices[:12]
                ],
            )
            #endregion
            if bridge_running:
                debug_event("pcb.refresh.stage", stage="before_live_bridge")
                self._reconcile_by_live_bridge(devices)
                debug_event("pcb.refresh.stage", stage="after_live_bridge")
            live_ports = _serial_devices.live_port_modules_snapshot()
            if auto_identify:
                debug_event("pcb.refresh.stage", stage="before_last_serial")
                self._reconcile_last_serial_ports(devices)
                debug_event("pcb.refresh.stage", stage="after_last_serial")
                debug_event("pcb.refresh.stage", stage="before_bootloader_ports")
                self._reconcile_bootloader_ports(devices)
                debug_event("pcb.refresh.stage", stage="after_bootloader_ports")
            needs_probe = bool(
                probe and auto_identify and self._needs_port_probe(devices, live_ports)
            )
            if needs_probe:
                if not probe_only_unassigned:
                    debug_event("pcb.refresh.stage", stage="before_fw_mismatch")
                    self._reconcile_firmware_panel_mismatch(devices)
                    debug_event("pcb.refresh.stage", stage="after_fw_mismatch")
                debug_event("pcb.refresh.stage", stage="before_hardware_sn")
                self._reconcile_by_hardware_sn(devices)
                debug_event("pcb.refresh.stage", stage="after_hardware_sn")
                debug_event("pcb.refresh.stage", stage="before_usb_serial")
                self._reconcile_by_usb_serial(devices)
                debug_event("pcb.refresh.stage", stage="after_usb_serial")
                debug_event("pcb.refresh.stage", stage="before_usb_id")
                self._reconcile_by_usb_id(devices)
                debug_event("pcb.refresh.stage", stage="after_usb_id")
                needs_probe = self._needs_port_probe(devices, live_ports)
                if probe and needs_probe:
                    debug_event("pcb.refresh.stage", stage="before_probe_ports")
                    self._reconcile_ports_by_probe(
                        devices,
                        probe_timeout=AUTO_PROBE_TIMEOUT_SECONDS,
                        only_unassigned=probe_only_unassigned,
                    )
                    debug_event("pcb.refresh.stage", stage="after_probe_ports")
            elif not probe and auto_identify:
                debug_event("pcb.refresh.stage", stage="before_hardware_sn")
                self._reconcile_by_hardware_sn(devices)
                debug_event("pcb.refresh.stage", stage="after_hardware_sn")
                debug_event("pcb.refresh.stage", stage="before_usb_serial")
                self._reconcile_by_usb_serial(devices)
                debug_event("pcb.refresh.stage", stage="after_usb_serial")
            if self._dedupe_serial_port_assignments():
                debug_event("pcb.refresh.stage", stage="deduped_serial_ports")
            self._emit_connection_changes(before)
            debug_event("pcb.refresh.exit", auto_identify=bool(auto_identify), bridge_running=bool(bridge_running))

    def _emit_connection_changes(self, before: tuple) -> None:
        if before != self._connection_snapshot():
            self._sync_active_after_usb_topology_change()
            self._schedule_save()
            self.boards_changed.emit()

    def _reconcile_last_serial_ports(self, devices: list[SerialPortInfo]) -> None:
        """Bekannte last_serial_port zuerst proben — Firmware-Name entscheidet die Zuordnung."""
        device_by_port = {d.port.strip().upper(): d for d in devices if d.port}
        live_norm = set(_serial_devices.live_port_modules_snapshot().keys())
        port_jobs: dict[str, SerialPortInfo] = {}
        for board in self._boards:
            if board.usb_connected and bool((board.serial_port or "").strip()):
                continue
            port_key = (board.last_serial_port or "").strip().upper()
            if not port_key or port_key in live_norm:
                continue
            device = device_by_port.get(port_key)
            if device is None:
                # Nur warnen wenn Port aktiv zugewiesen war — nicht bei rein
                # historischem last_serial_port (TCAS/WXR offline → Log-Spam alle 30s
                # und Hotplug-Nervosität).
                assigned = (board.serial_port or "").strip().upper()
                if assigned and assigned == port_key:
                    now = time.monotonic()
                    warned_at = self._missing_port_warned_at.get(board.id, 0.0)
                    if now - warned_at >= 60.0:
                        self._missing_port_warned_at[board.id] = now
                        _log.warning(
                            "[PCBManager] %s (%s) wird von Windows nicht mehr "
                            "als serieller Port gemeldet — USB-Kabel/Hub/Treiber pruefen.",
                            board.name or board.module_name,
                            port_key,
                        )
                continue
            if self._board_on_port(device.port) is not None:
                continue
            if not controller_matches(board.controller, device):
                continue
            # Hyd Fuel kann kurz nach Enumerierung noch ohne schnelle IDENT-Antwort
            # auftauchen. Wenn der zuletzt bekannte COM-Port vorhanden ist, direkt
            # binden statt auf Probe-Antwort zu warten (verhindert "offline" beim Start).
            if board.module_name == "Hyd Fuel":
                self._clear_port_assignments(device.port)
                self._bind_board(board, device, board.module_name)
                continue
            # Pedestal/OHP-Panels: NIE hier CreateFile/Probe — die Bridge öffnet
            # denselben Port. Live beobachtet: Probe auf COM5 (RMP-FO) genau
            # während Bridge-Attach → PermissionError → „kurz belegt“ für Minuten.
            # last_serial_port reicht; Firmware-IDENT macht die Bridge selbst.
            if board.module_name in {
                "RMP",
                "RMP-FO",
                "ACP",
                "ACP-FO",
                "CPT-DOOR",
                "ATC-TCAS",
                "PED-WXR",
                "PED-ECAM-SW",
                "Chrono",
                "Autobrake",
                "Speed Brake",
            }:
                self._clear_port_assignments(device.port)
                self._bind_board(board, device, board.module_name)
                continue
            port_jobs[port_key] = device
        
        for port_key, device in port_jobs.items():
            identity = self._probe_port_identity(device.port, HOT_PLUG_PROBE_TIMEOUT)
            if identity is None or not identity.panel:
                continue
            probed_panel = normalize_panel_name(identity.panel)
            sn = normalize_hardware_serial(identity.hardware_sn)
            target = self._find_board_for_panel(
                probed_panel,
                device,
                hardware_sn=sn,
            )
            if target is None:
                target = self._find_unassigned_board(probed_panel, device)
            if target is None:
                continue
            if target.usb_connected and bool((target.serial_port or "").strip()):
                continue
            self._clear_port_assignments(device.port)
            self._bind_board(target, device, probed_panel, hardware_sn=sn)

    def _reconcile_by_live_bridge(self, devices: list[SerialPortInfo]) -> None:
        """Vorrang: Panels, die die laufende Bridge per Firmware erkannt hat.

        Die Bridge meldet pro COM-Port den echten Panel-Namen (z. B. ATC-TCAS,
        PED-WXR). Da sie den Port offen hält, ist ein erneutes Proben blockiert —
        ohne diese Quelle würden veraltete Doppel-Einträge mit gleicher USB-ID
        (z. B. PED-ENG-START) fälschlich „online" angezeigt. Hier binden wir den
        Port an das Board mit passendem Modulnamen, egal welcher Port.
        """
        # Wichtig: Die Bridge hält die Ports offen, daher tauchen COM17/COM18 oft
        # NICHT mehr in der enumerierten `devices`-Liste auf (nicht öffenbar).
        # Deshalb iterieren wir direkt über die Live-Registry der Bridge (Port→Panel)
        # und binden auch Ports, für die es kein SerialPortInfo gibt.
        snapshot = _serial_devices.live_port_identities_snapshot()
        if not snapshot:
            return
        device_by_port = {d.port.strip().upper(): d for d in devices if d.port}
        for raw_port, identity in snapshot.items():
            panel = normalize_panel_name(identity.panel)
            if not panel:
                continue
            port = (raw_port or "").strip()
            if not port:
                continue
            hardware_sn = normalize_hardware_serial(identity.hardware_sn)
            device = device_by_port.get(port.upper())
            if device is not None:
                target = self._find_board_for_panel(
                    panel,
                    device,
                    hardware_sn=hardware_sn,
                )
                if target is None:
                    target = self.ensure_board_for_module(
                        panel,
                        controller=getattr(device, "controller", "") or "pro_micro",
                    )
                if target is None:
                    continue
                self._clear_port_assignments(port)
                self._bind_board(target, device, panel, hardware_sn=hardware_sn)
            else:
                # Kein enumeriertes Gerät (Bridge hält Port offen) -> per SN/Modul binden.
                target = None
                if hardware_sn:
                    target = self._find_board_by_hardware_sn(hardware_sn, panel_name=panel)
                if target is None:
                    target = self._find_board_by_module(panel)
                if target is None:
                    target = self.ensure_board_for_module(panel, controller="pro_micro")
                if target is None:
                    continue
                self._clear_port_assignments(port)
                target.serial_port = port
                target.last_serial_port = port
                target.usb_connected = True
                if hardware_sn:
                    target.module_serial = hardware_sn
            # Ein physisches Gerät = ein Panel: andere Einträge mit derselben
            # USB-ID (z. B. veraltetes PED-ENG-START) zwangsweise offline nehmen.
            self._force_offline_usb_duplicates(target)
            if hardware_sn:
                self._clear_hardware_sn_from_other_boards(target, hardware_sn)

    def _find_board_by_module(self, panel_name: str) -> PcbBoard | None:
        """Board mit passendem Modulnamen finden (bevorzugt bereits gebundenes)."""
        panel_name = normalize_panel_name(panel_name)
        matches = [b for b in self._boards if b.module_name == panel_name]
        if not matches:
            return None
        for board in matches:
            if board.usb_connected or board.serial_port:
                return board
        return matches[0]

    def mark_board_online_authoritative(self, board_id: str) -> None:
        """Von der Bridge per Firmware bestätigtes Board verbindlich als online setzen.

        Die Bridge verbindet nur Boards, deren Firmware-Panelname zur Konfiguration
        passt (Mismatch wird abgelehnt). Daher ist `board_id` die Wahrheit: dieses
        Board ist physisch verbunden. Wir setzen es online, übernehmen den echten
        COM-Port (aus der Live-Registry oder vom Doppel-Eintrag) und nehmen alle
        anderen Boards mit derselben USB-ID (z. B. veraltetes PED-ENG-START) offline.
        Kein Probe/Enumerieren — damit unabhängig von Reconcile-Races korrekt.
        """
        debug_event("pcb.mark_online.enter", board_id=str(board_id))
        if not self._refresh_lock.acquire(blocking=False):
            debug_event("pcb.mark_online.lock_busy", board_id=str(board_id))
            if board_id not in self._pending_mark_online:
                self._pending_mark_online.add(board_id)
                QTimer.singleShot(
                    100,
                    lambda board_id=board_id: self._retry_mark_board_online(board_id),
                )
            return
        try:
            debug_event("pcb.mark_online.locked", board_id=str(board_id))
            board = next((b for b in self._boards if b.id == board_id), None)
            if board is None:
                return
            changed_before = self._connection_snapshot()
            if not board.serial_port:
                port = None
                sn_key = normalize_hardware_serial(board.module_serial)
                if sn_key and is_eeprom_hardware_serial(sn_key):
                    for live_port, identity in _serial_devices.live_port_identities_snapshot().items():
                        if normalize_hardware_serial(identity.hardware_sn) == sn_key:
                            port = live_port
                            break
                if port is None:
                    for live_port, panel in _serial_devices.live_port_modules_snapshot().items():
                        if panel_matches_board_module(panel, board.module_name):
                            port = live_port
                            break
                if port is None:
                    usb_key = (board.usb_serial or "").strip().upper()
                    for other in self._boards:
                        if other.id == board.id or not other.serial_port:
                            continue
                        if (other.usb_serial or "").strip().upper() == usb_key:
                            port = other.serial_port
                            break
                if port:
                    board.serial_port = port
                    board.last_serial_port = port
            if not (board.serial_port or "").strip():
                debug_event("pcb.mark_online.no_port", board_id=str(board_id))
                return
            board.usb_connected = True
            live_identities = _serial_devices.live_port_identities_snapshot()
            port_key = (board.serial_port or "").strip()
            for live_port, identity in live_identities.items():
                if live_port.strip().upper() != port_key.upper():
                    continue
                probed_sn = normalize_hardware_serial(identity.hardware_sn)
                if probed_sn and is_eeprom_hardware_serial(probed_sn):
                    if normalize_hardware_serial(board.module_serial) != probed_sn:
                        board.module_serial = probed_sn
                        self._clear_hardware_sn_from_other_boards(board, probed_sn)
                break
            self._force_offline_usb_duplicates(board)
            self._sync_active_after_usb_topology_change()
            if changed_before != self._connection_snapshot():
                self._schedule_save()
                self.boards_changed.emit()
        finally:
            self._refresh_lock.release()
            self._pending_mark_online.discard(board_id)
            debug_event("pcb.mark_online.exit", board_id=str(board_id))

    def _retry_mark_board_online(self, board_id: str) -> None:
        self._pending_mark_online.discard(board_id)
        self.mark_board_online_authoritative(board_id)

    def _force_offline_usb_duplicates(self, keep: PcbBoard) -> None:
        usb_key = (keep.usb_serial or "").strip().upper()
        if not usb_key:
            return
        for other in self._boards:
            if other.id == keep.id:
                continue
            if (other.usb_serial or "").strip().upper() != usb_key:
                continue
            if not (other.usb_connected or other.serial_port):
                continue
            if other.serial_port:
                self._verify_cache.pop(other.serial_port, None)
            other.serial_port = ""
            other.usb_serial = ""
            other.usb_connected = False
            other.msfs_active = False

    def _clear_usb_serial_from_other_boards(
        self, keep: PcbBoard, usb_serial: str
    ) -> None:
        key = (usb_serial or "").strip().upper()
        if not key:
            return
        for other in self._boards:
            if other.id == keep.id:
                continue
            if (other.usb_serial or "").strip().upper() != key:
                continue
            other.usb_serial = ""
            if other.usb_connected or other.serial_port:
                if other.serial_port:
                    self._verify_cache.pop(other.serial_port, None)
                other.serial_port = ""
                other.usb_connected = False
                other.msfs_active = False

    def _clear_hardware_sn_from_other_boards(
        self, keep: PcbBoard, hardware_sn: str
    ) -> None:
        key = normalize_hardware_serial(hardware_sn)
        if not key or not is_eeprom_hardware_serial(key):
            return
        for other in self._boards:
            if other.id == keep.id:
                continue
            if normalize_hardware_serial(other.module_serial) != key:
                continue
            if other.serial_port:
                self._verify_cache.pop(other.serial_port, None)
            other.serial_port = ""
            other.usb_connected = False
            other.msfs_active = False

    def _find_board_by_hardware_sn(
        self,
        hardware_sn: str,
        *,
        panel_name: str = "",
    ) -> PcbBoard | None:
        key = normalize_hardware_serial(hardware_sn)
        if not key or not is_eeprom_hardware_serial(key):
            return None
        panel_name = normalize_panel_name(panel_name)
        matches = [
            board
            for board in self._boards
            if normalize_hardware_serial(board.module_serial) == key
        ]
        if panel_name:
            typed = [
                board
                for board in matches
                if panel_matches_board_module(panel_name, board.module_name)
            ]
            if len(typed) == 1:
                return typed[0]
            if typed:
                matches = typed
        if len(matches) == 1:
            return matches[0]
        for board in matches:
            if board.usb_connected or board.serial_port:
                return board
        return matches[0] if matches else None

    def _port_has_responding_firmware(self, board: PcbBoard) -> bool:
        port = (board.serial_port or "").strip()
        if not port:
            return False
        if board.controller == "pro_micro":
            mode = pro_micro_port_mode(port)
            if mode == "busy":
                return True
            if mode == "bootloader":
                return normalize_panel_name(board.module_name) in BOOTLOADER_BIND_MODULES
            if mode == "missing":
                return pro_micro_firmware_alive(port, timeout=0.6)
        identity = self._probe_port_identity(port, min(VERIFY_TIMEOUT_SECONDS, 1.2))
        return identity is not None and bool(identity.panel)

    def _port_firmware_matches_board(self, port: str, module_name: str) -> bool:
        """True wenn Firmware den erwarteten Panelnamen meldet."""
        if self._port_is_bootloader(port, fast=True):
            return normalize_panel_name(module_name) in BOOTLOADER_BIND_MODULES

        from app.services.serial_devices import current_port_owner, is_com_port_openable

        if is_port_blocked_for_probe(port):
            live = _serial_devices.live_port_module(port)
            if live:
                return panel_matches_board_module(live, module_name)
            owner = current_port_owner(port)
            if owner == "fenix_bridge":
                return True
            if owner in {"hardware_diag", "firmware_flash"}:
                cached = self._cached_panel(port, "")
                if cached:
                    return panel_matches_board_module(cached, module_name)
                return False
            return False

        if not is_com_port_openable(port):
            owner = current_port_owner(port)
            if owner == "fenix_bridge":
                return True
            if owner in {"hardware_diag", "firmware_flash"}:
                cached = self._cached_panel(port, "")
                if cached:
                    return panel_matches_board_module(cached, module_name)
                return False
            return False

        identity = self._probe_port_identity(port, min(VERIFY_TIMEOUT_SECONDS, 1.5))
        if identity is None or not identity.panel:
            return False
        return panel_matches_board_module(identity.panel, module_name)

    def _reconcile_firmware_panel_mismatch(self, devices: list[SerialPortInfo]) -> None:
        """Firmware-Panelname hat Vorrang vor gespeicherter USB-Topologie."""
        device_by_port = {device.port: device for device in devices if device.port}
        for board in self._boards:
            if not board.usb_connected or not board.serial_port:
                continue
            port = board.serial_port.strip().upper()
            if port not in device_by_port:
                continue
            if self._port_firmware_matches_board(port, board.module_name):
                continue
            identity = self._probe_port_identity(port, VERIFY_TIMEOUT_SECONDS)
            probed = (
                normalize_panel_name(identity.panel)
                if identity and identity.panel
                else ""
            )
            # Transiente Probe-Fehler ("?" / leer) dürfen keine bestehende
            # Port-Zuordnung zerstören. Sonst fallen Panels zwar online an,
            # werden aber sofort wieder aus der Bridge-Route genommen.
            if not probed or probed == "?":
                continue
            if panel_matches_board_module(probed, board.module_name):
                continue
            _log.warning(
                "[PCBManager] %s auf %s meldet Firmware „%s“ — "
                "Zuordnung „%s“ wird aufgehoben.",
                board.name,
                port,
                probed or "?",
                board.module_name,
            )
            board.last_serial_port = port
            board.serial_port = ""
            board.usb_connected = False
            board.msfs_active = False
            self._verify_cache.pop(port, None)

    def _reconcile_by_hardware_sn(self, devices: list[SerialPortInfo]) -> None:
        """Bereits gespeicherte EEPROM-SN → COM-Port (ohne USB-Topologie-IDs)."""
        for board in self._boards:
            if board.module_name.upper() in self._probe_skip_modules:
                continue
            hardware_sn = normalize_hardware_serial(board.module_serial)
            if not is_eeprom_hardware_serial(hardware_sn):
                continue
            if board.usb_connected and board.serial_port:
                topo = self._find_device_by_usb_topology(board, devices)
                if topo and (topo.port or "").strip().upper() != (
                    board.serial_port or ""
                ).strip().upper():
                    self._apply_board_port_migration(board, topo)
                continue
            for device in devices:
                if self._board_on_port(device.port) is not None:
                    continue
                if not controller_matches(board.controller, device):
                    continue
                # Nie Port der Bridge/Live-Registry sondieren — sonst Race mit
                # pyserial (Scan-Fehler: 'NoneType' … hEvent) und COM „belegt“.
                if is_port_blocked_for_probe(device.port):
                    continue
                try:
                    owner = (current_port_owner(device.port) or "").strip()
                except Exception:
                    owner = ""
                if owner:
                    continue
                identity = self._probe_port_identity(device.port, VERIFY_TIMEOUT_SECONDS)
                if identity is None:
                    continue
                probed_sn = normalize_hardware_serial(identity.hardware_sn)
                probed_panel = normalize_panel_name(identity.panel)
                if probed_sn != hardware_sn:
                    continue
                if not panel_matches_board_module(probed_panel, board.module_name):
                    continue
                self._clear_port_assignments(device.port)
                self._bind_board(board, device, probed_panel, hardware_sn=probed_sn)
                self._clear_hardware_sn_from_other_boards(board, probed_sn)
                break

    def _reconcile_bootloader_ports(self, devices: list[SerialPortInfo]) -> None:
        """Pro Micro im Bootloader: COM sichtbar, aber kein IDENT — trotzdem zuordnen."""
        bl_devices: list[SerialPortInfo] = []
        for device in devices:
            if not device.port:
                continue
            if self._port_is_bootloader(device.port, fast=True):
                bl_devices.append(device)

        if not bl_devices:
            return

        for device in bl_devices:
            port = device.port.strip()
            if not port or self._board_on_port(port) is not None:
                continue
            port_upper = port.upper()
            usb = (device.usb_serial or "").strip().upper()

            matched = False
            for board in self._boards:
                if board.usb_connected:
                    continue
                if board.module_name not in BOOTLOADER_BIND_MODULES:
                    continue
                last = (board.last_serial_port or "").strip().upper()
                board_usb = (board.usb_serial or "").strip().upper()
                if last == port_upper or (usb and board_usb == usb):
                    self._clear_port_assignments(port)
                    self._bind_board(board, device, board.module_name)
                    matched = True
                    break
            if matched:
                continue

            if len(bl_devices) != 1:
                continue
            for module in (
                "PED-WXR",
                "PED-ECAM-SW",
                "ATC-TCAS",
                "RMP",
                "RMP-FO",
                "ACP",
                "ACP-FO",
                "SPEED-BRAKE",
            ):
                unbound = [
                    board
                    for board in self._boards
                    if not board.usb_connected
                    and board.module_name == module
                    and not (board.serial_port or "").strip()
                ]
                if len(unbound) != 1:
                    continue
                board = unbound[0]
                board_usb = (board.usb_serial or "").strip().upper()
                if board_usb and usb != board_usb:
                    continue
                self._clear_port_assignments(port)
                self._bind_board(board, device, board.module_name)
                break

    def _reconcile_by_usb_serial(self, devices: list[SerialPortInfo]) -> None:
        """Gleiches USB-Gerät auf neuem COM-Port — ohne feste Portnummer."""
        for device in devices:
            if not device.usb_serial or self._board_on_port(device.port) is not None:
                continue
            # Windows-USB-Pfad-IDs (z. B. "6&306893D8&0&3") nicht für Serial-Matching
            # verwenden — sie sind topologieabhängig und kein eindeutiger Identifier.
            if not self._is_firmware_serial(device.usb_serial):
                continue
            for board in self._boards:
                if board.usb_connected or not board.usb_serial:
                    continue
                if not self._is_firmware_serial(board.usb_serial):
                    continue
                if board.usb_serial.upper() != device.usb_serial.upper():
                    continue
                if not controller_matches(board.controller, device):
                    continue
                # Bestaetigter Bootloader (VID/PID, keine Portaktivitaet) —
                # kein Identity-/Alive-Schreibtest mehr, sonst haelt genau
                # dieser Schreibtest das Board im Bootloader fest bzw. kann
                # einen haengenden nativen I/O-Call ausloesen (siehe
                # fenix_bridge.py _connect_single_board).
                if pro_micro_port_mode(device.port, fast=True) == "bootloader":
                    continue
                panel = self._probe_port(device.port, VERIFY_TIMEOUT_SECONDS)
                if panel and not panel_matches_board_module(panel, board.module_name):
                    continue
                mode = pro_micro_port_mode(device.port)
                if (
                    not panel
                    and mode == "missing"
                    and not pro_micro_firmware_alive(device.port, timeout=0.8)
                ):
                    continue
                self._clear_port_assignments(device.port)
                self._bind_board(
                    board,
                    device,
                    normalize_panel_name(panel) if panel else board.module_name,
                )
                break

    @staticmethod
    def _is_firmware_serial(usb_serial: str) -> bool:
        """Echter Firmware-Serial (z. B. E462C0A053436023) — kein Windows-USB-Pfad (6&306893D8&0&3)."""
        s = (usb_serial or "").strip()
        return bool(s) and "&" not in s

    def _reconcile_by_usb_id(self, devices: list[SerialPortInfo]) -> None:
        """VID/PID-Hinweis + Firmware-Name — Panel-Name aus Probe hat Vorrang."""
        for device in devices:
            if self._board_on_port(device.port) is not None:
                continue
            if not any(
                controller_matches(board.controller, device) for board in self._boards
            ):
                continue
            fast_match = self._find_fast_usb_topology_match(device)
            if fast_match is not None:
                self._clear_port_assignments(device.port)
                self._bind_board(fast_match, device, fast_match.module_name)
                continue
            # Bestaetigter Bootloader (VID/PID) — kein Identity-/Alive-
            # Schreibtest mehr, siehe Kommentar in _reconcile_by_usb_serial.
            if pro_micro_port_mode(device.port, fast=True) == "bootloader":
                continue
            identity = self._probe_port_identity(
                device.port, AUTO_PROBE_TIMEOUT_SECONDS
            )
            if identity is None or not identity.panel:
                if not pro_micro_firmware_alive(device.port, timeout=1.0):
                    continue
                identity = self._probe_port_identity(
                    device.port, AUTO_PROBE_TIMEOUT_SECONDS
                )
            if identity is None or not identity.panel:
                continue
            probed_module = normalize_panel_name(identity.panel)
            target = self._find_board_for_panel(probed_module, device)
            if target is None:
                target = self._find_unassigned_board(probed_module, device)
            if target is None or target.usb_connected:
                continue
            if (
                self._is_firmware_serial(target.usb_serial)
                and self._is_firmware_serial(device.usb_serial)
                and target.usb_serial.upper() != device.usb_serial.upper()
            ):
                continue
            sn = normalize_hardware_serial(identity.hardware_sn)
            self._clear_port_assignments(device.port)
            self._bind_board(target, device, probed_module, hardware_sn=sn)

    def _find_fast_usb_topology_match(self, device: SerialPortInfo) -> PcbBoard | None:
        usb_serial = (device.usb_serial or "").strip().upper()
        port = (device.port or "").strip().upper()
        if not usb_serial or not port:
            return None
        mode = pro_micro_port_mode(port, fast=True)
        if mode in {"missing", "busy"}:
            debug_event(
                "pcb.fast_topology.reject",
                port=str(port),
                usb_serial=str(usb_serial),
                mode=str(mode),
            )
            return None
        matches = [
            board
            for board in self._boards
            if not board.usb_connected
            and (board.usb_serial or "").strip().upper() == usb_serial
            and controller_matches(board.controller, device)
        ]
        if len(matches) == 1:
            return matches[0]
        port_matches = [
            board
            for board in matches
            if (board.last_serial_port or "").strip().upper() == port
        ]
        if len(port_matches) == 1:
            return port_matches[0]
        return None

    def set_board_bridge_active(self, board_id: str, active: bool) -> None:
        """Bridge hat dieses Board per Firmware verbunden/getrennt."""
        debug_event(
            "pcb.set_bridge_active.enter",
            board_id=str(board_id),
            active=bool(active),
        )
        if active:
            self._bridge_active_board_ids.add(board_id)
        else:
            self._bridge_active_board_ids.discard(board_id)
        self._sync_msfs_active_flags()
        debug_event(
            "pcb.set_bridge_active.exit",
            board_id=str(board_id),
            active=bool(active),
        )

    def set_board_pilot_seat(
        self,
        board_id: str,
        pilot_seat: str,
        seat_label: str = "",
    ) -> bool:
        board = self.get_board(board_id)
        if board is None:
            return False
        seat = (pilot_seat or "").strip().upper()
        label = (seat_label or "").strip()
        if board.pilot_seat == seat and board.seat_label == label:
            return False
        board.pilot_seat = seat
        board.seat_label = label
        self._schedule_save(flush=True)
        self.boards_changed.emit()
        return True

    def set_board_zone_override(self, board_id: str, zone: str) -> bool:
        """Manuelle MIP/OHP/PED-Zuordnung setzen (oder "" für automatische
        Erkennung). Für neu registrierte/eigene Panels ohne Registry-Eintrag,
        z.B. aus main_integration_diag "Panel registrieren"."""
        board = self.get_board(board_id)
        if board is None:
            return False
        cleaned = (zone or "").strip().lower()
        if cleaned not in ("", "mip", "ohp", "ped"):
            return False
        if board.zone_override == cleaned:
            return False
        board.zone_override = cleaned
        self._schedule_save(flush=True)
        self.boards_changed.emit()
        return True

    def set_msfs_active(self, active: bool) -> None:
        """Globale WASM/MSFS-Verbindung — kein automatisches „alle Boards aktiv“."""
        debug_event("pcb.set_msfs_active.enter", active=bool(active))
        self._sim_connected = active
        if not active:
            self._bridge_active_board_ids.clear()
        self._sync_msfs_active_flags()
        debug_event("pcb.set_msfs_active.exit", active=bool(active))

    def _sync_msfs_active_flags(self) -> None:
        for board in self._boards:
            new_value = board.id in self._bridge_active_board_ids
            if board.msfs_active != new_value:
                board.msfs_active = new_value
        self.boards_changed.emit()

    def connected_boards(self) -> list[PcbBoard]:
        connected = [
            board
            for board in self._boards
            if board.usb_connected and bool((board.serial_port or "").strip())
        ]
        filtered = [
            board
            for board in self._boards
            if board.usb_connected and not bool((board.serial_port or "").strip())
        ]
        if filtered:
            debug_event(
                "pcb.connected_boards.filtered",
                board_ids=[str(board.id) for board in filtered][:8],
                module_names=[str(board.module_name) for board in filtered][:8],
            )
        return connected

    def assign_missing_ports_from_last(self, *, emit: bool = True) -> bool:
        """Bekannte last_serial_port zuweisen, wenn das Board noch keinen COM hat."""
        devices = self._list_ports_cached()
        available = {device.port for device in devices}
        device_by_port = {
            device.port.strip().upper(): device for device in devices if device.port
        }
        changed = False
        for board in self._boards:
            if (board.serial_port or "").strip():
                continue
            port_key = (board.last_serial_port or "").strip().upper()
            if not port_key or port_key not in available:
                continue
            live_panel = _serial_devices.live_port_module(port_key)
            if live_panel and normalize_panel_name(live_panel) != normalize_panel_name(
                board.module_name
            ):
                continue
            occupant = self._board_on_port(port_key)
            if occupant is not None and occupant.id != board.id:
                continue
            if not self._port_firmware_matches_board(port_key, board.module_name):
                continue
            device = device_by_port.get(port_key)
            if device is None or not controller_matches(board.controller, device):
                continue
            self._clear_port_assignments(port_key)
            self._bind_board(board, device, board.module_name)
            changed = True
        if changed:
            self._schedule_save()
            if emit:
                self.boards_changed.emit()
        return changed

    def reconcile_ports_now(self) -> bool:
        #region debug-point B:pcb-reconcile
        debug_event("pcb.reconcile.enter", board_count=int(len(self._boards)))
        with self._refresh_lock:
            debug_event("pcb.reconcile.locked", board_count=int(len(self._boards)))
            try:
                reload_usb_registry()
                before = self._connection_snapshot()
                self._ports_cache = None
                self.sync_disconnects(emit=False)
                before_after_sync = self._connection_snapshot()
                self._emit_connection_changes(before)
                before = before_after_sync
                live_ports = _serial_devices.live_port_modules_snapshot()
                devices = self._list_ports_cached()
                _log.debug(
                    "[PCBManager] reconcile_ports_now: %d Geräte gefunden: %s",
                    len(devices),
                    [f"{d.port}(VID={d.vid:04X},PID={d.pid:04X})" if d.vid else d.port for d in devices],
                )
                self._reconcile_by_live_bridge(devices)
                self._reconcile_last_serial_ports(devices)
                needs_probe = self._needs_port_probe(devices, live_ports)
                needs_eeprom = self._boards_missing_com_assignment()
                if needs_probe or needs_eeprom:
                    self._reconcile_by_hardware_sn(devices)
                    if needs_probe:
                        self._reconcile_by_usb_serial(devices)
                        self._reconcile_by_usb_id(devices)
                        self._reconcile_ports_by_probe(
                            devices,
                            probe_timeout=AUTO_PROBE_TIMEOUT_SECONDS,
                        )
                changed = before != self._connection_snapshot()
                self._emit_connection_changes(before)
                return changed
            finally:
                debug_event("pcb.reconcile.exit", board_count=int(len(self._boards)))
        #endregion

    def quick_sync_disconnects(self) -> bool:
        """Sofort-Offline wenn USB-Topologie sich ändert (vom UI-Thread)."""
        self._ports_cache = None
        invalidate_windows_scan_cache()
        return self.sync_disconnects(emit=True)

    def invalidate_probe_cache(self, port: str | None = None) -> None:
        if port:
            self._verify_cache.pop(port, None)
        else:
            self._verify_cache.clear()

    def clear_ports_cache(self) -> None:
        self._ports_cache = None
        invalidate_windows_scan_cache()

    def is_msfs_running(self) -> bool:
        """Prüft ob MSFS unter Windows läuft."""
        try:
            import psutil  # type: ignore

            for proc in psutil.process_iter(["name"]):
                name = str(proc.info.get("name") or "").strip()
                if name in {"FlightSimulator.exe", "FlightSimulator2024.exe"}:
                    return True
            return False
        except Exception:
            return False

    def force_port_cleanup(self, port_name: str) -> bool:
        """Erzwingt die Freigabe eines COM-Ports und leert lokale Caches."""
        port = (port_name or "").strip().upper()
        if not port:
            return False
        _serial_devices.clear_live_port_module(port)
        _serial_devices.release_port_ownership(port, "fenix_bridge", quarantine_ms=0)
        self._ports_cache = None
        self._verify_cache.pop(port, None)
        return True

    def trusted_panel_name(self, board: PcbBoard) -> str | None:
        if not board.usb_connected or not board.serial_port:
            return None
        if is_eeprom_hardware_serial(board.module_serial):
            return board.module_name
        cached = self._cached_panel(board.serial_port, board.usb_serial)
        if cached:
            return cached
        if board.module_serial and board.module_serial != board.module_name:
            return board.module_name
        return None

    def flush_pending_save(self) -> None:
        self._flush_save()

    def _connection_snapshot(self) -> tuple:
        return tuple(
            (
                board.id,
                board.usb_connected,
                board.serial_port,
                board.usb_serial,
                board.module_serial,
                board.msfs_active,
            )
            for board in self._boards
        )

    def _all_connected_ports_present(self, devices: list[SerialPortInfo]) -> bool:
        """Alle als online gemeldeten Boards haben ihren COM-Port noch in der Liste."""
        available = {device.port for device in devices if device.port}
        connected = [
            board
            for board in self._boards
            if board.usb_connected and board.serial_port
        ]
        if not connected:
            return False
        return all(board.serial_port in available for board in connected)

    def _needs_port_probe(
        self,
        devices: list[SerialPortInfo],
        live_ports: dict[str, str],
    ) -> bool:
        if self.has_unidentified_ports():
            return True
        if not self._all_connected_ports_present(devices):
            return True
        if live_ports:
            return self._has_unassigned_panel_ports(devices, live_ports)
        return False

    def _boards_missing_com_assignment(self) -> bool:
        """EEPROM-SN bekannt, aber noch kein COM — z. B. PED-ECAM-SW nach Neustart."""
        for board in self._boards:
            if board.module_name.upper() in self._probe_skip_modules:
                continue
            hardware_sn = normalize_hardware_serial(board.module_serial)
            if not is_eeprom_hardware_serial(hardware_sn):
                continue
            if board.usb_connected and (board.serial_port or "").strip():
                continue
            return True
        return False

    def _has_unassigned_panel_ports(
        self,
        devices: list[SerialPortInfo],
        live_ports: dict[str, str],
    ) -> bool:
        live_norm = set(live_ports.keys())
        assigned = {
            (board.serial_port or "").strip().upper()
            for board in self._boards
            if board.usb_connected and board.serial_port
        }
        for device in devices:
            port_norm = (device.port or "").strip().upper()
            if not port_norm or port_norm in live_norm or port_norm in assigned:
                continue
            if any(
                controller_matches(board.controller, device) for board in self._boards
            ):
                return True
        return False

    def _list_ports_cached(self) -> list[SerialPortInfo]:
        now = time.monotonic()
        ttl = (
            PORTS_CACHE_TTL_IDLE_SECONDS
            if _serial_devices.live_port_modules_snapshot()
            else PORTS_CACHE_TTL_SECONDS
        )
        if self._ports_cache is not None:
            ports, cached_at = self._ports_cache
            if now - cached_at <= ttl:
                return list(ports)
        known_serials = [board.usb_serial for board in self._boards if board.usb_serial]
        extra_ports = [
            board.last_serial_port
            for board in self._boards
            if board.last_serial_port
        ]
        needs_wide = any(
            not board.usb_connected
            for board in self._boards
            if board.controller in {"pro_micro", "arduino_mega", "pico"}
        )
        ports = list_serial_ports(
            known_usb_serials=known_serials,
            extra_ports=extra_ports,
            wide_fallback=needs_wide,
        )
        self._ports_cache = (ports, now)
        return list(ports)

    def _cached_panel(self, port: str, usb_serial: str) -> str | None:
        entry = self._verify_cache.get(port)
        if entry is None:
            return None
        panel, cached_serial, _cached_hw_sn, cached_at = entry
        if time.monotonic() - cached_at > VERIFY_CACHE_TTL_SECONDS:
            return None
        if usb_serial and cached_serial and usb_serial != cached_serial:
            return None
        return panel or None

    def _remember_probe(
        self,
        port: str,
        panel: str,
        usb_serial: str,
        *,
        hardware_sn: str = "",
    ) -> None:
        self._verify_cache[port] = (
            panel,
            usb_serial,
            normalize_hardware_serial(hardware_sn),
            time.monotonic(),
        )

    def _probe_port_identity(self, port: str, timeout: float):
        if not port or is_port_blocked_for_probe(port):
            return None
        try:
            identity = probe_panel_identity(port, timeout=timeout)
        except AttributeError:
            # pyserial hEvent-Race — nie den ganzen PCB-Scan abbrechen
            return None
        if identity:
            self._remember_probe(
                port,
                identity.panel,
                "",
                hardware_sn=identity.hardware_sn,
            )
        return identity

    def _probe_port(self, port: str, timeout: float) -> str | None:
        identity = self._probe_port_identity(port, timeout)
        return identity.panel if identity else None

    def _probe_ports_parallel(
        self,
        jobs: list[tuple[str, float]],
    ) -> dict[str, tuple[str | None, str]]:
        if not jobs or is_flash_session_active():
            return {}
        jobs = [
            (port, timeout)
            for port, timeout in jobs
            if not is_port_blocked_for_probe(port)
        ]
        if not jobs:
            return {}
        results: dict[str, tuple[str | None, str]] = {}
        for port, timeout in jobs:
            try:
                identity = probe_panel_identity(port, timeout=timeout)
            except Exception:
                identity = None
            panel = identity.panel if identity else None
            hardware_sn = identity.hardware_sn if identity else ""
            results[port] = (panel, hardware_sn)
            if panel:
                self._remember_probe(port, panel, "", hardware_sn=hardware_sn)
            if len(jobs) > 1:
                time.sleep(0.3)
        return results

    def _reconcile_ports_by_probe(
        self,
        devices: list[SerialPortInfo],
        *,
        probe_timeout: float = PROBE_TIMEOUT_SECONDS,
        only_unassigned: bool = False,
    ) -> None:
        probe_jobs: list[tuple[str, float]] = []
        device_by_port: dict[str, SerialPortInfo] = {}
        live_norm = set(_serial_devices.live_port_modules_snapshot().keys())
        has_eeprom_boards = any(
            is_eeprom_hardware_serial(board.module_serial)
            for board in self._boards
        )
        fast_timeout = min(probe_timeout, HOT_PLUG_PROBE_TIMEOUT) if has_eeprom_boards else probe_timeout

        for device in devices:
            port_norm = (device.port or "").strip().upper()
            if port_norm in live_norm:
                continue
            if not any(controller_matches(board.controller, device) for board in self._boards):
                continue
            assigned = self._board_on_port(device.port)
            if only_unassigned and assigned is not None and assigned.usb_connected:
                if self._port_firmware_matches_board(device.port, assigned.module_name):
                    continue
            if assigned is not None and assigned.usb_connected:
                if self._port_firmware_matches_board(device.port, assigned.module_name):
                    continue
                self._clear_port_assignments(device.port)
            probe_jobs.append((device.port, fast_timeout))
            device_by_port[device.port] = device

        for port, (panel, hardware_sn) in self._probe_ports_parallel(probe_jobs).items():
            device = device_by_port.get(port)
            if device is None:
                continue
            probed_panel = ""
            probed_sn = normalize_hardware_serial(hardware_sn)
            if panel:
                panel = normalize_panel_name(panel)
                probed_panel = panel
                self._remember_probe(
                    port,
                    panel,
                    device.usb_serial,
                    hardware_sn=probed_sn,
                )
            elif not panel:
                assigned = self._board_on_port(port)
                cached = self._cached_panel(port, device.usb_serial)
                if assigned is not None and assigned.usb_connected:
                    panel = normalize_panel_name(assigned.module_name)
                    probed_panel = panel
                elif cached:
                    panel = normalize_panel_name(cached)
                    probed_panel = panel
                else:
                    retry = probe_panel_identity(
                        port, timeout=min(probe_timeout + 1.0, 2.0)
                    )
                    if retry:
                        panel = normalize_panel_name(retry.panel)
                        probed_panel = panel
                        probed_sn = normalize_hardware_serial(retry.hardware_sn)
                        self._remember_probe(
                            port,
                            panel,
                            device.usb_serial,
                            hardware_sn=probed_sn,
                        )
            if not panel:
                panel = self._guess_panel_from_usb_serial(device)
            if not panel:
                panel = self._guess_panel_from_last_serial_port(port, device)
            if not panel:
                assigned = self._board_on_port(port)
                if assigned is not None:
                    panel = normalize_panel_name(assigned.module_name)
            if not panel:
                panel = self._guess_panel_exclusive_bind(port, device)
                if panel:
                    panel = normalize_panel_name(panel)
            if not panel:
                continue
            target = self._find_board_for_panel(
                panel,
                device,
                hardware_sn=probed_sn,
            )
            if target is None:
                # Firmware-Probe ist autoritativ: meldet die Firmware ein Panel,
                # für das es noch kein Board gibt (z. B. frisch geflashtes FLOOD-LT),
                # legen wir es an. So taucht es automatisch in Fenix Connect auf und
                # der Port wird korrekt gebunden — unabhängig von veralteten
                # USB-Topologie-Zuordnungen (sonst „erbt" es ein altes Panel).
                if probed_panel and probed_panel == panel:
                    target = self.ensure_board_for_module(
                        panel,
                        controller=getattr(device, "controller", "")
                        or "pro_micro",
                    )
                    _log.warning(
                        "[PCBManager] Firmware meldet neues Panel '%s' auf %s — "
                        "Board automatisch angelegt.",
                        panel,
                        port,
                    )
                if target is None:
                    continue
            if probed_sn and is_eeprom_hardware_serial(probed_sn):
                _log.info(
                    "[PCBManager] EEPROM-SN %s → %s auf %s",
                    probed_sn,
                    target.name,
                    port,
                )
            current = self._board_on_port(port)
            if (
                current is not None
                and current.id == target.id
                and current.module_name == panel
            ):
                self._bind_board(target, device, panel, hardware_sn=probed_sn)
                continue
            self._clear_port_assignments(port)
            self._bind_board(target, device, panel, hardware_sn=probed_sn)
            if probed_sn:
                self._clear_hardware_sn_from_other_boards(target, probed_sn)

    def _board_on_port(self, port_name: str) -> PcbBoard | None:
        for board in self._boards:
            if board.usb_connected and board.serial_port == port_name:
                return board
        return None

    def _find_board_for_panel(
        self,
        panel_name: str,
        device: SerialPortInfo,
        *,
        hardware_sn: str = "",
    ) -> PcbBoard | None:
        panel_name = normalize_panel_name(panel_name)
        hardware_sn = normalize_hardware_serial(hardware_sn)
        if hardware_sn and is_eeprom_hardware_serial(hardware_sn):
            match = self._find_board_by_hardware_sn(
                hardware_sn,
                panel_name=panel_name,
            )
            if match is not None:
                return match

        if device.usb_serial and self._is_firmware_serial(device.usb_serial):
            serial_matches = [
                board
                for board in self._boards
                if panel_matches_board_module(panel_name, board.module_name)
                and board.usb_serial
                and board.usb_serial.upper() == device.usb_serial.upper()
                and controller_matches(board.controller, device)
            ]
            if len(serial_matches) == 1:
                return serial_matches[0]

        current = self._board_on_port(device.port)
        if current is not None and panel_matches_board_module(panel_name, current.module_name):
            return current
        unassigned = self._find_unassigned_board(panel_name, device, hardware_sn=hardware_sn)
        if unassigned is not None:
            return unassigned
        candidates: list[PcbBoard] = []
        for board in self._boards:
            if not panel_matches_board_module(panel_name, board.module_name):
                continue
            if not controller_matches(board.controller, device):
                continue
            if board.usb_connected and board.serial_port != device.port:
                continue
            if is_eeprom_hardware_serial(board.module_serial):
                if hardware_sn and normalize_hardware_serial(board.module_serial) != hardware_sn:
                    continue
            candidates.append(board)
        if not candidates:
            return None
        port_key = (device.port or "").strip().upper()
        canonical = canonical_module_name(panel_name)

        def _rank(board: PcbBoard) -> tuple[int, int, int]:
            score = 0
            if canonical and canonical_module_name(board.module_name) == canonical:
                score += 100
            if hardware_sn and normalize_hardware_serial(board.module_serial) == hardware_sn:
                score += 80
            if (board.last_serial_port or "").strip().upper() == port_key:
                score += 40
            if is_eeprom_hardware_serial(board.module_serial):
                score += 20
            if board.pilot_seat:
                score += 5
            return (score, 1 if board.usb_connected else 0, -len(board.name))

        candidates.sort(key=_rank, reverse=True)
        best = candidates[0]
        if len(candidates) > 1 and _rank(candidates[0]) == _rank(candidates[1]):
            return None
        return best

    def _clear_port_assignments(self, port_name: str) -> None:
        for other in self._boards:
            if other.serial_port == port_name:
                other.serial_port = ""
                other.usb_connected = False
                other.msfs_active = False
        self._verify_cache.pop(port_name, None)

    def _unassigned_ports(self, controller: str) -> list[SerialPortInfo]:
        assigned = {
            board.serial_port
            for board in self._boards
            if board.usb_connected and board.serial_port
        }
        ports: list[SerialPortInfo] = []
        for device in self._list_ports_cached():
            if device.port in assigned:
                continue
            if controller_matches(controller, device):
                ports.append(device)
        return ports

    def _can_exclusive_bind(self, board: PcbBoard, device: SerialPortInfo) -> bool:
        if board.usb_connected:
            return False
        unassigned_boards = [
            candidate
            for candidate in self._boards
            if not candidate.usb_connected and controller_matches(candidate.controller, device)
        ]
        unassigned_ports = self._unassigned_ports(board.controller)
        return (
            len(unassigned_boards) == 1
            and unassigned_boards[0].id == board.id
            and len(unassigned_ports) == 1
            and unassigned_ports[0].port == device.port
        )

    def _guess_panel_exclusive_bind(
        self,
        port_name: str,
        device: SerialPortInfo,
    ) -> str | None:
        if self._board_on_port(port_name) is not None:
            return None

        candidates = [
            board
            for board in self._boards
            if not board.usb_connected and controller_matches(board.controller, device)
        ]
        unassigned_ports = self._unassigned_ports(device.controller)
        if len(candidates) == 1 and len(unassigned_ports) == 1 and unassigned_ports[0].port == port_name:
            return candidates[0].module_name
        return None

    def _guess_panel_from_usb_serial(self, device: SerialPortInfo) -> str | None:
        if not device.usb_serial:
            return None
        candidates = [
            board
            for board in self._boards
            if not board.usb_connected
            and board.usb_serial.upper() == device.usb_serial.upper()
            and controller_matches(board.controller, device)
        ]
        if len(candidates) != 1:
            return None
        return candidates[0].module_name

    def _find_unassigned_board(
        self,
        panel_name: str,
        device: SerialPortInfo,
        *,
        hardware_sn: str = "",
    ) -> PcbBoard | None:
        canonical = canonical_module_name(panel_name)
        port_key = (device.port or "").strip().upper()
        sn_key = normalize_hardware_serial(hardware_sn)
        matches: list[PcbBoard] = []
        for board in self._boards:
            if board.usb_connected:
                continue
            if not panel_matches_board_module(panel_name, board.module_name):
                continue
            if not controller_matches(board.controller, device):
                continue
            matches.append(board)
        if not matches:
            return None
        if len(matches) == 1:
            return matches[0]

        def _rank(board: PcbBoard) -> tuple[int, int]:
            score = 0
            if canonical and canonical_module_name(board.module_name) == canonical:
                score += 100
            if sn_key and normalize_hardware_serial(board.module_serial) == sn_key:
                score += 80
            if (board.last_serial_port or "").strip().upper() == port_key:
                score += 40
            if is_eeprom_hardware_serial(board.module_serial):
                score += 20
            return (score, 1 if board.usb_serial else 0)

        matches.sort(key=_rank, reverse=True)
        if _rank(matches[0]) == _rank(matches[1]):
            return None
        return matches[0]

    def _bind_board(
        self,
        board: PcbBoard,
        device: SerialPortInfo,
        panel_name: str,
        *,
        hardware_sn: str = "",
    ) -> None:
        self._clear_usb_serial_from_other_boards(board, device.usb_serial)
        board.serial_port = device.port
        board.last_serial_port = device.port
        board.usb_serial = device.usb_serial
        board.usb_connected = True
        probed = normalize_panel_name(panel_name)
        if probed:
            # Wichtig: kompatible Identitäten (z. B. Legacy-Feltypaede für Chrono/Autobrake)
            # dürfen den konfigurierten Board-Typ nicht auf PED/ECAM umbiegen.
            if not panel_matches_board_module(probed, board.module_name):
                canonical = canonical_module_name(probed)
                if canonical:
                    board.module_name = canonical
                else:
                    board.module_name = probed
        sn = normalize_hardware_serial(hardware_sn)
        if sn and is_eeprom_hardware_serial(sn):
            board.module_serial = sn
        elif not is_eeprom_hardware_serial(board.module_serial):
            board.module_serial = ""
        self._scrub_duplicate_usb_serials()
        self._scrub_duplicate_last_ports()
        self._sync_active_after_usb_topology_change()

    def _sync_active_after_usb_topology_change(self) -> None:
        """Nach USB-Topologie nur noch nicht verbundene Boards aus bridge_active entfernen."""
        stale = [
            board_id
            for board_id in self._bridge_active_board_ids
            if not any(
                b.id == board_id and b.usb_connected for b in self._boards
            )
        ]
        for board_id in stale:
            self._bridge_active_board_ids.discard(board_id)
        self._sync_msfs_active_flags()

    def _migrate_legacy_names(self) -> None:
        changed = False
        for board in self._boards:
            migrated = LEGACY_MODULE_NAMES.get(board.module_name)
            if migrated and board.module_name != migrated:
                board.module_name = migrated
                changed = True
            canonical = canonical_module_name(board.module_name)
            if canonical and board.module_name != canonical:
                board.module_name = canonical
                changed = True
        if self._prune_stale_board_duplicates():
            changed = True
        if changed:
            self._schedule_save(flush=True)

    def _prune_stale_board_duplicates(self) -> bool:
        """Leere Doppel-Einträge entfernen (z. B. zweites ACP ohne SN/USB)."""
        remove_ids: set[str] = set()
        by_canonical: dict[str, list[PcbBoard]] = {}
        for board in self._boards:
            key = canonical_module_name(board.module_name)
            if key in {"ACP", "ACP-FO", "RMP", "RMP-FO"}:
                by_canonical.setdefault(key, []).append(board)

        def _board_score(item: PcbBoard) -> tuple[int, int, int]:
            score = 0
            if is_eeprom_hardware_serial(item.module_serial):
                score += 100
            if (item.usb_serial or "").strip():
                score += 20
            if (item.last_serial_port or "").strip():
                score += 10
            if (item.serial_port or "").strip():
                score += 5
            return (score, len(item.source_file or ""), len(item.name or ""))

        for _key, group in by_canonical.items():
            if len(group) <= 1:
                continue
            ranked = sorted(group, key=_board_score, reverse=True)
            # ranked[0] (der Board mit dem hoechsten Score) bleibt bewusst erhalten --
            # die Schleife unten iteriert nur ueber ranked[1:], also alles AUSSER dem
            # bestbewerteten Board.
            for board in ranked[1:]:
                if _board_score(board)[0] <= 0:
                    remove_ids.add(board.id)
                    continue
                if (
                    not is_eeprom_hardware_serial(board.module_serial)
                    and not (board.usb_serial or "").strip()
                    and not (board.last_serial_port or "").strip()
                ):
                    remove_ids.add(board.id)
        if not remove_ids:
            return False
        self._boards = [board for board in self._boards if board.id not in remove_ids]
        return True

    def _dedupe_serial_port_assignments(self) -> bool:
        """Ein COM-Port darf nur an ein Board gebunden sein."""
        by_port: dict[str, list[PcbBoard]] = {}
        for board in self._boards:
            port = (board.serial_port or "").strip().upper()
            if port:
                by_port.setdefault(port, []).append(board)
        changed = False
        for boards in by_port.values():
            if len(boards) <= 1:
                continue

            def _score(item: PcbBoard) -> tuple[int, int, int]:
                score = 0
                if is_eeprom_hardware_serial(item.module_serial):
                    score += 100
                if (item.usb_serial or "").strip():
                    score += 20
                if item.usb_connected:
                    score += 10
                if item.msfs_active:
                    score += 5
                return (score, 1 if item.usb_connected else 0, len(item.name or ""))

            keeper = max(boards, key=_score)
            for board in boards:
                if board.id == keeper.id:
                    continue
                if board.serial_port:
                    board.last_serial_port = board.last_serial_port or board.serial_port
                    board.serial_port = ""
                    board.usb_connected = False
                    board.msfs_active = False
                    changed = True
        return changed

    def _guess_panel_from_last_serial_port(
        self,
        port_name: str,
        device: SerialPortInfo,
    ) -> str | None:
        if self._board_on_port(port_name) is not None:
            return None
        port_key = port_name.strip().upper()
        matches = [
            board
            for board in self._boards
            if not board.usb_connected
            and controller_matches(board.controller, device)
            and board.last_serial_port
            and board.last_serial_port.strip().upper() == port_key
        ]
        if len(matches) == 1:
            return matches[0].module_name
        return None

    def _find_device(self, port_name: str) -> SerialPortInfo | None:
        port_key = port_name.strip().upper()
        if not port_key:
            return None
        for device in self._list_ports_cached():
            if device.port == port_key:
                return device
        known_serials = [board.usb_serial for board in self._boards if board.usb_serial]
        return resolve_serial_port_device(port_key, known_usb_serials=known_serials)

    def _find_by_source(self, source_file: str) -> PcbBoard | None:
        for board in self._boards:
            if board.source_file == source_file:
                return board
        return None

    def _find_by_id(self, board_id: str) -> PcbBoard | None:
        for board in self._boards:
            if board.id == board_id:
                return board
        return None

    def _schedule_save(self, *, flush: bool = False) -> None:
        if flush:
            self._flush_save()
            return
        with self._save_lock:
            if self._save_timer is not None:
                self._save_timer.cancel()
            timer = threading.Timer(SAVE_DEBOUNCE_SECONDS, self._flush_save)
            timer.daemon = True
            self._save_timer = timer
            timer.start()

    def _flush_save(self) -> None:
        with self._save_lock:
            if self._save_timer is not None:
                self._save_timer.cancel()
                self._save_timer = None
        self._storage_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"boards": [board.to_dict() for board in self._boards]}
        self._storage_path.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    def _load(self) -> None:
        if not self._storage_path.exists():
            return
        try:
            payload = json.loads(self._storage_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        self._boards = [PcbBoard.from_dict(item) for item in payload.get("boards", [])]
        self._scrub_duplicate_usb_serials()
        self._scrub_duplicate_last_ports()
        self._warn_duplicate_eeprom_sns()
        self._sanitize_persisted_connection_state()

    def _warn_duplicate_eeprom_sns(self) -> None:
        """Gleiche EEPROM-SN auf mehreren Boards verhindert korrekte COM-Zuordnung."""
        by_sn: dict[str, list[PcbBoard]] = {}
        for board in self._boards:
            sn = normalize_hardware_serial(board.module_serial)
            if not is_eeprom_hardware_serial(sn):
                continue
            by_sn.setdefault(sn, []).append(board)
        for sn, group in by_sn.items():
            if len(group) <= 1:
                continue
            names = ", ".join(
                f"{b.name or b.module_name} ({b.module_name})" for b in group
            )
            _log.error(
                "[PCBManager] Doppelte EEPROM-SN %s auf: %s — "
                "Tab PCBs prüfen (jede Platine braucht eigene SN).",
                sn,
                names,
            )

    def _sanitize_persisted_connection_state(self) -> None:
        """Gespeicherten Online-Status nicht blind vertrauen — Scan entscheidet."""
        changed = False
        for board in self._boards:
            if board.usb_connected or board.msfs_active:
                if board.serial_port:
                    board.last_serial_port = board.last_serial_port or board.serial_port
                board.serial_port = ""
                board.usb_connected = False
                board.msfs_active = False
                changed = True
        if changed:
            self._schedule_save(flush=True)

    def _scrub_duplicate_last_ports(self) -> bool:
        """Doppelt zwischengespeicherte last_serial_port-Werte entfernen.

        HINTERGRUND (live beobachtet, siehe bridge_run.log 17:55-17:58): Windows
        vergibt COM-Nummern im Laufe der Zeit neu (Neustarts, Hub-Aussetzer,
        Firmware-Flashing). Wenn Board A frueher auf COM17 lief und spaeter
        Board B dieselbe COM-Nummer zugewiesen bekommt, bleibt board_A.
        last_serial_port == "COM17" in data/pcbs.json stehen (last_serial_port
        wird nur als Beschleunigungs-Hinweis fuer den naechsten Reconnect
        genutzt, nie aktiv validiert). Ergebnis: BEIDE Boards versuchen beim
        naechsten Start denselben Port zu belegen -- das aeusserte sich live
        als "Chrono: COM17 im Bootloader" Log-Spam, WAEHREND das echte Board
        auf diesem Port (RMP-FO) noch verbunden werden wollte, und verzoegerte
        dessen Connect um ueber eine Minute. _scrub_duplicate_usb_serials()
        (oben) deckt nur die Windows-PNP-ID (usb_serial) ab, nicht diesen
        separaten last_serial_port-Cache. Fix: bei einer Kollision wird
        last_serial_port bei ALLEN beteiligten Boards geloescht (nicht nur bei
        einem geraten "Verlierer") -- der normale Scan/Identify-Pfad findet
        den richtigen Port ohnehin zuverlaessig ueber USB-Serial/Firmware-
        IDENT neu, nur eben ohne den (hier ohnehin irreführenden) Bootstrap-
        Hinweis.
        """
        by_port: dict[str, list[PcbBoard]] = {}
        for board in self._boards:
            port = (board.last_serial_port or "").strip().upper()
            if not port:
                continue
            by_port.setdefault(port, []).append(board)
        changed = False
        for boards in by_port.values():
            if len(boards) <= 1:
                continue
            for board in boards:
                if board.last_serial_port:
                    board.last_serial_port = ""
                    changed = True
        if changed:
            self._schedule_save()
        return changed

    @staticmethod
    def _is_windows_usb_topology(usb_serial: str) -> bool:
        return "&" in (usb_serial or "")

    def _scrub_duplicate_usb_serials(self) -> bool:
        """Windows-PNP-IDs (5&30741CDD&0&9) nur am verbundenen Board behalten."""
        by_key: dict[str, list[PcbBoard]] = {}
        for board in self._boards:
            key = (board.usb_serial or "").strip().upper()
            if not key or not self._is_windows_usb_topology(key):
                continue
            by_key.setdefault(key, []).append(board)
        changed = False
        for boards in by_key.values():
            if len(boards) <= 1:
                continue
            keeper = next((b for b in boards if b.usb_connected), None)
            for board in boards:
                if keeper is not None and board.id == keeper.id:
                    continue
                if board.usb_serial:
                    board.usb_serial = ""
                    changed = True
        if changed:
            self._schedule_save()
        return changed
