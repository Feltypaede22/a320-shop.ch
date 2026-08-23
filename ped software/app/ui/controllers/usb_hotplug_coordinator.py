"""USB-Hotplug-Polling — aus MainWindow ausgelagert.""" 

from __future__ import annotations 

import time 
from PySide6.QtCore import QObject, QTimer, QThread, Signal, Qt 

from app.services.pcb_manager import PcbManager 
from app.services.fenix_bridge import FenixBridge 
from app.utils.qthread_utils import safe_release_qthread

class _UsbScanWorker(QThread): 
    result = Signal(object) 

    def __init__(self, known_serials, extra_ports, needs_wide, parent=None): 
        super().__init__(parent) 
        self.known_serials = known_serials 
        self.extra_ports = extra_ports 
        self.needs_wide = needs_wide 

    def run(self): 
        try: 
            from app.services.serial_devices import list_serial_ports 
            ports = list_serial_ports( 
                known_usb_serials=self.known_serials, 
                extra_ports=self.extra_ports, 
                wide_fallback=self.needs_wide, 
            ) 
            snapshot = tuple( 
                sorted( 
                    ( 
                        p.port, 
                        p.usb_serial or "", 
                        p.description or "", 
                        f"{p.vid or 0:04X}:{p.pid or 0:04X}", 
                        p.controller or "generic" 
                    ) 
                    for p in ports 
                ) 
            ) 
            self.result.emit(snapshot) 
        except Exception: 
            self.result.emit(None) 

class UsbHotplugCoordinator(QObject): 
    topology_changed = Signal() 
    _ports_fetched = Signal(object)

    def __init__( 
        self, 
        pcb_manager: PcbManager, 
        fenix_bridge: FenixBridge, 
        *, 
        parent: QObject | None = None, 
    ) -> None: 
        super().__init__(parent) 
        self._pcb_manager = pcb_manager 
        self._fenix_bridge = fenix_bridge 
        self._last_usb_ports_snapshot: tuple[tuple[str, str, str, str], ...] = () 
        self._last_pcb_snapshot: tuple[tuple[str, str, str], ...] = () 
        self._retry_count = 0
        self._max_retries = 3
        
        self._timer = QTimer(self)
        self._interval_ms = 5000
        self._timer.setInterval(self._interval_ms) 
        self._timer.timeout.connect(self._poll) 
        
        self._poll_running = False 
        self._worker_is_active = False
        self._worker: _UsbScanWorker | None = None 

        self._ports_fetched.connect(self._on_ports_fetched, Qt.ConnectionType.QueuedConnection)
 
    def set_interval_ms(self, interval_ms: int) -> None: 
        self._interval_ms = max(50, int(interval_ms)) 
        self._timer.setInterval(self._interval_ms) 
 
    def start(self) -> None: 
        self._timer.start() 
        QTimer.singleShot(0, self._poll) 
 
    def stop(self) -> None:
        self._timer.stop()
        worker = self._worker
        self._worker = None
        if worker is not None:
            if worker.isRunning():
                try:
                    worker.requestInterruption()
                except Exception:
                    pass
                if not worker.wait(5000):
                    try:
                        worker.terminate()
                        worker.wait(1500)
                    except Exception:
                        pass
            safe_release_qthread(worker)
        self._poll_running = False
        self._worker_is_active = False
 
    def _poll(self) -> None: 
        if self._poll_running or self._worker_is_active: 
            self._retry_count += 1
            if self._retry_count > self._max_retries:
                self._retry_count = 0
                self._poll_running = False
            return 
        self._retry_count = 0
            
        from app.services.serial_devices import is_flash_session_active 
        if is_flash_session_active(): 
            return 
            
        self._poll_running = True 
        self._worker_is_active = True
 
        known_serials = [] 
        extra_ports = [] 
        needs_wide = False 
        
        if self._pcb_manager is not None: 
            known_serials = [ 
                board.usb_serial for board in self._pcb_manager.boards if board.usb_serial 
            ] 
            extra_ports = [ 
                board.last_serial_port 
                for board in self._pcb_manager.boards 
                if board.last_serial_port 
            ] 
            # Wide-Scan nur wenn Bridge aus — sonst unnötige Enumerierung /
            # Folgeschäden die wie USB-Reconnect wirken.
            bridge_running = bool(
                self._fenix_bridge and getattr(self._fenix_bridge, "is_running", False)
            )
            needs_wide = (not bridge_running) and any(
                not board.usb_connected and board.controller == "pro_micro"
                for board in self._pcb_manager.boards
            )

        # Kein QObject-Parent: verhindert "QThread destroyed while running"
        # falls der Coordinator beim App-Exit vorzeitig zerlegt wird.
        self._worker = _UsbScanWorker(known_serials, extra_ports, needs_wide, None)
        self._worker.result.connect(self._ports_fetched.emit, Qt.ConnectionType.QueuedConnection)
        self._worker.start()
 
    def _on_ports_fetched(self, snapshot: tuple | None) -> None: 
        worker = self._worker
        self._worker = None
        safe_release_qthread(worker)
                
        self._poll_running = False 
        self._worker_is_active = False
        
        if snapshot is None: 
            return 
            
        from app.services.serial_devices import is_flash_session_active 
        bridge_running = self._fenix_bridge.is_running if self._fenix_bridge else False 
        
        try: 
            if is_flash_session_active() or self._pcb_manager is None: 
                return 
                
            pcb_snapshot = tuple( 
                sorted( 
                    ( 
                        b.id, 
                        b.serial_port or "", 
                        "1" if b.usb_connected else "0", 
                    ) 
                    for b in self._pcb_manager.boards 
                ) 
            ) 
            old_ports = {item[0] for item in self._last_usb_ports_snapshot} 
            new_ports = {item[0] for item in snapshot} 
            ports_changed = snapshot != self._last_usb_ports_snapshot 
            boards_changed = pcb_snapshot != self._last_pcb_snapshot 
            removed_ports = old_ports - new_ports 
 
            if ports_changed: 
                from app.services.serial_devices import SerialPortInfo 
                cached_ports = [] 
                for port, usb_serial, description, vid_pid, controller in snapshot: 
                    vid_pid_parts = vid_pid.split(':') 
                    vid = int(vid_pid_parts[0], 16) if len(vid_pid_parts[0]) > 0 else None 
                    pid = int(vid_pid_parts[1], 16) if len(vid_pid_parts) > 1 and len(vid_pid_parts[1]) > 0 else None 
                    cached_ports.append(SerialPortInfo( 
                        port=port, 
                        description=description, 
                        vid=vid, 
                        pid=pid, 
                        usb_serial=usb_serial, 
                        controller=controller 
                    )) 
                self._pcb_manager._ports_cache = (cached_ports, time.monotonic()) 
 
            if ports_changed and removed_ports: 
                self._pcb_manager.quick_sync_disconnects() 
 
            if not ports_changed and not boards_changed: 
                return 
 
            self._last_usb_ports_snapshot = snapshot 
            self._last_pcb_snapshot = pcb_snapshot 

            # Nur echte COM-Add/Remove → Topology-Signal (Hub macht dann Connect).
            # Reines boards_changed (Offline-Flags von TCAS/WXR/…) darf NICHT
            # alle Ports freigeben / AutoConnect neu feuern — das wirkte wie USB-Aussetzer.
            if not ports_changed:
                return

            self._pcb_manager.clear_ports_cache() 
            
            if not self._pcb_manager.is_scanning: 
                if bridge_running: 
                    self._pcb_manager.request_bridge_reconcile() 
                else: 
                    self._pcb_manager.request_refresh( 
                        auto_identify=True, 
                        bridge_running=False, 
                    ) 
            self.topology_changed.emit() 
        finally: 
            pass