from __future__ import annotations

from PySide6.QtCore import QThread, QTimer, Signal, Qt
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app.models.mapping import ProjectConfig
from app.services.fcu_autoconnect import FcuAutoConnect
from app.services.fcu_fenix_bridge import FcuBridgeState, FcuFenixBridge
from app.services.fenix_bridge import BridgeState, FenixBridge
from app.services.mcdu_autoconnect import McduAutoConnect
from app.services.mcdu_fenix_bridge import McduBridgeState, McduFenixBridge
from app.services.serial_devices import is_eeprom_hardware_serial
from app.services.panel_zone import (
    PED_TABLE_SKIP_MODULES,
    ped_connect_sort_key,
    resolve_board_zone,
)
from app.services.pcb_manager import PcbManager
from app.services.pilot_seat import format_pilot_seat_display, winwing_mode_seat_display
from app.services.settings_manager import SettingsManager
from app.services.winwing_fcu_device import WinwingFcuDevice
from app.services.winwing_hid_device import WinwingHidDevice
from app.i18n.translator import tr
from app.ui.widgets.fenix_connect_zone_panel import FenixConnectZonePanel
from app.ui.widgets.log_panel import LogPanel

# No-Op for old debug_event calls
def debug_event(*args, **kwargs):
    pass


class _AssignPortWorker(QThread):
    finished_assign = Signal(bool, str)

    def __init__(
        self,
        pcb_manager: PcbManager,
        board_id: str,
        port_name: str,
        usb_serial: str,
    ) -> None:
        super().__init__()
        self._pcb_manager = pcb_manager
        self._board_id = board_id
        self._port_name = port_name
        self._usb_serial = usb_serial

    def run(self) -> None:
        success, message = self._pcb_manager.assign_serial_port(
            self._board_id,
            self._port_name,
            self._usb_serial,
        )
        self.finished_assign.emit(success, message)


class PcbsTab(QWidget):
    def __init__(
        self,
        pcb_manager: PcbManager,
        bridge: FenixBridge,
        on_before_start=None,
        settings: SettingsManager | None = None,
        on_open_network=None,
        on_open_hw_diag=None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._pcb_manager = pcb_manager
        self._bridge = bridge
        self._settings = settings
        self._on_before_start = on_before_start
        self._on_open_network = on_open_network
        self._on_open_hw_diag = on_open_hw_diag
        self._bridge_autoconnect = None
        self._mappings: dict[str, ProjectConfig] = {}
        self._mcdu_device: WinwingHidDevice | None = None
        self._mcdu_bridge: McduFenixBridge | None = None
        self._mcdu_autoconnect: McduAutoConnect | None = None
        self._fcu_device: WinwingFcuDevice | None = None
        self._fcu_bridge: FcuFenixBridge | None = None
        self._fcu_autoconnect: FcuAutoConnect | None = None
        self._mcdu_state = McduBridgeState()
        self._fcu_state = FcuBridgeState()
        self._bridge_state = BridgeState()
        self._live_log_sink = None

        self._msfs_status = QLabel("WASM: Nicht verbunden")
        self._msfs_status.setObjectName("statusError")
        self._bridge_status = QLabel("Bridge: Gestoppt")
        self._bridge_status.setObjectName("statusWarn")

        self._zone_mip = FenixConnectZonePanel(
            "pcbs.hint.mip",
            show_name_column=False,
            show_hint=False,
        )
        self._zone_ohp = FenixConnectZonePanel(
            "pcbs.hint.ohp",
            show_name_column=False,
            show_hint=False,
        )
        self._zone_ped = FenixConnectZonePanel(
            "pcbs.hint.ped",
            show_name_column=False,
            show_hint=False,
        )
        self._zone_stack = QStackedWidget()
        self._zone_stack.addWidget(self._zone_mip)
        self._zone_stack.addWidget(self._zone_ohp)
        self._zone_stack.addWidget(self._zone_ped)

        self._zone_btn_mip = QPushButton("MIP")
        self._zone_btn_ohp = QPushButton("OHP")
        self._zone_btn_ped = QPushButton("PED")
        self._zone_buttons = (
            self._zone_btn_mip,
            self._zone_btn_ohp,
            self._zone_btn_ped,
        )
        self._zone_button_group = QButtonGroup(self)
        self._zone_button_group.setExclusive(True)
        zone_nav = QHBoxLayout()
        zone_nav.setSpacing(8)
        for index, button in enumerate(self._zone_buttons):
            button.setObjectName("zoneTabButton")
            button.setCheckable(True)
            button.setMinimumWidth(116)
            button.setMinimumHeight(36)
            self._zone_button_group.addButton(button, index)
            button.clicked.connect(lambda _checked, idx=index: self._switch_zone(idx))
            zone_nav.addWidget(button)
        zone_nav.addStretch()
        self._zone_btn_mip.setChecked(True)

        self._zone_nav_widget = QWidget()
        self._zone_nav_widget.setLayout(zone_nav)

        self._log = LogPanel()

        self._start_btn = QPushButton()
        self._start_btn.clicked.connect(self._start_bridge)

        self._stop_btn = QPushButton()
        self._stop_btn.setObjectName("dangerButton")
        self._stop_btn.clicked.connect(self._stop_bridge)
        self._stop_btn.setEnabled(False)

        self._refresh_btn = QPushButton()
        self._refresh_btn.setObjectName("secondaryButton")
        self._refresh_btn.clicked.connect(self._serial_scan)


        self._rename_btn = QPushButton()
        self._rename_btn.setObjectName("secondaryButton")
        self._rename_btn.clicked.connect(self._rename_selected_board)
        self._save_btn = QPushButton()
        self._save_btn.setObjectName("secondaryButton")
        self._save_btn.clicked.connect(self._save_pcb_changes)

        self._delete_btn = QPushButton()
        self._delete_btn.setObjectName("dangerButton")
        self._delete_btn.clicked.connect(self._delete_selected_board)

        card = QFrame()
        card.setObjectName("card")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(18, 18, 18, 18)

        self._title = QLabel()
        self._title.setObjectName("cardTitle")
        # Status steht jetzt zentral im Main-Header; lokale Doppelanzeige ausblenden.
        self._title.hide()
        self._msfs_status.hide()
        self._bridge_status.hide()

        button_row = QHBoxLayout()
        button_row.addWidget(self._start_btn)
        button_row.addWidget(self._stop_btn)
        button_row.addWidget(self._refresh_btn)
        button_row.addWidget(self._rename_btn)
        button_row.addWidget(self._save_btn)
        button_row.addWidget(self._delete_btn)
        button_row.addStretch()
        card_layout.addLayout(button_row)

        card_layout.addWidget(self._zone_nav_widget)
        card_layout.addWidget(self._zone_stack)

        self._hint = QLabel()
        self._hint.setWordWrap(True)
        self._hint.setStyleSheet("color: #8aa0b5;")
        self._hint.hide()

        layout = QVBoxLayout(self)
        layout.addWidget(card)

        self.retranslate_ui()
        from PySide6.QtCore import Qt
        self._pcb_manager.boards_changed.connect(self._on_boards_changed, Qt.ConnectionType.QueuedConnection)
        self._pcb_manager.scan_finished.connect(self._on_manager_scan_finished, Qt.ConnectionType.QueuedConnection)
        self._bridge.state_changed.connect(self._on_bridge_state, Qt.ConnectionType.QueuedConnection)
        self._bridge.pcb_active_changed.connect(self._on_pcb_active, Qt.ConnectionType.QueuedConnection)
        self._bridge.board_seat_changed.connect(self._on_board_seat_changed, Qt.ConnectionType.QueuedConnection)
        self._bridge.module_serial_changed.connect(self._on_module_serial_changed, Qt.ConnectionType.QueuedConnection)
        self._zone_mip.table.doubleClicked.connect(
            lambda index: self._on_zone_cell_activated(self._zone_mip, index)
        )
        self._zone_ohp.table.doubleClicked.connect(
            lambda index: self._on_zone_cell_activated(self._zone_ohp, index)
        )
        self._zone_ped.table.doubleClicked.connect(
            lambda index: self._on_zone_cell_activated(self._zone_ped, index)
        )

        self._assign_worker: _AssignPortWorker | None = None
        self._quiet_scan = True
        self._tab_active = False
        self._table_refresh_pending = False
        self._table_snapshots: dict[str, tuple] = {}
        self._table_refresh_timer = QTimer(self)
        self._table_refresh_timer.setSingleShot(True)
        self._table_refresh_timer.setInterval(300)
        self._table_refresh_timer.timeout.connect(self._refresh_table)

        self._pending_mark_online: set[str] = set()
        self._mark_online_timer = QTimer(self)
        self._mark_online_timer.setSingleShot(True)
        self._mark_online_timer.setInterval(120)
        self._mark_online_timer.timeout.connect(self._flush_pending_mark_online)
        self._winwing_timer = QTimer(self)
        self._winwing_timer.setInterval(15000)
        self._winwing_timer.timeout.connect(self._retry_winwing_connect)

        self._wasm_status_timer = QTimer(self)
        self._wasm_status_timer.setInterval(500)
        self._wasm_status_timer.timeout.connect(self._apply_msfs_status)
        self._wasm_status_timer.start()

    def pause_polling(self) -> None:
        self._winwing_timer.stop()

    def resume_polling(self) -> None:
        if not self._winwing_timer.isActive():
            self._winwing_timer.start()

    def shutdown(self) -> None:
        self.pause_polling()
        if self._assign_worker and self._assign_worker.isRunning():
            self._assign_worker.wait(5000)
        self._assign_worker = None
        self._pcb_manager.flush_pending_save()

    def set_bridge_autoconnect(self, autoconnect) -> None:
        self._bridge_autoconnect = autoconnect

    def set_winwing(
        self,
        mcdu_device: WinwingHidDevice,
        mcdu_bridge: McduFenixBridge,
        fcu_device: WinwingFcuDevice,
        fcu_bridge: FcuFenixBridge,
        *,
        mcdu_autoconnect: McduAutoConnect | None = None,
        fcu_autoconnect: FcuAutoConnect | None = None,
    ) -> None:
        self._mcdu_device = mcdu_device
        self._mcdu_bridge = mcdu_bridge
        self._fcu_device = fcu_device
        self._fcu_bridge = fcu_bridge
        self._mcdu_autoconnect = mcdu_autoconnect
        self._fcu_autoconnect = fcu_autoconnect
        mcdu_device.connected_changed.connect(self._on_mcdu_connected, Qt.ConnectionType.QueuedConnection)
        fcu_device.connected_changed.connect(self._on_fcu_connected, Qt.ConnectionType.QueuedConnection)
        mcdu_bridge.state_changed.connect(self.update_mcdu_state, Qt.ConnectionType.QueuedConnection)
        fcu_bridge.state_changed.connect(self.update_fcu_state, Qt.ConnectionType.QueuedConnection)

    def connect_fenix_winwing(self, *, verbose: bool = True) -> None:
        """HID verbinden + Fenix-Bridges starten — zentral über Fenix Connect."""
        self._connect_winwing_hid(verbose=verbose)
        self._start_winwing_bridges(verbose=verbose)

    def start_serial_bridge(self, *, verbose: bool = True) -> bool:
        """Serial-Panels (PED RMP/ACP/TCAS/WXR/ECAM) in Fenix Connect starten."""
        if not self._mappings:
            return False
        worker = getattr(self._bridge, "_worker", None)
        if (worker is not None and worker.isRunning()) or getattr(self._bridge, "is_busy", False):
            return True
        if self._on_before_start:
            self._on_before_start()
        if verbose:
            self._log.append(
                "Serial-Panels (PED ECAM/RMP/ACP/TCAS) — Fenix Connect startet…",
                "info",
            )
        self._bridge.start(self._pcb_manager.boards, self._mappings)
        return bool(self._bridge.is_running or getattr(self._bridge, "is_busy", False))

    def _connect_winwing_hid(self, *, verbose: bool) -> None:
        log = self._log.append if verbose else None
        if self._mcdu_autoconnect is not None:
            self._mcdu_autoconnect.try_connect_now(log=log)
        if self._fcu_autoconnect is not None:
            self._fcu_autoconnect.try_connect_now(log=log)

    def _start_winwing_bridges(self, *, verbose: bool = True) -> bool:
        started = False
        if (
            self._mcdu_device is not None
            and self._mcdu_device.is_connected
            and self._mcdu_bridge is not None
        ):
            was_running = self._mcdu_bridge.is_running
            self._mcdu_bridge.start()
            if verbose and not was_running:
                self._log.append(
                    "Fenix Connect MCDU aktiv (GraphQL Port 8083)",
                    "ok",
                )
            started = True
        if (
            self._fcu_device is not None
            and self._fcu_device.is_connected
            and self._fcu_bridge is not None
        ):
            was_running = self._fcu_bridge.is_running
            self._fcu_bridge.start()
            if verbose and not was_running:
                self._log.append(
                    "Fenix Connect FCU aktiv (GraphQL Port 8083)",
                    "ok",
                )
            started = True
        return started

    def _on_mcdu_connected(self, connected: bool, label: str) -> None:
        self._schedule_table_refresh()
        if connected:
            self._log.append(f"MCDU über Fenix Connect: {label}", "ok")

    def _on_fcu_connected(self, connected: bool, label: str) -> None:
        self._schedule_table_refresh()
        if connected:
            self._log.append(f"FCU über Fenix Connect: {label}", "ok")

    def _retry_winwing_connect(self) -> None:
        if self._bridge.is_running:
            return
        needs_mcdu = self._mcdu_device is not None and not self._mcdu_device.is_connected
        needs_fcu = self._fcu_device is not None and not self._fcu_device.is_connected
        if not needs_mcdu and not needs_fcu:
            return
        self.connect_fenix_winwing(verbose=False)

    def set_live_log_sink(self, sink) -> None:
        self._live_log_sink = sink

    def append_log(self, message: str, level: str) -> None:
        if self._live_log_sink is not None:
            self._live_log_sink(message, level)
        else:
            self._log.append(message, level)

    def update_mcdu_state(self, state: McduBridgeState) -> None:
        self._mcdu_state = state
        self._apply_msfs_status()
        self._apply_winwing_status()
        self._schedule_table_refresh()

    def update_fcu_state(self, state: FcuBridgeState) -> None:
        self._fcu_state = state
        self._apply_msfs_status()
        self._apply_winwing_status()
        self._schedule_table_refresh()

    def _on_boards_changed(self) -> None:
        self._schedule_table_refresh()

    def _schedule_table_refresh(self, force_immediate=False) -> None:
        if force_immediate:
            self._table_refresh_pending = False
            self._refresh_table()
            return
        if not self._tab_active:
            self._table_refresh_pending = True
        if not self._table_refresh_timer.isActive():
            self._table_refresh_timer.start()

    def _board_serial_label(self, board) -> str:
        serial = (board.module_serial or "").strip()
        if serial and is_eeprom_hardware_serial(serial):
            return f"✓ {serial}"
        usb = (board.usb_serial or "").strip()
        return usb or "—"

    def _usb_connection_label(self, board) -> str:
        remote_modules = (
            self._settings.distributed_remote_modules if self._settings else []
        )
        if board.module_name in remote_modules and not board.usb_connected:
            if board.msfs_active:
                return tr("pcbs.status.remote_active")
            return tr("pcbs.status.remote")

        port = (board.serial_port or "").strip()
        if board.usb_connected and port and board.controller == "pro_micro":
            from app.services.serial_devices import pro_micro_port_mode

            # NUR fast=True hier! Dieser Code laeuft im UI-Thread (ausgeloest von
            # _table_refresh_timer, alle 300ms). Der frueher hier vorhandene
            # fast=False-Fallback bei mode=="unknown" fuehrte einen BLOCKIERENDEN
            # echten Serial-Probe (open/write VER;/REQ;/probe/read, bis zu 1s+ pro
            # Board) DIREKT im UI-Thread aus -- bei einem haengenden/instabilen
            # Port (siehe crash_last.log: Timeout nach 30s exakt in dieser
            # Aufruf-Kette bis _do_close_serial) fror das die GESAMTE Anwendung
            # ein, nicht nur einen Hintergrund-Thread. Bei "unknown" wird der
            # Bootloader-Status hier bewusst NICHT weiter aufgeloest -- das
            # macht bereits der Bridge-Worker-Thread (fast=False) im
            # Hintergrund; die Tabelle zeigt dann beim naechsten Refresh den
            # aktuellen Stand.
            mode = pro_micro_port_mode(port, fast=True)
            if mode == "bootloader":
                return tr("pcbs.status.bootloader")
            
        # Für WASM-Panels (z.B. arduino_mega), die aktiv sind, "Online" anzeigen
        if board.controller != "pro_micro" and board.msfs_active:
            return tr("pcbs.status.online")
            
        return (
            tr("pcbs.status.online")
            if board.usb_connected and bool((board.serial_port or "").strip())
            else tr("pcbs.status.offline")
        )

    def _usb_connection_label_hid(self, connected: bool) -> str:
        return tr("pcbs.status.online") if connected else tr("pcbs.status.offline")

    def _mapping_display_label(self, board) -> str:
        from app.services.panels import panel_registry

        label = panel_registry().label_for(board.module_name)
        if label != board.module_name:
            return label
        if board.module_name == "CPT-DOOR":
            return "CPT-DOOR + FLOOD/INTEG"
        return board.module_name

    def _board_pilot_seat_code(self, board) -> str:
        mapping = self._mappings.get(board.module_name)
        return (
            (board.pilot_seat or "")
            or (mapping.pilot_seat if mapping else "")
            or ""
        ).strip().upper()

    def _board_seat_display(self, board) -> str:
        mapping = self._mappings.get(board.module_name)
        pilot = (
            (board.pilot_seat or "")
            or (mapping.pilot_seat if mapping else "")
            or ""
        ).strip()
        label = (
            (board.seat_label or "")
            or (mapping.seat_label if mapping else "")
            or ""
        ).strip()
        text = format_pilot_seat_display(pilot, label)
        return text or "—"

    def _on_board_seat_changed(
        self, board_id: str, pilot_seat: str, seat_label: str
    ) -> None:
        board = self._pcb_manager.get_board(board_id)
        if board is not None:
            mapping = self._mappings.get(board.module_name)
            if mapping is not None:
                if mapping.pilot_seat:
                    pilot_seat = mapping.pilot_seat.strip().upper()
                if mapping.seat_label:
                    seat_label = mapping.seat_label.strip()
        if self._pcb_manager.set_board_pilot_seat(board_id, pilot_seat, seat_label):
            self._schedule_table_refresh()

    def _on_module_serial_changed(self, board_id: str, hardware_sn: str) -> None:
        self._pcb_manager.persist_module_serial(board_id, hardware_sn)
        self._schedule_table_refresh()

    def _switch_zone(self, index: int) -> None:
        if index < 0 or index >= self._zone_stack.count():
            return
        self._zone_stack.setCurrentIndex(index)
        for idx, button in enumerate(self._zone_buttons):
            button.setChecked(idx == index)

    def on_tab_shown(self) -> None:
        """Wird aufgerufen wenn der Tab sichtbar wird - NIE blockieren."""
        self._tab_active = True
        self._schedule_table_refresh()
        if self._bridge and self._bridge.is_running:
            from PySide6.QtCore import QTimer

            QTimer.singleShot(50, self._update_bridge_status_async)
        if not self._winwing_timer.isActive():
            self._winwing_timer.start()

    def _update_bridge_status_async(self) -> None:
        """Bridge-Status im Hintergrund aktualisieren."""
        if self._bridge and self._bridge.is_running:
            state = self._bridge.state
            self._bridge_status.setText(f"Bridge: {state.message}")

    def on_tab_hidden(self) -> None:
        self._tab_active = False
        self._table_refresh_timer.stop()
        self._winwing_timer.stop()

    def _active_zone_panel(self) -> FenixConnectZonePanel:
        index = self._zone_stack.currentIndex()
        if index == 0:
            return self._zone_mip
        if index == 1:
            return self._zone_ohp
        return self._zone_ped

    def retranslate_ui(self) -> None:
        self._title.setText(tr("pcbs.title"))
        self._log.set_title(tr("pcbs.log"))
        self._start_btn.setText(tr("pcbs.start"))
        self._stop_btn.setText(tr("pcbs.stop"))
        self._refresh_btn.setText(tr("pcbs.serial_scan"))
        self._rename_btn.setText(tr("pcbs.rename"))
        self._save_btn.setText(tr("pcbs.save"))
        self._delete_btn.setText(tr("pcbs.delete"))
        self._zone_btn_mip.setText(tr("pcbs.tab.mip"))
        self._zone_btn_ohp.setText(tr("pcbs.tab.ohp"))
        self._zone_btn_ped.setText(tr("pcbs.tab.ped"))
        self._zone_mip.retranslate_ui()
        self._zone_ohp.retranslate_ui()
        self._zone_ped.retranslate_ui()

    def set_mappings(self, mappings: dict[str, ProjectConfig]) -> None:
        self._mappings = mappings
        if mappings:
            total = sum(len(m.inputs) + len(m.outputs) for m in mappings.values())
            names = ", ".join(sorted(mappings.keys()))
            self._log.append(f"Mappings geladen ({names}): {total} Einträge.", "info")
            dirty = False
            for board in self._pcb_manager.boards:
                mapping = mappings.get(board.module_name)
                if mapping is None:
                    continue
                if mapping.pilot_seat:
                    seat = mapping.pilot_seat.strip().upper()
                    if board.pilot_seat != seat:
                        board.pilot_seat = seat
                        dirty = True
                if mapping.seat_label:
                    label = mapping.seat_label.strip()
                    if board.seat_label != label:
                        board.seat_label = label
                        dirty = True
            if dirty:
                self._pcb_manager._schedule_save()
            self._schedule_table_refresh()

    def _needs_port_scan(self) -> bool:
        for board in self._pcb_manager.boards:
            if board.controller == "pro_micro" and not board.usb_connected:
                return True
        return self._pcb_manager.has_unidentified_ports()

    def _serial_scan(self) -> None:
        from app.ui.dialogs.serial_scan_dialog import SerialScanDialog

        dialog = SerialScanDialog(
            self._pcb_manager,
            mappings=self._mappings,
            bridge_running=self._bridge.is_running,
            parent=self,
        )
        if dialog.exec() != SerialScanDialog.DialogCode.Accepted:
            return
        for ok, message in dialog.results:
            self._log.append(message, "ok" if ok else "warn")
        self._schedule_table_refresh(force_immediate=True)

    def _open_hw_diag(self) -> None:
        if callable(self._on_open_hw_diag):
            self._on_open_hw_diag()

    def _refresh(self) -> None:
        if self._bridge.is_running:
            self._schedule_table_refresh()
            return
        self._log.append("Erkenne Panels…", "info")
        self._quiet_scan = False
        self._pcb_manager.request_refresh(
            auto_identify=True,
            bridge_running=self._bridge.is_running,
        )

    def _on_manager_scan_finished(self) -> None:
        quiet = self._quiet_scan
        self._schedule_table_refresh()
        if not quiet:
            connected = [
                f"{board.name} ({board.serial_port})"
                for board in self._pcb_manager.boards
                if board.usb_connected
            ]
            if connected:
                self._log.append("Erkannt: " + ", ".join(connected), "ok")
            elif self._needs_port_scan():
                from app.services.serial_devices import diagnose_com_ports

                _lines, summary = diagnose_com_ports()
                self._log.append(summary, "warn")
                self._log.append(
                    "Kein Panel am USB — einstecken, beliebiger COM-Port wird automatisch erkannt.",
                    "warn",
                )
            else:
                self._log.append("Kein RMP/ACP Panel erkannt.", "warn")

    def _apply_zone_rows(
        self,
        zone: FenixConnectZonePanel,
        key: str,
        rows: list[list[str]],
        board_ids: list[str],
    ) -> None:
        snapshot = tuple(tuple(row) for row in rows)
        if self._table_snapshots.get(key) == snapshot:
            return
        self._table_snapshots[key] = snapshot
        zone.set_rows(rows, board_ids)

    def _refresh_table(self) -> None:
        if not self._tab_active:
            self._table_refresh_pending = True
            return
        mip_rows: list[list[str]] = []
        ohp_rows: list[list[str]] = []
        ped_rows: list[list[str]] = []
        mip_ids: list[str] = []
        ohp_ids: list[str] = []
        ped_ids: list[str] = []

        if self._mcdu_device is not None:
            device = self._mcdu_device
            if device.is_connected:
                usb = self._usb_connection_label_hid(True)
                active = (
                    "Aktiv"
                    if self._mcdu_state.running
                    and (
                        self._mcdu_state.display_connected
                        or self._mcdu_state.graphql_connected
                    )
                    else "—"
                )
                port_label = device.device_mode or "CAPTAIN"
            else:
                usb = self._usb_connection_label_hid(False)
                active = "—"
                port_label = "—"
            mip_rows.append(
                [
                    "MCDU",
                    "MCDU",
                    winwing_mode_seat_display(device.device_mode or "CAPTAIN")
                    if device.is_connected
                    else "—",
                    port_label,
                    "—",
                    usb,
                    active,
                ]
            )
            mip_ids.append("")

        if self._fcu_device is not None:
            device = self._fcu_device
            if device.is_connected:
                usb = self._usb_connection_label_hid(True)
                active = (
                    "Aktiv"
                    if self._fcu_state.running
                    and (
                        self._fcu_state.display_connected
                        or self._fcu_state.graphql_connected
                    )
                    else "—"
                )
                port_label = device.device_mode or "CAPTAIN"
            else:
                usb = self._usb_connection_label_hid(False)
                active = "—"
                port_label = "—"
            mip_rows.append(
                [
                    "FCU",
                    "FCU",
                    winwing_mode_seat_display(device.device_mode or "CAPTAIN")
                    if device.is_connected
                    else "—",
                    port_label,
                    "—",
                    usb,
                    active,
                ]
            )
            mip_ids.append("")

        # Erwartete MIP-Module auch ohne angeschlossene Hardware anzeigen.
        # So ist z. B. ACCU_PRESS bereits unter MIP sichtbar, bevor ein COM-Port steckt.
        from app.services.panels import panel_registry

        mip_present: set[str] = set()
        for row in mip_rows:
            if len(row) > 1:
                mip_present.add((row[1] or "").strip())
        # Bereits konfigurierte MIP-Boards als vorhanden markieren,
        # damit unten keine Offline-Duplikate erzeugt werden.
        for board in self._pcb_manager.boards:
            zone = resolve_board_zone(board)
            if zone != "mip":
                continue
            label = panel_registry().label_for(
                board.module_name, fallback=board.module_name
            )
            mip_present.add((board.module_name or "").strip())
            mip_present.add((label or "").strip())
        for module in panel_registry().modules_in_zone("mip"):
            if module.module_name in {"MCDU", "FCU"}:
                continue
            label = panel_registry().label_for(module.module_name, fallback=module.module_name)
            if module.module_name in mip_present or label in mip_present:
                continue
            mip_rows.append(
                [
                    label,
                    label,
                    "—",
                    "—",
                    "—",
                    tr("pcbs.status.offline"),
                    "—",
                ]
            )
            mip_ids.append("")

        ped_boards = [
            board
            for board in self._pcb_manager.boards
            if board.module_name not in PED_TABLE_SKIP_MODULES
        ]
        ped_boards.sort(
            key=lambda b: ped_connect_sort_key(
                b.module_name,
                pilot_seat=self._board_pilot_seat_code(b),
            )
        )

        for board in ped_boards:
            port_display = board.serial_port if board.usb_connected else "—"
            bridge_running = bool(self._bridge is not None and self._bridge.is_running)
            is_active = (
                board.usb_connected
                and bool((board.serial_port or "").strip())
                and (
                    board.id in self._pcb_manager.bridge_active_board_ids
                    # Fallback: wenn Bridge bereits läuft und Board online ist,
                    # nicht fälschlich "—" anzeigen bei kurzen Active-Flag-Lücken.
                    or bridge_running
                )
            )
            row = [
                board.name,
                self._mapping_display_label(board),
                self._board_seat_display(board),
                port_display,
                self._board_serial_label(board),
                self._usb_connection_label(board),
                "Aktiv" if is_active else "—",
            ]
            zone = resolve_board_zone(board)
            if zone == "mip":
                mip_rows.append(row)
                mip_ids.append(board.id)
            elif zone == "ohp":
                ohp_rows.append(row)
                ohp_ids.append(board.id)
            else:
                ped_rows.append(row)
                ped_ids.append(board.id)

        # Erwartete PED-Module auch ohne angeschlossene Hardware anzeigen.
        ped_present: set[str] = set()
        for row in ped_rows:
            if len(row) > 1:
                ped_present.add((row[1] or "").strip())
        for board in self._pcb_manager.boards:
            zone = resolve_board_zone(board)
            if zone != "ped" or board.module_name in PED_TABLE_SKIP_MODULES:
                continue
            label = panel_registry().label_for(
                board.module_name, fallback=board.module_name
            )
            ped_present.add((board.module_name or "").strip())
            ped_present.add((label or "").strip())
        for module in panel_registry().modules_in_zone("ped"):
            if module.module_name in PED_TABLE_SKIP_MODULES:
                continue
            label = panel_registry().label_for(
                module.module_name, fallback=module.module_name
            )
            if module.module_name in ped_present or label in ped_present:
                continue
            ped_rows.append(
                [
                    label,
                    label,
                    "—",
                    "—",
                    "—",
                    tr("pcbs.status.offline"),
                    "—",
                ]
            )
            ped_ids.append("")

        self._apply_zone_rows(self._zone_mip, "mip", mip_rows, mip_ids)
        self._apply_zone_rows(self._zone_ohp, "ohp", ohp_rows, ohp_ids)
        self._apply_zone_rows(self._zone_ped, "ped", ped_rows, ped_ids)
        all_rows = [*mip_rows, *ohp_rows, *ped_rows]
        has_boards = bool(all_rows)
        self._rename_btn.setEnabled(has_boards)
        self._save_btn.setEnabled(has_boards)
        self._delete_btn.setEnabled(has_boards)

        if not all_rows:
            self._bridge_status.setText(
                "Panel: Kein Gerät — MIP / OHP / PED anschließen"
            )
            self._bridge_status.setObjectName("statusWarn")

        self._apply_winwing_status()
        self._apply_status_style(self._bridge_status)
        self._table_refresh_pending = False

    def _save_pcb_changes(self) -> None:
        self._pcb_manager.flush_pending_save()
        self._log.append("Änderungen gespeichert.", "ok")
        QMessageBox.information(
            self,
            tr("settings.title"),
            tr("pcbs.saved_ok"),
        )

    def _selected_board_id(self) -> str | None:
        return self._active_zone_panel().selected_board_id()

    def _zone_board_id_at_row(self, zone: FenixConnectZonePanel, row: int) -> str | None:
        if row < 0 or row >= len(zone.board_ids):
            return None
        board_id = zone.board_ids[row]
        return board_id or None

    def _on_zone_cell_activated(self, zone: FenixConnectZonePanel, index) -> None:
        board_id = self._zone_board_id_at_row(zone, index.row())
        if not board_id:
            return
        column = int(index.column())
        if column == 0:
            self._rename_board(board_id)
        elif column == 1:
            self._change_board_mapping(board_id)
        elif column == 2:
            self._change_board_seat(board_id)

    def _rename_board(self, board_id: str) -> None:
        board = self._pcb_manager.get_board(board_id)
        if board is None:
            return
        new_name, accepted = QInputDialog.getText(
            self,
            "PCB umbenennen",
            "Anzeigename:",
            text=board.name,
        )
        if not accepted:
            return
        if self._pcb_manager.rename_board(board_id, new_name):
            self._log.append(f"PCB umbenannt: {new_name}", "ok")
        else:
            self._log.append("Umbenennen fehlgeschlagen — Name darf nicht leer sein.", "warn")

    def _change_board_mapping(self, board_id: str) -> None:
        board = self._pcb_manager.get_board(board_id)
        if board is None:
            return
        options = sorted(self._mappings.keys())
        current = (board.module_name or "").strip()
        if current and current not in options:
            options.insert(0, current)
        if not options:
            self._log.append("Keine Mappings geladen.", "warn")
            return
        current_index = options.index(current) if current in options else 0
        chosen, accepted = QInputDialog.getItem(
            self,
            "Mapping ändern",
            f"Mapping für „{board.name}“:",
            options,
            current_index,
            False,
        )
        if not accepted:
            return
        new_module = (chosen or "").strip()
        if not new_module or new_module == board.module_name:
            return
        board.module_name = new_module
        self._pcb_manager._schedule_save(flush=True)
        self._pcb_manager.boards_changed.emit()
        self._log.append(f"Mapping geändert: {board.name} → {new_module}", "ok")

    def _change_board_seat(self, board_id: str) -> None:
        board = self._pcb_manager.get_board(board_id)
        if board is None:
            return
        seat_options = ["—", "CPT", "FO"]
        current = (board.pilot_seat or "").strip().upper()
        current_display = current if current in {"CPT", "FO"} else "—"
        current_index = seat_options.index(current_display)
        chosen, accepted = QInputDialog.getItem(
            self,
            "Seite ändern",
            f"Seite für „{board.name}“:",
            seat_options,
            current_index,
            False,
        )
        if not accepted:
            return
        seat_value = "" if chosen == "—" else chosen
        seat_label, label_ok = QInputDialog.getText(
            self,
            "Seiten-Label",
            "Optionales Label:",
            text=board.seat_label or "",
        )
        if not label_ok:
            return
        changed = self._pcb_manager.set_board_pilot_seat(
            board_id, seat_value, seat_label
        )
        if changed:
            display = seat_value or "—"
            self._log.append(f"Seite geändert: {board.name} → {display}", "ok")

    def _rename_selected_board(self) -> None:
        board_id = self._selected_board_id()
        if not board_id:
            self._log.append("Bitte zuerst ein PCB in der Tabelle auswählen.", "warn")
            return
        self._rename_board(board_id)

    def _assign_port_to_selected_board(self) -> None:
        board_id = self._selected_board_id()
        if not board_id:
            self._log.append("Bitte zuerst ein PCB in der Tabelle auswählen.", "warn")
            return

        board = self._pcb_manager.get_board(board_id)
        if board is None:
            return

        ports = self._pcb_manager.available_ports(board.controller)
        if not ports:
            from app.services.serial_devices import diagnose_com_ports

            _lines, summary = diagnose_com_ports()
            self._log.append(summary, "warn")
            self._log.append(
                "Kein passender COM-Port gefunden — USB-Hub mit Datenkabel, "
                "dann „Serial Scan“.",
                "warn",
            )
            return

        labels = []
        for port in ports:
            label = port.port
            if port.description:
                label += f" — {port.description}"
            if port.usb_serial:
                label += f" [{port.usb_serial}]"
            labels.append(label)

        current_index = 0
        if board.serial_port:
            for index, port in enumerate(ports):
                if port.port == board.serial_port:
                    current_index = index
                    break

        choice, accepted = QInputDialog.getItem(
            self,
            "COM-Port zuweisen",
            f"Port für „{board.name}“ ({board.module_name}):",
            labels,
            current_index,
            False,
        )
        if not accepted:
            return

        selected_index = labels.index(choice)
        device = ports[selected_index]
        if self._assign_worker and self._assign_worker.isRunning():
            self._log.append("Port-Zuweisung läuft bereits…", "warn")
            return
        worker = _AssignPortWorker(
            self._pcb_manager,
            board_id,
            device.port,
            device.usb_serial,
        )
        worker.finished_assign.connect(self._on_assign_finished)
        worker.finished.connect(worker.deleteLater)
        self._assign_worker = worker
        worker.start()

    def _on_assign_finished(self, success: bool, message: str) -> None:
        self._assign_worker = None
        self._log.append(message, "ok" if success else "error")
        self._schedule_table_refresh()

    def _delete_selected_board(self) -> None:
        board_id = self._selected_board_id()
        if not board_id:
            self._log.append("Bitte zuerst ein PCB in der Tabelle auswählen.", "warn")
            return

        board = self._pcb_manager.get_board(board_id)
        if board is None:
            return

        answer = QMessageBox.question(
            self,
            "PCB entfernen",
            f"„{board.name}“ ({board.module_name}) wirklich aus der Liste entfernen?\n\n"
            "Die Config-Dateien in config/ bleiben erhalten — nur der Eintrag in Fenix Connect wird gelöscht.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        if self._bridge.is_running:
            self._bridge.stop()

        if self._pcb_manager.remove_board(board_id):
            self._log.append(f"PCB entfernt: {board.name}", "ok")
        else:
            self._log.append("PCB konnte nicht entfernt werden.", "warn")

    def _start_bridge(self) -> None:
        if self._bridge_autoconnect is not None:
            self._bridge_autoconnect.mark_manual_start()
        worker = getattr(self._bridge, "_worker", None)
        if (worker is not None and worker.isRunning()) or getattr(self._bridge, "is_busy", False):
            self._log.append("Fenix Connect läuft bereits…", "warn")
            return
        if self._on_before_start:
            self._on_before_start()
        self._log.append("Fenix Connect startet…", "info")
        connected_boards = self._pcb_manager.connected_boards()

        if connected_boards and self._mappings:
            self.start_serial_bridge(verbose=True)

        self._connect_winwing_hid(verbose=True)
        winwing_started = self._start_winwing_bridges(verbose=True)

        has_mcdu = self._mcdu_device is not None and self._mcdu_device.is_connected
        has_fcu = self._fcu_device is not None and self._fcu_device.is_connected

        if connected_boards and self._mappings:
            return
        if winwing_started or has_mcdu or has_fcu:
            return

        if not connected_boards:
            self._log.append(
                "Kein Gerät verbunden — WinWing MCDU/FCU per USB anschließen "
                "(SimApp Pro schließen), dann erneut Start.",
                "warn",
            )
            return

        if connected_boards and not self._mappings:
            self._log.append(
                "Panel erkannt, aber kein Mapping in config/mappings/.",
                "warn",
            )

    def _stop_bridge(self) -> None:
        try:
            if self._bridge_autoconnect is not None:
                self._bridge_autoconnect.mark_manual_stop()
            connected = [
                board
                for board in self._pcb_manager.boards
                if board.usb_connected or board.serial_port or board.last_serial_port
            ]
            # Stabiler Stop (wie Main-Exit): kein direkter Serial-Hard-Shutdown
            # im UI-Click-Pfad, um Native-Races/AVs zu vermeiden.
            self._bridge.shutdown(
                connected,
                blocking=False,
                skip_serial_shutdown=True,
            )
            if self._mcdu_bridge:
                self._mcdu_bridge.stop()
            if self._fcu_bridge:
                self._fcu_bridge.stop()
        except Exception as exc:
            self._log.append(f"Stop-Fehler: {exc}", "error")

    def _apply_msfs_status(self) -> None:
        from app.services.wasm_interface_service import WasmInterfaceService

        svc = WasmInterfaceService.instance()
        if svc.is_connected:
            self._msfs_status.setText("WASM: Verbunden (MSFS)")
            self._msfs_status.setObjectName("statusOk")
        else:
            thread = getattr(svc, "_thread", None)
            if thread is not None and thread.is_alive():
                self._msfs_status.setText("WASM: Verbinde…")
                self._msfs_status.setObjectName("statusWarn")
            else:
                self._msfs_status.setText("WASM: Nicht verbunden")
                self._msfs_status.setObjectName("statusError")
        self._apply_status_style(self._msfs_status)

    def _apply_winwing_status(self) -> None:
        if self._bridge.is_running:
            return
        parts: list[str] = []
        if self._mcdu_state.running:
            parts.append(f"MCDU: {self._mcdu_state.message}")
        if self._fcu_state.running:
            parts.append(f"FCU: {self._fcu_state.message}")
        if not parts:
            return
        ok = (
            (self._mcdu_state.display_connected or self._mcdu_state.graphql_connected)
            or (self._fcu_state.display_connected or self._fcu_state.graphql_connected)
        )
        self._bridge_status.setText("Fenix Connect — " + " | ".join(parts))
        self._bridge_status.setObjectName("statusOk" if ok else "statusWarn")

    def _on_bridge_state(self, state: BridgeState) -> None:
        #region debug-point B:pcbs-bridge-state
        debug_event(
            "ui.pcbs.bridge_state.enter",
            running=bool(state.running),
            msfs_connected=bool(state.msfs_connected),
            message=str(state.message),
            tab_active=bool(self._tab_active),
            visible=bool(self.isVisible()),
        )
        try:
            self._bridge_state = state
            debug_event("ui.pcbs.bridge_state.step", stage="before_apply_msfs_status")
            self._apply_msfs_status()

            state = self._bridge_state
            bridge_text = state.message
            if state.running and bridge_text.startswith("Aktiv"):
                bridge_text = "Aktiv"
            self._bridge_status.setText(f"Bridge: {bridge_text}")
            if state.running:
                self._bridge_status.setObjectName("statusOk")
            elif "fehl" in state.message.lower() or "nicht" in state.message.lower():
                self._bridge_status.setObjectName("statusError")
            else:
                self._bridge_status.setObjectName("statusWarn")
            self._apply_status_style(self._bridge_status)

            self._start_btn.setEnabled(not state.running)
            self._stop_btn.setEnabled(state.running)
            debug_event("ui.pcbs.bridge_state.step", stage="before_set_msfs_active")
            
            from app.services.wasm_interface_service import WasmInterfaceService
            wasm_ok = WasmInterfaceService.instance().is_connected
            # Wenn WASM verbunden ist, auch ohne laufende Bridge msfs_active setzen
            self._pcb_manager.set_msfs_active(wasm_ok)
            
            debug_event("ui.pcbs.bridge_state.step", stage="after_set_msfs_active")
            if state.running and wasm_ok:
                debug_event("ui.pcbs.bridge_state.step", stage="before_sync_active_flags")
                if hasattr(self._bridge, "sync_pcb_active_flags"):
                    self._bridge.sync_pcb_active_flags()
                if hasattr(self._bridge, "resync_rmp_displays"):
                    self._bridge.resync_rmp_displays()
                debug_event("ui.pcbs.bridge_state.step", stage="after_sync_active_flags")
            debug_event("ui.pcbs.bridge_state.step", stage="before_schedule_refresh")
            self._schedule_table_refresh(force_immediate=True)
            debug_event("ui.pcbs.bridge_state.step", stage="after_schedule_refresh")
        finally:
            debug_event(
                "ui.pcbs.bridge_state.exit",
                running=bool(state.running),
                msfs_connected=bool(state.msfs_connected),
                tab_active=bool(self._tab_active),
                visible=bool(self.isVisible()),
            )
        #endregion

    def _flush_pending_mark_online(self) -> None:
        pending = list(self._pending_mark_online)
        self._pending_mark_online.clear()
        for board_id in pending:
            self._pcb_manager.mark_board_online_authoritative(board_id)

    def _on_pcb_active(self, board_id: str, active: bool) -> None:
        if board_id == "all_stopped":
            self._pcb_manager.set_msfs_active(False)
            self._pcb_manager.sync_disconnects(emit=False)
            self._pcb_manager.assign_missing_ports_from_last(emit=True)
        else:
            if active:
                self._pending_mark_online.add(board_id)
                if not self._mark_online_timer.isActive():
                    self._mark_online_timer.start()
            self._pcb_manager.set_board_bridge_active(board_id, active)

        self._schedule_table_refresh()

    def _apply_status_style(self, label: QLabel) -> None:
        label.style().unpolish(label)
        label.style().polish(label)
