"""Orchestrierung: COM-Scan, Panel-IDENT, WASM, Fenix-Bridge, MCDU.

Kein Hardcoding von COM-Ports. Jeder Port hat eigenen Open-Lock
(siehe app.services.serial_devices) — ein hängender Port blockiert keine anderen.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Qt, Signal

from app.services.bridge_autoconnect import BridgeAutoConnect
from app.services.config_loader import load_config
from app.services.fenix_bridge import FenixBridge
from app.services.mcdu_autoconnect import McduAutoConnect
from app.services.mcdu_fenix_bridge import McduFenixBridge
from app.services.pcb_manager import PcbManager
from app.services.settings_manager import SettingsManager
from app.services.winwing_hid_device import WinwingHidDevice

_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class PanelRow:
    port: str
    panel: str
    hardware_sn: str
    active: bool
    status: str
    board_name: str
    controller: str
    usb_serial: str
    module_name: str = ""
    zone: str = "other"


@dataclass(frozen=True)
class HubStatus:
    msfs: bool
    bridge: bool
    mcdu: bool
    port_count: int
    active_count: int
    msfs_label: str
    bridge_label: str
    mcdu_label: str


class PanelHub(QObject):
    """Dünne Schicht über PcbManager + FenixBridge + WASM + MCDU."""

    rows_changed = Signal()
    status_changed = Signal(object)  # HubStatus
    log_line = Signal(str, str)

    def __init__(self, base_dir: str | Path | None = None, parent=None) -> None:
        super().__init__(parent)
        self._base = Path(base_dir or Path.cwd())
        self._settings = SettingsManager()
        from app.services.swr_sound_service import SwrSoundService
        from app.services.swr_volume_router import register_swr_service

        self._swr_service = SwrSoundService(self._settings, parent=self)
        register_swr_service(self._swr_service)
        try:
            self._swr_service._register_listeners()
        except Exception:
            pass

        # Tür-Display UDP (Fire-and-Forget) – entkoppelt von Panel-Bridge
        from app.services.door_display_udp import DoorDisplayUdpDispatcher

        # Lokal-Test Default: 127.0.0.1 — Pi: DOOR_DISPLAY_HOST=192.168.x.x setzen
        door_host = os.environ.get("DOOR_DISPLAY_HOST", "127.0.0.1")
        self._door_udp = DoorDisplayUdpDispatcher(
            host=str(door_host),
            port=int(os.environ.get("DOOR_DISPLAY_PORT", "5005")),
            enabled=os.environ.get("DOOR_DISPLAY_UDP", "1") != "0",
            parent=self,
        )

        # Fenix-LVars über eigenen Community-WASM (fenix-panel-bridge).
        self._settings.migrate_sim_backend_to_wasm()
        try:
            self._settings.set_sim_backend("wasm")
            self._settings.set_wasm_auto_start_host(True)
        except Exception:
            pass
        try:
            self._settings.set_bridge_wait_for_sim(False)
        except Exception:
            pass

        loaded = load_config(self._base / "config")
        self._mappings = dict(loaded.mappings)

        self._pcb = PcbManager(self._base / "data" / "pcbs.json")
        self._pcb.set_probe_skip_modules({"ACP", "ACP-FO"})
        self._bridge = FenixBridge(self._settings)
        self._bridge.set_local_skip_modules({"ACP", "ACP-FO"})
        self._own_wasm_backend = None

        from panel_hub.acp_sidecar_host import AcpSidecarHost

        self._acp_sidecar = AcpSidecarHost(
            log=lambda m, l: self.log_line.emit(m, l),
            settings=self._settings,
            parent=self,
        )
        self._bridge.set_acp_sidecar_led_hook(self._acp_sidecar.bridge_led_hook)
        from panel_hub.acp_sim_led_sync import AcpSimLedSync

        self._acp_sim_led = AcpSimLedSync(self._acp_sidecar, parent=self)
        from panel_hub.acp_passenger_call_bridge import AcpPassengerCallBridge

        self._acp_pax_bridge = AcpPassengerCallBridge(self._acp_sidecar, parent=self)
        self._acp_sidecar.set_pax_bridge(self._acp_pax_bridge)
        self._acp_sidecar.set_sim_led_push(
            lambda: self._acp_sim_led._push_all(force=False)
        )
        self._acp_sidecar.set_on_sidecar_active(self._on_acp_sidecar_active)

        self._mcdu_device = WinwingHidDevice(parent=self)
        self._mcdu_bridge = McduFenixBridge(
            self._mcdu_device, self._settings, parent=self
        )
        self._mcdu_autoconnect = McduAutoConnect(self._mcdu_device, parent=self)

        self._autoconnect = BridgeAutoConnect(
            self._pcb,
            self._bridge,
            sim_connected=self.is_msfs_connected,
            wait_for_sim=False,
            parent=self,
        )
        self._autoconnect.set_mappings(self._mappings)

        from app.ui.controllers.usb_hotplug_coordinator import UsbHotplugCoordinator

        self._hotplug = UsbHotplugCoordinator(
            self._pcb, self._bridge, parent=self
        )
        # 1s war zu aggressiv: falsche „Topologie“-Events → release aller Ports
        # + AutoConnect → wirkte wie USB-Unterbrechung.
        self._hotplug.set_interval_ms(2500)
        self._hotplug.topology_changed.connect(
            self._on_usb_topology_changed, Qt.ConnectionType.QueuedConnection
        )

        self._pcb.boards_changed.connect(self._emit_ui, Qt.ConnectionType.QueuedConnection)
        self._pcb.com_port_migrated.connect(
            self._on_com_port_migrated, Qt.ConnectionType.QueuedConnection
        )
        self._bridge.pcb_active_changed.connect(
            self._on_bridge_pcb_active, Qt.ConnectionType.QueuedConnection
        )
        self._pcb.scan_finished.connect(self._on_pcb_scan_finished, Qt.ConnectionType.QueuedConnection)
        self._bridge.state_changed.connect(self._on_bridge_state, Qt.ConnectionType.QueuedConnection)
        self._bridge.log_message.connect(self.log_line, Qt.ConnectionType.QueuedConnection)
        try:
            from app.services.sim_backend.wasm_push import add_listener

            add_listener(self._on_wasm_live)
        except Exception:
            pass
        self._mcdu_bridge.log_message.connect(self.log_line, Qt.ConnectionType.QueuedConnection)
        self._mcdu_bridge.state_changed.connect(self._on_mcdu_state, Qt.ConnectionType.QueuedConnection)
        self._mcdu_device.connected_changed.connect(
            self._on_mcdu_device, Qt.ConnectionType.QueuedConnection
        )

        self._ui_timer = QTimer(self)
        self._ui_timer.setInterval(800)
        self._ui_timer.timeout.connect(self._safe_emit_ui)

        self._scan_timer = QTimer(self)
        self._scan_timer.setInterval(2500)
        self._scan_timer.timeout.connect(self._safe_refresh_ports)

        self._pedestal_usb_logged: dict[str, str] = {}
        self._acp_sidecar_bootstrapped = False
        self._acp_bootstrap_in_progress = False
        self._acp_bootstrap_attempts = 0
        self._last_msfs_log: bool | None = None
        self._last_port_set: frozenset[str] = frozenset()
        # Kurze USB-Hub-Drops (ACP-Open → RMP COM verschwindet 0.5–2s) nicht
        # sofort als „USB entfernt“ behandeln.
        self._usb_remove_pending: dict[str, float] = {}
        self._usb_remove_confirm_s = 4.0
        self._usb_debounce_timer = QTimer(self)
        self._usb_debounce_timer.setInterval(500)
        self._usb_debounce_timer.timeout.connect(self._flush_usb_remove_pending)
        self._autoconnect_started = False

    @property
    def settings(self) -> SettingsManager:
        return self._settings

    @property
    def pcb_manager(self) -> PcbManager:
        return self._pcb

    @property
    def bridge(self) -> FenixBridge:
        return self._bridge

    def start(self) -> None:
        self.log_line.emit("Panel Hub startet…", "info")
        self.log_line.emit(
            "Fix aktiv: Warn-Drossel + ACP-BL folgt INT LT PED (2026-07-20k).",
            "info",
        )
        self.log_line.emit(
            "Backend: fenix-panel-bridge + MobiFlight-WASM "
            "(Write-Channel: PanelHubRmp — alle Panels).",
            "info",
        )
        self._log_wasm_community_status()
        self.log_line.emit(
            "Panels: jedes Panel eigener COM + eigene Firmware — kein gegenseitiges Blockieren.",
            "info",
        )
        self.log_line.emit(
            f"Mappings geladen: {', '.join(sorted(self._mappings.keys())) or '(keine)'}",
            "info",
        )
        boards = list(self._pcb.boards)
        self.log_line.emit(f"Bekannte Panels in pcbs.json: {len(boards)}", "info")
        self._warn_acp_usb(boards)
        self._ui_timer.start()
        self._scan_timer.start()
        try:
            self._hotplug.start()
        except Exception as exc:
            self.log_line.emit(f"USB-Hotplug Start fehlgeschlagen: {exc}", "warn")
        self.refresh_ports()
        self._emit_ui()
        # WASM verbindet die Bridge selbst (Hintergrund-Thread) — kein reset/acquire
        # auf dem UI-Thread (das hat zuvor UI eingefroren und Abstürze ausgelöst).
        # Reihenfolge: erst COM-Scan + Bridge (RMP/TCAS/WXR), dann ACP-Sidecar —
        # nicht parallel (sonst „kurz belegt“, falsche COMs, ACP ohne IDENT).
        QTimer.singleShot(100, self._start_mobiflight_wasm)
        QTimer.singleShot(600, self._start_autoconnect)
        # ACP erst nach RMP/TCAS — sonst Hub-Brownout (RMP winerror 22) + WASM-Flood.
        QTimer.singleShot(10000, self._try_bootstrap_acp_sidecars)
        QTimer.singleShot(8000, self._warn_offline_critical_panels)
        QTimer.singleShot(1900, lambda: self._acp_sim_led.start())
        QTimer.singleShot(1950, lambda: self._acp_pax_bridge.start())
        QTimer.singleShot(500, self._start_mcdu)
        QTimer.singleShot(950, lambda: self._swr_service.begin_monitor())
        QTimer.singleShot(1000, self._start_door_display_udp)
        QTimer.singleShot(800, self._refresh_msfs_status_label)

    def _start_door_display_udp(self) -> None:
        try:
            self._door_udp.start()
            self.log_line.emit(
                f"Tür-Display UDP → {self._door_udp.host}:{self._door_udp.port}",
                "info",
            )
        except Exception as exc:
            self.log_line.emit(f"Tür-Display UDP Startfehler: {exc}", "warn")

    def stop(self) -> None:
        self._scan_timer.stop()
        self._ui_timer.stop()
        try:
            self._door_udp.stop()
        except Exception:
            pass
        try:
            self._hotplug.stop()
        except Exception:
            pass
        try:
            self._autoconnect.stop()
        except Exception:
            pass
        try:
            self._acp_sim_led.stop()
        except Exception:
            pass
        try:
            self._acp_pax_bridge.stop()
        except Exception:
            pass
        # ACP-COMs zuerst freigeben (LED aus), dann Bridge-Hardware dimmen.
        try:
            self._acp_sidecar.stop(wait=True, timeout=4.0)
        except Exception:
            pass
        try:
            self._bridge.shutdown(blocking=True)
        except Exception:
            pass
        try:
            self._mcdu_autoconnect.stop()
        except Exception:
            pass
        try:
            self._mcdu_bridge.stop()
        except Exception:
            pass
        try:
            self._mcdu_device.close_device()
        except Exception:
            pass
        try:
            from app.services.wasm_interface_service import WasmInterfaceService

            WasmInterfaceService.instance().shutdown()
        except Exception:
            pass
        try:
            from app.services.sim_backend.shared import release_shared_sim_backend

            release_shared_sim_backend()
        except Exception:
            pass
        self._own_wasm_backend = None

    def _log_pedestal_usb_status(self, boards) -> None:
        """TCAS/WXR — einmalig oder bei COM-Wechsel (kein 2,5s-Spam)."""
        try:
            from serial.tools import list_ports
            from CrewAnsagen.core.acp_sidecar import _match_port_by_usb_serial
        except Exception:
            return

        promicro_ports: dict[str, str] = {}
        for p in list_ports.comports():
            if (p.vid or 0) not in (0x1B4F, 0x2341):
                continue
            port = str(p.device or "").strip()
            sn = str(p.serial_number or "").strip().upper()
            if port:
                promicro_ports[sn] = port

        for module, label in (
            ("ATC-TCAS", "TCAS"),
            ("PED-WXR", "WXR"),
            ("PED-ECAM-SW", "ECAM"),
        ):
            board = next(
                (b for b in boards if getattr(b, "module_name", "") == module),
                None,
            )
            if board is None:
                continue
            usb = str(getattr(board, "usb_serial", "") or "").strip()
            live = _match_port_by_usb_serial(usb) if usb else ""
            if not live:
                for sn, port in promicro_ports.items():
                    if usb and usb.upper() in sn:
                        live = port
                        break
            assigned = str(getattr(board, "serial_port", "") or "").strip()
            port = live or assigned or str(getattr(board, "last_serial_port", "") or "").strip()
            state_key = f"{port}|{getattr(board, 'usb_connected', False)}"
            if self._pedestal_usb_logged.get(module) == state_key:
                continue
            self._pedestal_usb_logged[module] = state_key

            if port and port.upper() in {p.upper() for p in promicro_ports.values()}:
                if getattr(board, "usb_connected", False) or assigned:
                    self.log_line.emit(
                        f"{label}: am USB → {port} (eigenes Pro-Micro-USB).",
                        "ok",
                    )
                else:
                    self.log_line.emit(
                        f"{label}: {port} sichtbar — verbindet mit Bridge…",
                        "info",
                    )
                continue
            if module == "PED-WXR":
                mod_sn = str(getattr(board, "module_serial", "") or "").strip()
                hint = f" EEPROM {mod_sn}" if mod_sn else ""
                self.log_line.emit(
                    f"WXR: kein Pro-Micro-COM im USB-Scan{hint} — "
                    "eigenes USB-Kabel am WXR-Controller prüfen (nicht RMP/ACP-Hub). "
                    "Windows Geräte-Manager: „Arduino Micro“ / COM-Port.",
                    "warn",
                )
            elif module == "ATC-TCAS" and usb:
                self.log_line.emit(
                    f"TCAS: USB {usb} nicht sichtbar — Pro-Micro-USB am TCAS prüfen "
                    f"(zuletzt {getattr(board, 'last_serial_port', '') or '?'})",
                    "warn",
                )
            elif module == "PED-ECAM-SW":
                mod_sn = str(getattr(board, "module_serial", "") or "").strip()
                hint = f" EEPROM {mod_sn}" if mod_sn else ""
                self.log_line.emit(
                    f"ECAM: kein Pro-Micro-COM im USB-Scan{hint} — "
                    "eigenes USB-Kabel am ECAM-Controller prüfen.",
                    "warn",
                )

    def _warn_missing_wxr_usb(self, boards) -> None:
        """Legacy-Alias — Status kommt aus _log_pedestal_usb_status."""
        self._log_pedestal_usb_status(boards)

    def _warn_offline_critical_panels(self) -> None:
        """Nach Autoconnect: fehlende USB-Panels klar nennen (kein stilles „geht nicht“)."""
        try:
            from serial.tools import list_ports

            live = {
                str(getattr(p, "device", "") or "").strip().upper()
                for p in list_ports.comports()
            }
        except Exception:
            live = set()
        critical = (
            ("PED-ENG-START", "Engine-Start"),
            ("ACP-FO", "ACP First Officer"),
            ("RMP", "Captain RMP (links)"),
        )
        for module, label in critical:
            board = next(
                (
                    b
                    for b in self._pcb.boards
                    if str(getattr(b, "module_name", "") or "").strip() == module
                ),
                None,
            )
            if board is None:
                continue
            port = (
                str(getattr(board, "serial_port", "") or "").strip().upper()
                or str(getattr(board, "last_serial_port", "") or "").strip().upper()
            )
            if port and port in live:
                continue
            if bool(getattr(board, "usb_connected", False)) and port:
                continue
            last = port or "(kein COM gespeichert)"
            self.log_line.emit(
                f"{module}: nicht am USB ({label}, zuletzt {last}) — "
                "eigenes Pro-Micro-USB prüfen; ohne COM kommt nichts in MSFS an.",
                "warn",
            )

    def _warn_acp_usb(self, boards) -> None:
        """ACP Bootloader/missing früh im Log — Sidecar kann sonst nur „antwortet nicht“ melden."""
        from app.services.serial_devices import (
            is_eeprom_hardware_serial,
            normalize_hardware_serial,
            pro_micro_port_mode,
        )

        seen_sn: dict[str, str] = {}
        for board in boards:
            module = str(getattr(board, "module_name", "") or "").strip()
            if module not in {"ACP", "ACP-FO"}:
                continue
            sn = normalize_hardware_serial(getattr(board, "module_serial", "") or "")
            if not is_eeprom_hardware_serial(sn):
                continue
            if sn in seen_sn and seen_sn[sn] != module:
                self.log_line.emit(
                    f"ACP-Fehler: Captain und FO haben dieselbe EEPROM-SN ({sn}) — "
                    "Tab PCBs: FO muss ACP-57CBBDB4 haben, Captain ACP-C063046E.",
                    "warn",
                )
                break
            seen_sn[sn] = module

        for module in ("ACP", "ACP-FO"):
            board = next(
                (b for b in boards if getattr(b, "module_name", "") == module),
                None,
            )
            if board is None:
                continue
            usb = str(getattr(board, "usb_serial", "") or "").strip()
            mod_sn = str(getattr(board, "module_serial", "") or "").strip()
            port = (
                str(getattr(board, "serial_port", "") or "").strip()
                or str(getattr(board, "last_serial_port", "") or "").strip()
            )
            if port:
                continue
            try:
                from CrewAnsagen.core.acp_sidecar import _match_port_by_usb_serial

                live = _match_port_by_usb_serial(usb) if usb else ""
            except Exception:
                live = ""
            if live:
                continue
            port = (
                str(getattr(board, "serial_port", "") or "").strip()
                or str(getattr(board, "last_serial_port", "") or "").strip()
            )
            if not port:
                hint = f" EEPROM {mod_sn}" if mod_sn else ""
                if usb:
                    hint = f" USB {usb}{hint}"
                self.log_line.emit(
                    f"{module}: kein Live-COM{hint} — "
                    "Pro-Micro-USB am ACP prüfen (eigenes Kabel).",
                    "warn",
                )
                continue
            mode = pro_micro_port_mode(port, fast=True)
            seat = str(getattr(board, "seat_label", "") or module)
            if mode == "bootloader":
                self.log_line.emit(
                    f"{module}: {port} im Bootloader ({seat}) — "
                    "RST kurz / flash_panels.py → ACP flashen.",
                    "warn",
                )
            elif mode == "missing":
                usb = str(getattr(board, "usb_serial", "") or "").strip()
                hint = f" USB {usb}" if usb else ""
                try:
                    from CrewAnsagen.core.acp_sidecar import _match_port_by_usb_serial

                    live = _match_port_by_usb_serial(usb) if usb else ""
                except Exception:
                    live = ""
                if live and live.upper() != port.upper():
                    self.log_line.emit(
                        f"{module}: pcbs.json {port} veraltet — live am USB: {live}.",
                        "warn",
                    )
                else:
                    self.log_line.emit(
                        f"{module}: USB fehlt komplett{hint} — "
                        "eigenes Pro-Micro-USB-Kabel am ACP prüfen "
                        "(RMP hat kein Flachband; Flachband nur CPT-DOOR/Backlight).",
                        "warn",
                    )

    def _refresh_msfs_status_label(self) -> None:
        """Nur Status lesen — verbindet nicht selbst (kein UI-Block)."""
        try:
            from app.services.sim_backend.shared import peek_shared_sim_backend

            shared = peek_shared_sim_backend()
            if shared is not None:
                self._own_wasm_backend = shared
            if not self.is_msfs_connected():
                self.log_line.emit(
                    "MSFS noch offline — Bridge verbindet im Hintergrund…",
                    "warn",
                )
        except Exception as exc:
            self.log_line.emit(f"MSFS-Status: {exc}", "warn")
        self._emit_ui()

    def _log_wasm_community_status(self) -> None:
        """Prüft MSFS Community: MobiFlight (Pflicht für LVars) + fenix-panel-bridge."""
        community = Path(
            os.environ.get("LOCALAPPDATA", ""),
            "Packages",
            "Microsoft.Limitless_8wekyb3d8bbwe",
            "LocalCache",
            "Packages",
            "Community",
        )
        if not community.is_dir():
            community = Path(
                os.environ.get("LOCALAPPDATA", ""),
                "Packages",
                "Microsoft.FlightSimulator_8wekyb3d8bbwe",
                "LocalCache",
                "Packages",
                "Community",
            )
        if not community.is_dir():
            self.log_line.emit(
                "MSFS Community nicht gefunden — MobiFlight-WASM kann nicht geprüft werden.",
                "warn",
            )
            return
        mobi = community / "mobiflight-event-module" / "modules" / "MobiFlightWasmModule.wasm"
        fenix = community / "fenix-panel-bridge" / "modules" / "FenixPanelBridge.wasm"
        if fenix.is_file():
            self.log_line.emit(
                f"Community OK: fenix-panel-bridge (Hauptweg) — {fenix.name}",
                "ok",
            )
        else:
            self.log_line.emit(
                "FEHLT: Community\\fenix-panel-bridge — eigener WASM fehlt! "
                "scripts\\install-msfs-wasm.ps1 ausführen.",
                "error",
            )
        if mobi.is_file():
            self.log_line.emit(
                f"Community OK: mobiflight-event-module (RMP-Rotary ++/--) — {mobi.name}",
                "ok",
            )
        else:
            self.log_line.emit(
                "FEHLT: Community\\mobiflight-event-module — ohne MobiFlight "
                "drehen RMP-Encoder nicht (nur Tasten).",
                "error",
            )

    def _start_mobiflight_wasm(self) -> None:
        """MobiFlight-WASM parallel starten — nötig für RMP E_PED ++/-- Calc."""
        try:
            from app.services.wasm_interface_service import bootstrap_wasm_interface

            bootstrap_wasm_interface()
            self.log_line.emit("MobiFlight-WASM-Client gestartet (RMP-Encoder).", "info")
        except Exception as exc:
            self.log_line.emit(f"MobiFlight-WASM Start fehlgeschlagen: {exc}", "warn")

    def _safe_emit_ui(self) -> None:
        try:
            self._emit_ui()
        except Exception as exc:
            _log.exception("UI-Update fehlgeschlagen: %s", exc)

    def _safe_refresh_ports(self) -> None:
        try:
            self.refresh_ports()
        except Exception as exc:
            _log.exception("Port-Scan fehlgeschlagen: %s", exc)
            self.log_line.emit(f"Port-Scan Fehler (ignoriert): {exc}", "warn")

    def refresh_ports(self) -> None:
        if self._pcb.is_scanning:
            return
        # Bridge läuft: nur fehlende/neue Ports — keine Doppel-Opens (kein Blockieren).
        if self.is_bridge_running():
            if self._scan_timer.interval() < 8000:
                self._scan_timer.setInterval(8000)
            self._pcb.request_bridge_reconcile()
        else:
            if self._scan_timer.interval() != 2500:
                self._scan_timer.setInterval(2500)
            self._pcb.request_refresh(auto_identify=True, bridge_running=False)

    def _flush_usb_remove_pending(self) -> None:
        """Bestätigt USB-Removes erst nach Debounce — Hub-Brownouts ignorieren."""
        import time

        if not self._usb_remove_pending:
            self._usb_debounce_timer.stop()
            return
        try:
            from app.services.serial_devices import (
                list_serial_ports,
                release_ports_for_hotplug,
            )
        except Exception:
            return
        current = frozenset(
            (d.port or "").strip().upper()
            for d in list_serial_ports()
            if (d.port or "").strip()
        )
        now = time.monotonic()
        confirmed: set[str] = set()
        for port, since in list(self._usb_remove_pending.items()):
            if port in current:
                # Port wieder da — nur kurzer Drop
                self._usb_remove_pending.pop(port, None)
                continue
            if now - since >= self._usb_remove_confirm_s:
                confirmed.add(port)
                self._usb_remove_pending.pop(port, None)
        if not self._usb_remove_pending:
            self._usb_debounce_timer.stop()
        if not confirmed:
            return
        release_ports_for_hotplug(confirmed)
        self.log_line.emit(
            f"USB entfernt: {', '.join(sorted(confirmed))} — Ports freigegeben.",
            "warn",
        )
        self._pcb.quick_sync_disconnects()
        self._pcb.clear_ports_cache()
        self.refresh_ports()
        self._autoconnect.request_connect()

    def _on_usb_topology_changed(self) -> None:
        """USB ab/an: nur bei echtem Port-Add/Remove eingreifen — kein Global-Reset."""
        try:
            import time

            from app.services.serial_devices import (
                list_serial_ports,
                release_ports_for_hotplug,
            )

            current = frozenset(
                (d.port or "").strip().upper()
                for d in list_serial_ports()
                if (d.port or "").strip()
            )
            if not self._last_port_set:
                self._last_port_set = current
                return

            removed = self._last_port_set - current
            added = current - self._last_port_set
            self._last_port_set = current

            if not removed and not added:
                # Nur Board-Flags / Offline-Spam — laufende COMs nicht anfassen.
                self._emit_ui()
                return

            if removed:
                now = time.monotonic()
                for port in removed:
                    self._usb_remove_pending.setdefault(port, now)
                if not self._usb_debounce_timer.isActive():
                    self._usb_debounce_timer.start()
                self.log_line.emit(
                    f"USB kurz weg: {', '.join(sorted(removed))} — "
                    f"warte {self._usb_remove_confirm_s:.0f}s (Hub-Drop?).",
                    "info",
                )

            if added:
                # Wieder da → pending Remove verwerfen
                for port in added:
                    self._usb_remove_pending.pop(port, None)
                # Nur neue Ports freigeben — NICHT alle Quarantänen leeren
                # (das hat aktive ACP/RMP-Verbindungen gekillt).
                release_ports_for_hotplug(added)
                self.log_line.emit(
                    f"USB neu: {', '.join(sorted(added))} — verbinde…",
                    "ok",
                )

            self._pcb.clear_ports_cache()
            if added:
                self._pcb.invalidate_probe_cache()
            self.refresh_ports()
            self._autoconnect.request_connect()
            if (
                getattr(self, "_acp_sidecar_bootstrapped", False)
                and not getattr(self, "_acp_bootstrap_in_progress", False)
            ):
                try:
                    boards = list(self._pcb.boards)
                    if self._acp_sidecar.needs_refresh(boards):
                        self._acp_sidecar.start_for_boards(boards)
                except Exception as exc:
                    self.log_line.emit(f"ACP-Sidecar (Hotplug): {exc}", "warn")
            # MCDU nicht bei COM-Hotplug neu verbinden — HID-Reconnect = Windows-USB-Ton.
            self._emit_ui()
        except Exception as exc:
            _log.exception("Hotplug-Handler: %s", exc)
            self.log_line.emit(f"Hotplug Fehler (ignoriert): {exc}", "warn")

    def _on_com_port_migrated(self, label: str, old_port: str, new_port: str) -> None:
        old_clean = (old_port or "").strip()
        new_clean = (new_port or "").strip()
        if not new_clean or old_clean.upper() == new_clean.upper():
            return
        self.log_line.emit(
            f"{label}: COM-Wechsel {old_clean or '?'} → {new_clean} (automatisch)",
            "ok",
        )

    def _on_bridge_pcb_active(self, board_id: str, active: bool) -> None:
        if board_id in ("all_stopped", ""):
            return
        try:
            self._pcb.set_board_bridge_active(str(board_id), bool(active))
        except Exception:
            pass
        self._emit_ui()

    def _on_pcb_scan_finished(self) -> None:
        try:
            self._log_pedestal_usb_status(list(self._pcb.boards))
        except Exception as exc:
            self.log_line.emit(f"TCAS/WXR-Status: {exc}", "warn")
        # ACP nur nach Bootstrap oder wenn Sidecar nicht healthy — kein Restart-Loop.
        if getattr(self, "_acp_bootstrap_in_progress", False):
            self._emit_ui()
            return
        if getattr(self, "_acp_sidecar_bootstrapped", False):
            try:
                boards = list(self._pcb.boards)
                if self._acp_sidecar.needs_refresh(boards):
                    self._acp_sidecar.start_for_boards(boards)
            except Exception as exc:
                self.log_line.emit(f"ACP-Sidecar: {exc}", "warn")
        self._emit_ui()

    def _on_acp_sidecar_active(self, module: str) -> None:
        """Sidecar hat COM — Sim-LEDs sofort nachziehen (nicht erst beim nächsten Poll)."""
        QTimer.singleShot(120, lambda: self._acp_sim_led._push_all(force=True))
        QTimer.singleShot(180, self._sync_acp_annu_via_bridge)

    def _sync_acp_annu_via_bridge(self) -> None:
        """Sidecar aktiv — nur AcpSimLedSync, Bridge-COM bleibt frei für MUX."""
        try:
            self._acp_sim_led._push_all(force=True)
        except Exception as exc:
            _log.debug("ACP sim LED push: %s", exc)

    def _reconcile_acp_pcbs_from_ident(self) -> None:
        """COM-Port per EEPROM-SN zuordnen — IDENT-Sitz ist oft falsch (beide „ACP 1 CPT“)."""
        try:
            from CrewAnsagen.core.acp_sidecar import discover_acp_ports_by_serial
            from app.services.serial_devices import normalize_hardware_serial
        except ImportError:
            return
        by_sn = discover_acp_ports_by_serial()
        if not by_sn:
            return
        changed = False
        for board in self._pcb.boards:
            module = str(getattr(board, "module_name", "") or "").strip()
            if module not in {"ACP", "ACP-FO"}:
                continue
            stored = normalize_hardware_serial(
                getattr(board, "module_serial", "") or ""
            )
            if not stored or stored not in by_sn:
                continue
            port, live_sn = by_sn[stored]
            if live_sn and stored != live_sn:
                self.log_line.emit(
                    f"ACP: {board.name} EEPROM korrigiert "
                    f"({stored or '?'} → {live_sn} auf {port})",
                    "warn",
                )
                board.module_serial = live_sn
                changed = True
            if port and (board.serial_port or "").strip().upper() != port.strip().upper():
                board.serial_port = port
                board.last_serial_port = port
                board.usb_connected = True
                changed = True
        if changed:
            try:
                self._pcb.flush_pending_save()
            except Exception:
                try:
                    self._pcb._schedule_save(flush=True)
                except Exception:
                    pass

    def _try_bootstrap_acp_sidecars(self) -> None:
        """ACP erst wenn Bridge läuft — sonst COM43/44 „Zugriff verweigert“."""
        if getattr(self, "_acp_sidecar_bootstrapped", False):
            return
        self._acp_bootstrap_attempts = int(getattr(self, "_acp_bootstrap_attempts", 0)) + 1
        worker = getattr(self._bridge, "_worker", None)
        bridge_ready = bool(
            self._bridge.is_running
            and worker is not None
            and worker.isRunning()
        )
        if not bridge_ready and self._acp_bootstrap_attempts < 12:
            QTimer.singleShot(800, self._try_bootstrap_acp_sidecars)
            return
        self._bootstrap_acp_sidecars()

    def _release_tcas_com_ports(self) -> None:
        """TCAS-COM vor Bridge-Attach freigeben (ACP-Probe blockierte COM49)."""
        try:
            from app.services.serial_devices import (
                clear_stale_fenix_port_locks,
                release_port_ownership,
            )
        except ImportError:
            return
        for board in self._pcb.boards:
            if str(getattr(board, "module_name", "") or "").strip() != "ATC-TCAS":
                continue
            for raw in (
                getattr(board, "serial_port", ""),
                getattr(board, "last_serial_port", ""),
            ):
                port = str(raw or "").strip().upper()
                if not port:
                    continue
                try:
                    clear_stale_fenix_port_locks(port)
                    release_port_ownership(port, None, quarantine_ms=0)
                except Exception:
                    pass

    def _release_acp_com_ports(self) -> None:
        """Bridge/Probe-Locks auf ACP-COMs freigeben bevor der Sidecar öffnet."""
        try:
            from app.services.serial_devices import (
                clear_stale_fenix_port_locks,
                release_port_ownership,
            )
        except ImportError:
            return
        ports: set[str] = set()
        for board in self._pcb.boards:
            module = str(getattr(board, "module_name", "") or "").strip()
            if module not in {"ACP", "ACP-FO"}:
                continue
            for raw in (
                getattr(board, "serial_port", ""),
                getattr(board, "last_serial_port", ""),
            ):
                cleaned = str(raw or "").strip().upper()
                if cleaned:
                    ports.add(cleaned)
        for port in sorted(ports):
            try:
                clear_stale_fenix_port_locks(port)
                release_port_ownership(port, None, quarantine_ms=0)
            except Exception:
                pass

    def _bootstrap_acp_sidecars(self) -> None:
        """ACP Sidecar einmalig nach Bridge — kein refresh_ports (vermeidet Doppel-Start)."""
        if getattr(self, "_acp_sidecar_bootstrapped", False):
            return
        if getattr(self, "_acp_bootstrap_in_progress", False):
            return
        self._acp_bootstrap_in_progress = True
        boards = list(self._pcb.boards)
        try:
            self._release_acp_com_ports()
            self._release_tcas_com_ports()
            self._reconcile_acp_pcbs_from_ident()
            self._release_acp_com_ports()
            self._release_tcas_com_ports()
            self._acp_sidecar.start_for_boards(boards)
            self._acp_sidecar_bootstrapped = True
        except Exception as exc:
            self.log_line.emit(f"ACP-Sidecar: {exc}", "warn")
            self._acp_sidecar_bootstrapped = False
        finally:
            self._acp_bootstrap_in_progress = False
        QTimer.singleShot(600, lambda: self._acp_sim_led._push_all(force=True))
        # CPT-Start ist gestaffelt (~1s) — mehrfach nachziehen falls COM noch belegt
        QTimer.singleShot(2500, lambda: self._retry_acp_sidecars_if_missing(boards))
        QTimer.singleShot(7000, lambda: self._retry_acp_sidecars_if_missing(boards))
        QTimer.singleShot(15000, lambda: self._retry_acp_sidecars_if_missing(boards))
        self._emit_ui()

    def _retry_acp_sidecars_if_missing(self, boards) -> None:
        """Captain-COM war oft noch von Bridge belegt — kurz nach Start nachziehen."""
        if getattr(self, "_acp_bootstrap_in_progress", False):
            return
        try:
            if self._acp_sidecar.needs_refresh(boards):
                self._release_acp_com_ports()
                self._acp_sidecar.start_for_boards(boards)
        except Exception as exc:
            self.log_line.emit(f"ACP-Sidecar Retry: {exc}", "warn")

    def _start_autoconnect(self) -> None:
        if self._autoconnect_started:
            return
        self._autoconnect_started = True
        self.log_line.emit(
            "ACP: eigener Sidecar-Thread (LED/MUX) — getrennt von RMP-USB.",
            "info",
        )
        self._autoconnect.mark_initial_scan_done()
        self._autoconnect.start()
        self.log_line.emit(
            "Bridge AutoConnect aktiv (Panel ↔ Main ↔ MSFS).",
            "ok",
        )
        self._emit_ui()

    def _start_mcdu(self) -> None:
        self.log_line.emit("MCDU AutoConnect startet…", "info")
        self._mcdu_autoconnect.start()
        self.reconnect_mcdu()

    def reconnect_mcdu(self) -> None:
        self._mcdu_autoconnect.try_connect_now(log=lambda m, l: self.log_line.emit(m, l))
        if self._mcdu_device.is_connected:
            self._mcdu_bridge.start()
        self._emit_ui()

    def _on_bridge_state(self, _state) -> None:
        self._bridge.set_acp_sidecar_led_hook(self._acp_sidecar.bridge_led_hook)
        self._emit_ui()

    def _on_mcdu_state(self, _state) -> None:
        self._emit_ui()

    def _on_mcdu_device(self, connected: bool, label: str) -> None:
        if connected:
            self.log_line.emit(f"MCDU HID verbunden: {label}", "ok")
            self._mcdu_bridge.start()
        else:
            self.log_line.emit("MCDU HID getrennt.", "warn")
        self._emit_ui()

    def _on_wasm_live(self, live: bool) -> None:
        if live:
            QTimer.singleShot(400, lambda: self._acp_sim_led._push_all(force=True))
        self._emit_ui()

    def _emit_ui(self) -> None:
        status = self.hub_status()
        if status.msfs != self._last_msfs_log:
            self._last_msfs_log = status.msfs
            if status.msfs:
                self.log_line.emit("MSFS / WASM verbunden.", "ok")
            else:
                self.log_line.emit(
                    "MSFS / WASM offline — Sim starten / MobiFlight-WASM laden.",
                    "warn",
                )
        self.status_changed.emit(status)
        self.rows_changed.emit()

    def is_msfs_connected(self) -> bool:
        # 1) Push-Flag (eigener Bridge-Host oder WasmInterfaceService)
        try:
            from app.services.sim_backend.wasm_push import wasm_live

            if wasm_live():
                return True
        except Exception:
            pass
        # 2) MobiFlight-Fallback (wasm_interface.py)
        try:
            from app.services.wasm_interface_service import WasmInterfaceService

            if WasmInterfaceService.instance().is_connected:
                return True
        except Exception:
            pass
        # 3) Shared backend (Bridge hat schon verbunden)
        for backend in (self._own_wasm_backend,):
            if backend is not None and (
                bool(getattr(backend, "wasm_lvars_ready", False))
                or bool(getattr(backend, "ping", lambda: False)())
            ):
                return True
        try:
            from app.services.sim_backend.shared import peek_shared_sim_backend

            shared = peek_shared_sim_backend()
            if shared is None:
                return False
            self._own_wasm_backend = shared
            if bool(getattr(shared, "wasm_lvars_ready", False)):
                return True
            ping = getattr(shared, "ping", None)
            if callable(ping) and ping():
                return True
        except Exception:
            pass
        return False

    def is_bridge_running(self) -> bool:
        return bool(getattr(self._bridge, "is_running", False))

    def is_mcdu_active(self) -> bool:
        return bool(
            self._mcdu_device.is_connected
            and getattr(self._mcdu_bridge, "is_running", False)
        )

    def hub_status(self) -> HubStatus:
        rows = self.panel_rows()
        msfs = self.is_msfs_connected()
        bridge = self.is_bridge_running()
        mcdu = self.is_mcdu_active()
        mcdu_hw = bool(self._mcdu_device.is_connected)
        active = sum(1 for r in rows if r.active)
        if mcdu:
            mcdu_label = "MCDU: AKTIV"
        elif mcdu_hw:
            mcdu_label = "MCDU: HID ok, Bridge startet"
        else:
            mcdu_label = "MCDU: OFFLINE"
        return HubStatus(
            msfs=msfs,
            bridge=bridge,
            mcdu=mcdu,
            port_count=sum(
                1
                for r in rows
                if r.port.startswith("COM") and (r.active or r.status in ("AKTIV", "Erkannt"))
            ),
            active_count=active,
            msfs_label="MSFS: VERBUNDEN" if msfs else "MSFS: OFFLINE",
            bridge_label="Bridge: LÄUFT" if bridge else "Bridge: WARTE",
            mcdu_label=mcdu_label,
        )

    def active_board_ids(self) -> frozenset[str]:
        ids: set[str] = set(self._pcb.bridge_active_board_ids)
        worker = getattr(self._bridge, "_worker", None)
        if worker is not None and worker.isRunning():
            ports = getattr(worker, "_serial_ports", None)
            if isinstance(ports, dict):
                ids.update(str(bid) for bid in ports.keys())
        for board in self._pcb.boards:
            module = str(getattr(board, "module_name", "") or "").strip()
            if module not in {"ACP", "ACP-FO"}:
                continue
            sidecar = self._acp_sidecar._sidecars.get(module)
            if sidecar is None:
                continue
            port = str(getattr(sidecar, "_port_name", "") or "").strip()
            thread = getattr(sidecar, "_thread", None)
            alive = thread is not None and thread.is_alive()
            if getattr(sidecar, "is_active", False) or (alive and port):
                ids.add(board.id)
        cpt_ids = {
            b.id for b in self._pcb.boards if b.module_name == "CPT-DOOR"
        }
        flood_ids = {
            b.id for b in self._pcb.boards if b.module_name == "FLOOD-LT"
        }
        if cpt_ids & ids and flood_ids:
            ids.update(flood_ids)
        return frozenset(ids)

    def _worker_port_by_board(self) -> dict[str, str]:
        worker = getattr(self._bridge, "_worker", None)
        if worker is None or not worker.isRunning():
            return {}
        ports = getattr(worker, "_serial_ports", None)
        if not isinstance(ports, dict):
            return {}
        out: dict[str, str] = {}
        for board_id, handle in ports.items():
            try:
                name = str(getattr(handle, "port", "") or "").strip().upper()
            except Exception:
                name = ""
            if name:
                out[str(board_id)] = name
        return out

    def panel_rows(self) -> list[PanelRow]:
        from app.services.serial_devices import (
            live_port_identities_snapshot,
            live_port_modules_snapshot,
            list_serial_ports,
        )
        from panel_hub.panel_catalog import (
            SKIP_BOARD_MODULES,
            SYNTHETIC_PANELS,
            display_name,
            sort_key,
            zone_for_module,
        )

        active_ids = self.active_board_ids()
        worker_ports = self._worker_port_by_board()
        live_modules = live_port_modules_snapshot()
        live_idents = live_port_identities_snapshot()
        boards = list(self._pcb.boards)

        by_port: dict[str, object] = {}
        for board in boards:
            for candidate in (
                worker_ports.get(board.id, ""),
                board.serial_port or "",
                board.last_serial_port or "",
            ):
                port = candidate.strip().upper()
                if port and port not in by_port:
                    by_port[port] = board

        rows: list[PanelRow] = []
        seen_ports: set[str] = set()

        # MCDU (HID, kein COM)
        mcdu_active = self.is_mcdu_active()
        mcdu_hw = bool(self._mcdu_device.is_connected)
        mcdu_label = str(getattr(self._mcdu_device, "_label", "") or "").strip() or "WinWing"
        if mcdu_hw or mcdu_active:
            rows.append(
                PanelRow(
                    port="USB-HID",
                    panel=display_name("MCDU"),
                    hardware_sn=mcdu_label,
                    active=mcdu_active,
                    status="AKTIV" if mcdu_active else "HID erkannt",
                    board_name="WinWing MCDU",
                    controller="winwing",
                    usb_serial="",
                    module_name="MCDU",
                    zone=zone_for_module("MCDU"),
                )
            )
        else:
            rows.append(
                PanelRow(
                    port="USB-HID",
                    panel=display_name("MCDU"),
                    hardware_sn="—",
                    active=False,
                    status="Offline",
                    board_name="WinWing MCDU",
                    controller="winwing",
                    usb_serial="",
                    module_name="MCDU",
                    zone=zone_for_module("MCDU"),
                )
            )

        try:
            devices = list(list_serial_ports())
        except Exception as exc:
            _log.warning("list_serial_ports fehlgeschlagen: %s", exc)
            devices = []

        device_ports = {d.port.upper() for d in devices if d.port}

        def _ui_port(module: str, port: str, *, usb_live: bool, active: bool) -> str:
            p = (port or "").strip().upper()
            if not p:
                return "—"
            if not usb_live and not active:
                return "—"
            return p

        def _append_row(
            *,
            module: str,
            port: str,
            hardware_sn: str,
            active: bool,
            status: str,
            board_name: str,
            controller: str,
            usb_serial: str,
            usb_live: bool,
        ) -> None:
            mod = (module or "").strip()
            zone = zone_for_module(mod)
            rows.append(
                PanelRow(
                    port=_ui_port(mod, port, usb_live=usb_live, active=active),
                    panel=display_name(mod, mod),
                    hardware_sn=hardware_sn,
                    active=active,
                    status=status,
                    board_name=board_name,
                    controller=controller,
                    usb_serial=usb_serial,
                    module_name=mod,
                    zone=zone,
                )
            )

        for device in devices:
            port = (device.port or "").strip().upper()
            if not port:
                continue
            seen_ports.add(port)
            board = by_port.get(port)
            live_panel = (live_modules.get(port) or "").strip()
            live_sn = ""
            ident = live_idents.get(port)
            if ident is not None:
                live_panel = live_panel or (ident.panel or "").strip()
                live_sn = (ident.hardware_sn or "").strip()

            if board is not None:
                module = (board.module_name or live_panel or board.name or "—").strip()
                if module in SKIP_BOARD_MODULES:
                    continue
                sn = (
                    live_sn
                    or (board.module_serial or "").strip()
                    or (board.usb_serial or "").strip()
                    or (device.usb_serial or "").strip()
                )
                is_active = board.id in active_ids or port in live_modules
                usb_live = bool(board.usb_connected) or port in device_ports
                if is_active:
                    status = "AKTIV"
                elif usb_live:
                    status = "Erkannt"
                else:
                    status = "Offline"
                _append_row(
                    module=module,
                    port=port,
                    hardware_sn=sn,
                    active=is_active,
                    status=status,
                    board_name=board.name or module,
                    controller=(board.controller or device.controller or "").strip(),
                    usb_serial=(board.usb_serial or device.usb_serial or "").strip(),
                    usb_live=usb_live,
                )
            elif live_panel:
                is_active = port in live_modules
                _append_row(
                    module=live_panel,
                    port=port,
                    hardware_sn=live_sn or (device.usb_serial or "").strip(),
                    active=is_active,
                    status="AKTIV" if is_active else "Erkannt",
                    board_name="",
                    controller=(device.controller or "").strip() or "usb",
                    usb_serial=(device.usb_serial or "").strip(),
                    usb_live=True,
                )

        for board in boards:
            module = (board.module_name or board.name or "—").strip()
            if module in SKIP_BOARD_MODULES:
                continue
            open_port = worker_ports.get(board.id, "").strip().upper()
            port = open_port or (board.serial_port or board.last_serial_port or "").strip().upper()
            if port and port in seen_ports:
                continue
            usb_live = bool(board.usb_connected) or (port in device_ports if port else False)
            # Offline: kein COM in der UI — nur wirklich angeschlossene Ports zeigen.
            if not usb_live and not open_port:
                if not (board.module_serial or "").strip():
                    continue
                port = ""
            if not port and not (board.module_serial or "").strip():
                continue
            is_active = board.id in active_ids or bool(open_port)
            if is_active:
                status = "AKTIV"
            elif port and usb_live:
                status = "Erkannt"
            elif port:
                status = "Gespeichert"
            else:
                status = "Offline"
            _append_row(
                module=module,
                port=port,
                hardware_sn=(board.module_serial or board.usb_serial or "").strip(),
                active=is_active,
                status=status,
                board_name=board.name or "",
                controller=board.controller or "",
                usb_serial=(board.usb_serial or "").strip(),
                usb_live=usb_live,
            )

        try:
            from panel_hub.acars_printer_status import get_acars_printer_status

            acars = get_acars_printer_status()
            rows.append(
                PanelRow(
                    port="Windows",
                    panel=display_name("ACARS-PRINTER"),
                    hardware_sn=acars.printer_name or "—",
                    active=acars.ready,
                    status=acars.status_label if acars.ready else acars.status_label,
                    board_name="ACARS Drucker",
                    controller="windows",
                    usb_serial="",
                    module_name="ACARS-PRINTER",
                    zone=zone_for_module("ACARS-PRINTER"),
                )
            )
        except Exception as exc:
            _log.debug("ACARS printer status: %s", exc)

        cpt_active = any(
            r.module_name == "CPT-DOOR" and r.active for r in rows
        )
        for synth in SYNTHETIC_PANELS:
            rows.append(
                PanelRow(
                    port="—",
                    panel=synth.panel,
                    hardware_sn=synth.note,
                    active=cpt_active,
                    status=synth.status if cpt_active else "Offline (CPT Door fehlt)",
                    board_name=synth.panel,
                    controller="",
                    usb_serial="",
                    module_name=synth.module_name,
                    zone=synth.zone,
                )
            )

        rows.sort(
            key=lambda r: (
                r.zone,
                sort_key(r.module_name, r.zone if r.zone in ("pedestal", "mip", "ohp") else "other"),
                0 if r.active else 1,
                r.port == "—",
                r.panel,
            )
        )
        return rows

    def panel_rows_for_zone(self, zone: str) -> list[PanelRow]:
        want = (zone or "").strip().lower()
        return [r for r in self.panel_rows() if r.zone == want]

    def _bridge_worker(self):
        if not self.is_bridge_running():
            return None
        worker = getattr(self._bridge, "_worker", None)
        if worker is None:
            return None
        return worker

    def speed_brake_connected(self) -> bool:
        worker = self._bridge_worker()
        if worker is None:
            return False
        runtimes = getattr(worker, "_runtimes", None)
        if not isinstance(runtimes, dict):
            return False
        for rt in runtimes.values():
            if getattr(rt, "module_name", "") != "SPEED-BRAKE":
                continue
            if getattr(rt, "hardware_ready", False) or getattr(
                rt, "feltypaede_status_seen", False
            ):
                return True
        return False

    def speed_brake_live_raw(self) -> int | None:
        worker = self._bridge_worker()
        if worker is None:
            return None
        runtimes = getattr(worker, "_runtimes", None)
        if not isinstance(runtimes, dict):
            return None
        live_map = getattr(worker, "_speedbrake_raw_live", None)
        for rt in runtimes.values():
            if getattr(rt, "module_name", "") != "SPEED-BRAKE":
                continue
            raw = int(getattr(rt, "speedbrake_pot_raw", -1))
            if raw >= 0:
                return raw
            instant = int(getattr(rt, "speedbrake_pot_raw_instant", -1))
            if instant >= 0:
                return instant
        if isinstance(live_map, dict) and live_map:
            return int(next(iter(live_map.values())))
        return None

    def speed_brake_live_mapped(self) -> tuple[float | None, str]:
        worker = self._bridge_worker()
        if worker is None:
            return None, ""
        raw = self.speed_brake_live_raw()
        if raw is None:
            return None, ""
        from app.services.speed_brake_cal import cal_is_valid, map_raw_to_sim

        cal = getattr(worker, "_speed_brake_cal_file", None)
        if cal_is_valid(cal):
            return map_raw_to_sim(int(raw), cal), "file"
        arm_key = None
        runtimes = getattr(worker, "_runtimes", None)
        if isinstance(runtimes, dict):
            for bid, rt in runtimes.items():
                if getattr(rt, "module_name", "") != "SPEED-BRAKE":
                    continue
                for mapping in getattr(rt, "input_index", {}).values():
                    if (mapping.device_type or "").lower() in {
                        "analoginput",
                        "analog input",
                    }:
                        arm_key = f"{bid}:{mapping.hardware_name or mapping.name}"
                        break
                if arm_key:
                    break
        if not arm_key:
            return None, ""
        stable, src, _, _ = worker._resolve_speedbrake_sim(int(raw), arm_key)
        return stable, src

    def reload_speed_brake_cal(self) -> None:
        worker = getattr(self._bridge, "_worker", None)
        if worker is not None and hasattr(worker, "reload_speed_brake_cal"):
            worker.reload_speed_brake_cal()
        else:
            from app.services.speed_brake_cal import cal_summary, load_cal

            self.log_line.emit(
                f"SPEED-BRAKE: Kalibrierung — {cal_summary(load_cal(self._base))}",
                "ok",
            )

    def flaps_live_raw(self) -> int | None:
        worker = self._bridge_worker()
        if worker is None:
            return None
        runtimes = getattr(worker, "_runtimes", None)
        if not isinstance(runtimes, dict):
            return None
        for rt in runtimes.values():
            if not str(getattr(rt, "module_name", "")).startswith("ACP"):
                continue
            raw = int(getattr(rt, "flaps_mux_raw", -1))
            if raw >= 0:
                return raw
        return None

    def flaps_live_mapped(self) -> tuple[float | None, str]:
        worker = self._bridge_worker()
        if worker is None:
            return None, ""
        raw = self.flaps_live_raw()
        if raw is None:
            return None, ""
        stable, src, _, _ = worker._resolve_flaps_sim(int(raw))
        return stable, src

    def reload_flaps_cal(self) -> None:
        worker = getattr(self._bridge, "_worker", None)
        if worker is not None and hasattr(worker, "reload_flaps_cal"):
            worker.reload_flaps_cal()
        else:
            from app.services.flaps_cal import cal_summary, load_cal

            self.log_line.emit(
                f"FLAPS: Kalibrierung — {cal_summary(load_cal(self._base))}",
                "ok",
            )
