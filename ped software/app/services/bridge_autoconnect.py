"""Startet und hält die Fenix-Bridge automatisch verbunden."""

from __future__ import annotations

import logging
import time

from collections.abc import Callable

from PySide6.QtCore import QObject, QTimer

from app.models.mapping import ProjectConfig
from app.services.app_runtime import debug_event
from app.services.fenix_bridge import FenixBridge
from app.services.pcb_manager import PcbManager

_log = logging.getLogger(__name__)


class BridgeAutoConnect(QObject):
    def __init__(
        self,
        pcb_manager: PcbManager,
        bridge: FenixBridge,
        on_before_start=None,
        *,
        sim_connected: Callable[[], bool] | None = None,
        wait_for_sim: bool = True,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._pcb_manager = pcb_manager
        self._bridge = bridge
        self._on_before_start = on_before_start
        self._sim_connected = sim_connected
        self._wait_for_sim = wait_for_sim
        self._mappings: dict[str, ProjectConfig] = {}
        self._enabled = True
        self._retry_ms = 400
        self._last_reconcile_at = 0.0
        self._last_failed_start_at = 0.0
        self._last_no_board_log_at = 0.0
        self._last_attach_missing_at = 0.0
        self._attach_missing_min_interval = 1.0
        self._last_hard_rebind_at = 0.0
        self._hard_rebind_min_interval = 5.0
        self._user_stopped = False
        self._initial_scan_done = False

        self._pcb_manager.boards_changed.connect(self._on_boards_changed)
        self._last_connected_snapshot: tuple[tuple[str, str], ...] = ()
        self._last_connected_board_ids: frozenset[str] = frozenset()

        self._timer = QTimer(self)
        self._timer.setInterval(self._retry_ms)
        self._timer.timeout.connect(self._try_connect)

        self._attach_missing_timer = QTimer(self)
        self._attach_missing_timer.setSingleShot(True)
        self._attach_missing_timer.setInterval(50)
        self._attach_missing_timer.timeout.connect(self._attach_missing_boards)

        self._bridge.state_changed.connect(self._on_bridge_state)

    def mark_initial_scan_done(self) -> None:
        self._initial_scan_done = True

    def _worker_attached_board_ids(self) -> frozenset[str]:
        worker = getattr(self._bridge, "_worker", None)
        if worker is None or not worker.isRunning():
            return frozenset()
        ports = getattr(worker, "_serial_ports", None)
        if not isinstance(ports, dict):
            return frozenset()
        return frozenset(ports.keys())

    def _worker_pending_board_ids(self) -> frozenset[str]:
        pending = getattr(self._bridge, "pending_attach_board_ids", None)
        if callable(pending):
            return pending()
        worker = getattr(self._bridge, "_worker", None)
        if worker is None or not worker.isRunning():
            return frozenset()
        getter = getattr(worker, "pending_attach_board_ids", None)
        if callable(getter):
            return getter()
        return frozenset()

    def _skipped_module_names(self) -> frozenset[str]:
        skip = getattr(self._bridge, "_local_skip_modules", None)
        if not skip:
            return frozenset()
        return frozenset(str(m).strip() for m in skip if str(m).strip())

    def _board_skipped(self, board) -> bool:
        module = str(getattr(board, "module_name", "") or "").strip()
        return bool(module) and module in self._skipped_module_names()

    def _boards_missing_on_worker(
        self,
        connected: list | None = None,
    ) -> list:
        boards = connected if connected is not None else self._pcb_manager.connected_boards()
        attached = self._worker_attached_board_ids()
        pending = self._worker_pending_board_ids()
        return [
            board
            for board in boards
            if board.id not in attached
            and board.id not in pending
            and not self._board_skipped(board)
        ]

    def _fallback_boards_missing_on_worker(self) -> list:
        # Fallback fuer Faelle, in denen usb_connected kurzzeitig false bleibt,
        # der COM-Port aber bereits bekannt ist (z. B. nach Diag/App-Wechsel).
        attached = self._worker_attached_board_ids()
        pending = self._worker_pending_board_ids()
        candidates = [
            board
            for board in self._pcb_manager.boards
            if bool((board.serial_port or "").strip())
            and bool((board.module_name or "").strip())
            and board.id not in attached
            and board.id not in pending
            and not self._board_skipped(board)
        ]
        return candidates

    def _attach_missing_boards(self) -> None:
        if not self._enabled or self._user_stopped:
            return
        worker = getattr(self._bridge, "_worker", None)
        if worker is None or not worker.isRunning():
            return
        now = time.monotonic()
        elapsed = now - self._last_attach_missing_at
        if elapsed < self._attach_missing_min_interval:
            wait_ms = int((self._attach_missing_min_interval - elapsed) * 1000)
            self._attach_missing_timer.setInterval(max(50, wait_ms))
            self._attach_missing_timer.start()
            return
        self._last_attach_missing_at = now
        missing = self._boards_missing_on_worker()
        if not missing:
            missing = self._fallback_boards_missing_on_worker()
        if not missing:
            return
        boards_without_port = [
            board
            for board in self._pcb_manager.boards
            if board.usb_connected and not (board.serial_port or "").strip()
        ]
        if boards_without_port:
            self._pcb_manager.request_refresh(
                auto_identify=True,
                bridge_running=False,
            )
        _log.info(
            "[AutoConnect] hänge fehlende Panel(s) an: %s",
            [f"{b.name}@{b.serial_port}" for b in missing],
        )
        self._bridge.attach_boards(missing, self._mappings)
        if self._boards_missing_on_worker():
            self._attach_missing_timer.setInterval(200)
            self._attach_missing_timer.start()

    def _force_attach_known_ports(self) -> int:
        """Harter Fallback: bekannte last_serial_port ohne Probe wieder binden."""
        # Während die Bridge läuft: kein Hard-Rebind — der hat RMP/ACP alle 5s
        # neu gebunden und die Busy-/Quarantäne-Schleife am Leben gehalten.
        if self._bridge.is_running or getattr(self._bridge, "is_busy", False):
            return 0
        now = time.monotonic()
        if now - self._last_hard_rebind_at < self._hard_rebind_min_interval:
            return 0
        self._last_hard_rebind_at = now
        rebound = 0
        for board in self._pcb_manager.boards:
            port = (board.last_serial_port or board.serial_port or "").strip()
            if not port:
                continue
            if not (board.module_name or "").strip():
                continue
            if board.usb_connected and (board.serial_port or "").strip():
                continue
            ok, _msg = self._pcb_manager.try_bind_port(
                board.id,
                port,
                usb_serial=(board.usb_serial or ""),
            )
            if ok:
                rebound += 1
        if rebound:
            _log.info("[AutoConnect] Hard-Rebind: %d Panel(s) ueber last_serial_port gebunden.", rebound)
        return rebound

    def schedule_attach_missing(self, delay_ms: int = 50) -> None:
        if delay_ms <= 0:
            delay_ms = int(self._attach_missing_min_interval * 1000)
        self._attach_missing_timer.setInterval(delay_ms)
        self._attach_missing_timer.start()

    def force_reconnect(self) -> None:
        """Erzwingt kompletten Reconnect aller Panels."""
        if not self._enabled or self._user_stopped:
            return
        worker = getattr(self._bridge, "_worker", None)
        if worker is not None:
            serial_ports = getattr(worker, "_serial_ports", None)
            if isinstance(serial_ports, dict):
                for board_id in list(serial_ports.keys()):
                    try:
                        worker._disconnect_serial(board_id, "Force reconnect")
                    except Exception:
                        pass
        if self._bridge.is_running:
            self._bridge.stop()
        QTimer.singleShot(500, self._try_connect)

    def set_wait_for_sim(self, enabled: bool) -> None:
        self._wait_for_sim = bool(enabled)

    def set_mappings(self, mappings: dict[str, ProjectConfig]) -> None:
        self._mappings = mappings

    def start(self) -> None:
        if not self._enabled:
            return
        QTimer.singleShot(0, self._try_connect)
        self._timer.start()

    def stop(self) -> None:
        # Vollständig deaktivieren: kein Reconnect mehr durch wartende
        # QTimer-Callbacks oder den Bridge-Stop-Handler (App-Shutdown).
        self._enabled = False
        self._user_stopped = True
        self._timer.stop()
        self._attach_missing_timer.stop()

    def pause(self) -> None:
        self._enabled = False
        self._timer.stop()
        self._attach_missing_timer.stop()

    def resume(self) -> None:
        self._enabled = True
        self._user_stopped = False
        if not self._bridge.is_running:
            self._timer.start()
            QTimer.singleShot(0, self._try_connect)

    def mark_manual_stop(self) -> None:
        """Nutzer hat Stop gedrückt — nicht automatisch neu verbinden."""
        self._user_stopped = True
        self._timer.stop()
        self._attach_missing_timer.stop()

    def mark_manual_start(self) -> None:
        self._user_stopped = False

    def request_connect(self) -> None:
        if not self._enabled or self._user_stopped:
            return
        QTimer.singleShot(0, self._try_connect)

    def _on_boards_changed(self) -> None:
        if not self._enabled:
            return
        connected = self._pcb_manager.connected_boards()
        board_ids = frozenset(board.id for board in connected)
        if not connected:
            self._last_connected_board_ids = frozenset()
            self._last_connected_snapshot = ()
            return
        snapshot = tuple((board.id, board.serial_port) for board in connected)
        if (
            board_ids == self._last_connected_board_ids
            and snapshot == self._last_connected_snapshot
        ):
            return
        QTimer.singleShot(0, self._connect_or_restart)

    def _connect_or_restart(self) -> None:
        if not self._enabled or not self._pcb_manager.connected_boards():
            return
        if self._user_stopped:
            return
        connected = self._pcb_manager.connected_boards()
        board_ids = frozenset(board.id for board in connected)
        snapshot = tuple((board.id, board.serial_port) for board in connected)
        if self._bridge.is_running:
            worker = getattr(self._bridge, "_worker", None)
            if worker is not None and worker.isRunning():
                prev_ids = self._last_connected_board_ids
                prev_ports = dict(self._last_connected_snapshot)
                missing = self._boards_missing_on_worker(connected)
                if missing:
                    self._bridge.attach_boards(missing, self._mappings)
                for board in connected:
                    if board.id not in prev_ids:
                        continue
                    old_port = prev_ports.get(board.id)
                    if old_port and old_port != board.serial_port:
                        # #region debug-point E:acp-hotplug-port-change
                        if board.module_name in ("ACP", "ACP-FO", "RMP", "RMP-FO"):
                            debug_event(
                                "panel.hotplug.port_change",
                                board_id=str(board.id),
                                module=str(board.module_name),
                                old_port=str(old_port),
                                new_port=str(board.serial_port),
                                usb_connected=bool(board.usb_connected),
                            )
                        # #endregion
                        self._bridge.reconnect_board(board, self._mappings)
                self._last_connected_board_ids = board_ids
                self._last_connected_snapshot = snapshot
                return
        self._last_connected_board_ids = board_ids
        self._last_connected_snapshot = snapshot
        worker = getattr(self._bridge, "_worker", None)
        if self._bridge.is_running and worker is not None and worker.isRunning():
            self._bridge.stop()
            QTimer.singleShot(50, self._try_connect)
            return
        if self._bridge.is_running and (worker is None or not worker.isRunning()):
            self._bridge.stop()
        self._try_connect()

    def _on_bridge_state(self, state) -> None:
        if state.running:
            self._user_stopped = False
            self._timer.setInterval(self._retry_ms)
            # Nicht sofort: Worker claimt Start-Boards erst nach Runtime-Setup;
            # 50 ms erzeugte Doppel-Open auf demselben COM (OHP „kurz belegt“).
            self.schedule_attach_missing(3500)
            return
        if not self._enabled:
            return
        msg_lower = (getattr(state, "message", "") or "").lower()
        if "gestoppt" in msg_lower:
            if not self._user_stopped:
                self._timer.start()
                QTimer.singleShot(400, self._try_connect)
            return
        known_error = (
            "keine pcb" in msg_lower
            or "fehler" in msg_lower
            or "msfs nicht erreichbar" in msg_lower
            or "bootloader" in msg_lower
        )
        if known_error:
            self._last_failed_start_at = time.monotonic()
        if known_error:
            QTimer.singleShot(400, self._pcb_manager.sync_disconnects)
        if "bootloader" in msg_lower or "keine pcb" in msg_lower:
            # Use request_refresh() (background thread) instead of
            # reconcile_ports_now() which acquires _refresh_lock on the main
            # thread and deadlocks when a background scan already holds it.
            self._pcb_manager.request_refresh(auto_identify=True)
        if "bootloader" in msg_lower:
            self._timer.setInterval(60000)
        else:
            self._timer.setInterval(self._retry_ms)
        self._timer.start()

    def _try_connect(self) -> None:
        #region debug-point B:bridge-autoconnect-try-connect
        debug_event(
            "bridge.autoconnect.try_connect.enter",
            enabled=bool(self._enabled),
            user_stopped=bool(self._user_stopped),
            bridge_running=bool(self._bridge.is_running),
            bridge_busy=bool(getattr(self._bridge, "is_busy", False)),
            connected_boards=int(len(self._pcb_manager.connected_boards())),
        )
        try:
            if not self._enabled:
                debug_event("bridge.autoconnect.step", stage="disabled")
                _log.debug("[AutoConnect] _try_connect: PAUSED (enabled=False)")
                return
            if self._user_stopped:
                debug_event("bridge.autoconnect.step", stage="user_stopped")
                return
            if not self._initial_scan_done:
                # Kein harter Block: wenn Boards schon verbunden sind, sofort starten.
                # Sonst aktiven Refresh triggern, damit COM-Zuordnung schneller kommt.
                if not self._pcb_manager.connected_boards():
                    now = time.monotonic()
                    if now - self._last_reconcile_at >= 0.6:
                        self._last_reconcile_at = now
                        self._pcb_manager.request_refresh(
                            auto_identify=True,
                            bridge_running=False,
                        )
                    debug_event("bridge.autoconnect.step", stage="waiting_for_initial_scan")
                    return
            worker = getattr(self._bridge, "_worker", None)
            if worker is not None and worker.isRunning():
                # Bridge läuft (auch SIM-only): weiterhin regelmäßig USB/COM abgleichen,
                # damit bereits angesteckte Panels nachträglich erkannt/angebunden werden.
                now = time.monotonic()
                if now - self._last_reconcile_at >= 1.0:
                    self._last_reconcile_at = now
                    # bridge_running=True: kein invasives Open/Probe auf COM-Ports,
                    # die der Worker gerade verbindet (OHP „kurz belegt“).
                    self._pcb_manager.request_refresh(
                        auto_identify=True,
                        bridge_running=True,
                    )
                    if not self._pcb_manager.connected_boards():
                        rebound = self._force_attach_known_ports()
                        if rebound > 0:
                            self.schedule_attach_missing(3500)
                debug_event("bridge.autoconnect.step", stage="worker_running")
                return
            if self._bridge.is_running:
                debug_event("bridge.autoconnect.step", stage="stale_bridge_state")
                self._bridge.stop()
            if getattr(self._bridge, "is_busy", False):
                debug_event("bridge.autoconnect.step", stage="bridge_busy")
                return
            if time.monotonic() - self._last_failed_start_at < 1.0:
                debug_event("bridge.autoconnect.step", stage="recent_failure_backoff")
                return
            if time.monotonic() - self._last_failed_start_at < 30.0 and self._timer.interval() >= 60000:
                debug_event("bridge.autoconnect.step", stage="bootloader_backoff")
                return
            if self._wait_for_sim and self._sim_connected is not None and not self._sim_connected():
                debug_event("bridge.autoconnect.step", stage="waiting_for_sim")
                return

            boards_after = self._pcb_manager.connected_boards()
            debug_event("bridge.autoconnect.step", stage="after_connected_boards", connected_boards=int(len(boards_after)))
            self._pcb_manager.assign_missing_ports_from_last(emit=False)
            boards_after = self._pcb_manager.connected_boards()
            if not boards_after:
                rebound = self._force_attach_known_ports()
                if rebound > 0:
                    boards_after = self._pcb_manager.connected_boards()
                    debug_event(
                        "bridge.autoconnect.step",
                        stage="after_hard_rebind",
                        connected_boards=int(len(boards_after)),
                    )
            if not boards_after:
                now = time.monotonic()
                if now - self._last_reconcile_at >= 0.6:
                    self._last_reconcile_at = now
                    self._pcb_manager.request_refresh(
                        auto_identify=True,
                        bridge_running=False,
                    )
                if now - self._last_no_board_log_at >= 20.0:
                    self._last_no_board_log_at = now
                    from app.services.serial_devices import list_serial_ports

                    ports = list_serial_ports()
                    _log.debug(
                        "[AutoConnect] kein Board verbunden. COM-Ports sichtbar: %s",
                        [p.port for p in ports],
                    )
                    if ports:
                        names = ", ".join(p.port for p in ports)
                        hint = (
                            f"COM-Scan: {names} sichtbar — Zuordnung läuft "
                            f"(PCBs-Tab → Aktualisieren falls dauerhaft leer)."
                        )
                        level = "info"
                    else:
                        hint = (
                            "Kein USB-Panel — App bleibt nutzbar. "
                            "Hardware einstecken oder Fenix Connect manuell starten."
                        )
                        level = "warn"
                    if hasattr(self._bridge, "log_message"):
                        self._bridge.log_message.emit(hint, level)
                fallback_boards = [
                    board
                    for board in self._pcb_manager.boards
                    if bool((board.serial_port or "").strip())
                    and bool((board.module_name or "").strip())
                    and not self._board_skipped(board)
                ]
                if fallback_boards and not self._bridge.is_running:
                    if self._on_before_start:
                        self._on_before_start()
                    _log.info(
                        "[AutoConnect] connected_boards leer — starte mit COM-Fallback: %s",
                        [f"{b.name}@{b.serial_port}" for b in fallback_boards],
                    )
                    self._bridge.start(fallback_boards, self._mappings)
                    debug_event("bridge.autoconnect.step", stage="started_with_com_fallback")
                    return
                # Ohne Panels weiterhin Bridge/WASM online halten (SIM-Only-Modus).
                if not self._bridge.is_running:
                    if self._on_before_start:
                        self._on_before_start()
                    _log.info("[AutoConnect] starte Bridge im SIM-Only-Modus (keine USB-Boards).")
                    self._bridge.start([], self._mappings or {})
                debug_event("bridge.autoconnect.step", stage="no_boards_sim_only")
                return

            if not self._mappings:
                debug_event("bridge.autoconnect.step", stage="no_mappings")
                _log.warning("[AutoConnect] mappings fehlen — starte Bridge dennoch für Hardware-Reconnect.")

            if self._on_before_start:
                debug_event("bridge.autoconnect.step", stage="before_on_before_start")
                self._on_before_start()
                debug_event("bridge.autoconnect.step", stage="after_on_before_start")

            _log.info(
                "[AutoConnect] starte Bridge mit %d Board(s): %s",
                len(boards_after),
                [f"{b.name}@{b.serial_port}" for b in boards_after if not self._board_skipped(b)],
            )
            boards = [
                board
                for board in self._pcb_manager.boards
                if not self._board_skipped(board)
            ]
            self._last_connected_board_ids = frozenset(b.id for b in boards_after)
            self._last_connected_snapshot = tuple(
                (board.id, board.serial_port) for board in boards_after
            )

            debug_event("bridge.autoconnect.step", stage="before_bridge_start", boards=int(len(boards)))
            self._bridge.start(boards, self._mappings)
            debug_event("bridge.autoconnect.step", stage="after_bridge_start")
            if self._bridge.is_running:
                # Start-Pfad öffnet bereits — Attach-Missing erst nach Claim-Fenster.
                self.schedule_attach_missing(3500)
        finally:
            debug_event(
                "bridge.autoconnect.try_connect.exit",
                enabled=bool(self._enabled),
                user_stopped=bool(self._user_stopped),
                bridge_running=bool(self._bridge.is_running),
                bridge_busy=bool(getattr(self._bridge, "is_busy", False)),
            )
        #endregion
