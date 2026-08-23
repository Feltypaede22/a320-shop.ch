"""LVAR Editor tab — lädt exakt die lokale Datei `lvar_editor (1).py`."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import queue
import threading
import time

import serial

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget


def _load_external_lvar_editor_class():
    root = Path(__file__).resolve().parents[3]
    source = root / "lvar_editor (1).py"
    if not source.exists():
        raise FileNotFoundError(f"Datei nicht gefunden: {source}")
    spec = importlib.util.spec_from_file_location("external_lvar_editor", str(source))
    if spec is None or spec.loader is None:
        raise ImportError(f"Import fehlgeschlagen: {source}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    klass = getattr(module, "LvarEditorDialog", None)
    if klass is None:
        raise AttributeError("LvarEditorDialog fehlt in lvar_editor (1).py")
    return klass


class _SerialReader(threading.Thread):
    def __init__(self, ser: serial.Serial, out_q: queue.Queue[str]) -> None:
        super().__init__(daemon=True)
        self._ser = ser
        self._q = out_q
        self._stop = threading.Event()

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:
        while not self._stop.is_set():
            try:
                raw = self._ser.readline()
            except Exception:
                break
            if not raw:
                continue
            try:
                line = raw.decode("utf-8", errors="ignore").strip()
            except Exception:
                line = str(raw).strip()
            if line:
                self._q.put(line)


class _SimpleSerialManager:
    """Minimaler MultiSerialManager-Adapter für die Originaldatei."""

    def __init__(self) -> None:
        self._ports: dict[str, serial.Serial] = {}
        self._queues: dict[str, queue.Queue[str]] = {}
        self._readers: dict[str, _SerialReader] = {}
        self._lock = threading.Lock()

    def connect(self, com: str) -> bool:
        port = str(com or "").strip().upper()
        if not port:
            return False
        with self._lock:
            if port in self._ports:
                return True
            try:
                ser = serial.Serial(port=port, baudrate=115200, timeout=0.08, write_timeout=0.2)
                q: queue.Queue[str] = queue.Queue()
                reader = _SerialReader(ser, q)
                reader.start()
                self._ports[port] = ser
                self._queues[port] = q
                self._readers[port] = reader
                return True
            except Exception:
                return False

    def disconnect(self, com: str) -> None:
        port = str(com or "").strip().upper()
        with self._lock:
            reader = self._readers.pop(port, None)
            ser = self._ports.pop(port, None)
            self._queues.pop(port, None)
        if reader is not None:
            try:
                reader.stop()
            except Exception:
                pass
        if ser is not None:
            try:
                ser.close()
            except Exception:
                pass

    def send(self, com: str, data: str) -> None:
        port = str(com or "").strip().upper()
        payload = str(data or "")
        with self._lock:
            ser = self._ports.get(port)
        if ser is None:
            return
        try:
            wire = payload if payload.endswith("\n") else payload + "\n"
            ser.write(wire.encode("utf-8", errors="ignore"))
        except Exception:
            pass

    def read_queue(self, com: str, timeout: float = 0.0):
        port = str(com or "").strip().upper()
        with self._lock:
            q = self._queues.get(port)
        if q is None:
            return None
        try:
            return q.get(timeout=max(0.0, float(timeout)))
        except queue.Empty:
            return None

    def get_connection_status(self, com: str) -> dict[str, object]:
        port = str(com or "").strip().upper()
        with self._lock:
            connected = port in self._ports
        return {"connected": connected, "port": port, "ts": time.time()}

    def disconnect_all(self) -> None:
        with self._lock:
            ports = list(self._ports.keys())
        for port in ports:
            self.disconnect(port)


class LvarEditorTab(QWidget):
    """Container-Tab für die originale LVAR-Editor-Datei aus dem Projektordner."""

    def __init__(
        self,
        pcb_manager,  # wird für Signatur-Kompatibilität behalten
        *,
        mappings=None,
        bridge_running_cb=None,
        bridge_stop_cb=None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._editor_widget = None
        self._placeholder = None
        self._serial_manager = _SimpleSerialManager()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        try:
            klass = _load_external_lvar_editor_class()
            editor = klass(
                parent=self,
                i18n=None,
                debug=None,
                panel_tab=None,
                serial_manager=self._serial_manager,
            )
            editor.setWindowFlags(editor.windowFlags() & ~Qt.WindowType.Window)
            editor.setModal(False)
            editor.setSizeGripEnabled(False)
            self._editor_widget = editor
            layout.addWidget(editor)
        except Exception as exc:
            self._placeholder = QLabel(f"LVAR-Editor konnte nicht geladen werden: {exc}", self)
            self._placeholder.setWordWrap(True)
            layout.addWidget(self._placeholder)

    def on_tab_shown(self) -> None:
        pass

    def on_tab_hidden(self) -> None:
        pass

    def retranslate_ui(self) -> None:
        pass

    def shutdown(self) -> None:
        try:
            self._serial_manager.disconnect_all()
        except Exception:
            pass

