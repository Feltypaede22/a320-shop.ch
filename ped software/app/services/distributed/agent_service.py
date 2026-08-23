"""Panel-Agent — Hardware-PC verbindet sich mit Sim-PC Master."""

from __future__ import annotations

import base64
import logging
import socket
import threading
import time
from typing import Callable

from app.models.pcb import PcbBoard
from app.services.distributed.protocol import AgentBoardInfo, DistributedMessage
from app.services.settings_manager import SettingsManager

_log = logging.getLogger(__name__)

try:
    import serial
except ImportError:
    serial = None


class PanelAgentService:
    def __init__(self, settings: SettingsManager | None = None) -> None:
        self._settings = settings or SettingsManager()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._sock: socket.socket | None = None
        self._serial_ports: dict[str, object] = {}
        self._board_by_id: dict[str, PcbBoard] = {}
        self._master_board_map: dict[str, str] = {}
        self._on_status: Callable[[str], None] | None = None

    def set_status_callback(self, callback: Callable[[str], None]) -> None:
        self._on_status = callback

    def _status(self, message: str) -> None:
        _log.info(message)
        if self._on_status:
            self._on_status(message)

    def start(self, boards: list[PcbBoard]) -> None:
        if self._thread and self._thread.is_alive():
            return
        modules = set(self._settings.distributed_agent_modules)
        self._board_by_id = {
            board.id: board
            for board in boards
            if board.module_name in modules and board.serial_port and board.usb_connected
        }
        if not self._board_by_id:
            self._status("Keine lokalen Panels für Agent-Module gefunden.")
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="PanelAgent")
        self._thread.start()

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def stop(self) -> None:
        self._stop.set()
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass
        for port in self._serial_ports.values():
            try:
                port.close()
            except Exception:
                pass
        self._serial_ports.clear()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3.0)
        self._thread = None

    def _run(self) -> None:
        host = self._settings.distributed_master_host
        port = self._settings.distributed_master_port
        agent_id = self._settings.distributed_agent_id or "panel-agent"
        agent_name = self._settings.distributed_agent_name or agent_id
        retry_delay = 5.0

        while not self._stop.is_set():
            try:
                self._connect_and_loop(host, port, agent_id, agent_name)
            except OSError as exc:
                self._status(f"Verbindung zum Sim-PC fehlgeschlagen: {exc}")
            self._close_serial()
            if self._stop.is_set():
                break
            self._status(f"Neuversuch in {int(retry_delay)} s…")
            self._stop.wait(retry_delay)

    def _connect_and_loop(
        self,
        host: str,
        port: int,
        agent_id: str,
        agent_name: str,
    ) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(10.0)
        self._status(f"Verbinde mit Sim-PC {host}:{port}…")
        sock.connect((host, port))
        sock.settimeout(0.5)
        self._sock = sock

        boards_payload = [
            AgentBoardInfo(
                board_id=board.id,
                module_name=board.module_name,
                serial_port=board.serial_port,
            ).to_dict()
            for board in self._board_by_id.values()
        ]
        hello = DistributedMessage(
            "hello",
            {
                "agent_id": agent_id,
                "agent_name": agent_name,
                "boards": boards_payload,
            },
        )
        sock.sendall(hello.encode())

        buffer = ""
        welcomed = False
        while not self._stop.is_set():
            try:
                chunk = sock.recv(4096)
            except socket.timeout:
                self._poll_serial_to_master(sock)
                continue
            if not chunk:
                raise OSError("Master hat Verbindung geschlossen")
            buffer += chunk.decode("utf-8", errors="replace")
            while "\n" in buffer:
                line, buffer = buffer.split("\n", 1)
                msg = DistributedMessage.decode_line(line)
                if msg is None:
                    continue
                if msg.type == "reject":
                    reason = str(msg.payload.get("reason", "unknown"))
                    modules = msg.payload.get("modules") or []
                    detail = f" ({', '.join(modules)})" if modules else ""
                    raise OSError(f"Master abgelehnt: {reason}{detail}")
                if msg.type == "welcome":
                    welcomed = True
                    self._master_board_map = {
                        str(k): str(v)
                        for k, v in (msg.payload.get("board_map") or {}).items()
                    }
                    modules = msg.payload.get("modules") or []
                    self._status(
                        f"Verbunden — Remote-Module: {', '.join(modules)}"
                    )
                    self._open_serial()
                elif msg.type == "serial_out":
                    self._handle_serial_out(msg.payload)
                elif msg.type == "ping":
                    sock.sendall(DistributedMessage("heartbeat", {}).encode())
            if welcomed:
                self._poll_serial_to_master(sock)

    def _open_agent_serial(self, port_name: str):
        if serial is None:
            raise OSError("pyserial fehlt")
        return serial.Serial(port_name, 115200, timeout=0)

    def _open_serial(self) -> None:
        if serial is None:
            raise OSError("pyserial fehlt")

        for board_id, board in self._board_by_id.items():
            if board_id in self._serial_ports:
                continue
            port = self._open_agent_serial(board.serial_port)
            port.reset_input_buffer()
            try:
                if board.module_name == "RMP":
                    port.write(b"REQ;\nSTATE:01;\n")
                    port.write(b'{"splash":0}\n')
                else:
                    port.write(b'{"probe":1}\n')
                port.flush()
            except Exception:
                pass
            self._serial_ports[board_id] = port
            self._status(f"{board.module_name} lokal geöffnet ({board.serial_port})")

    def _close_serial(self) -> None:
        for port in self._serial_ports.values():
            try:
                port.close()
            except Exception:
                pass
        self._serial_ports.clear()

    def _poll_serial_to_master(self, sock: socket.socket) -> None:
        for board_id, port in list(self._serial_ports.items()):
            board = self._board_by_id.get(board_id)
            if not board:
                continue
            try:
                waiting = port.in_waiting
            except Exception:
                continue
            if not waiting:
                continue
            try:
                chunk = port.read(waiting).decode("utf-8", errors="replace")
            except Exception:
                continue
            if not chunk:
                continue
            for line in chunk.splitlines():
                line = line.strip()
                if not line:
                    continue
                master_board_id = self._master_board_map.get(
                    board.module_name, board_id
                )
                msg = DistributedMessage(
                    "serial_in",
                    {
                        "module_name": board.module_name,
                        "board_id": master_board_id,
                        "line": line,
                    },
                )
                sock.sendall(msg.encode())

    def _handle_serial_out(self, payload: dict) -> None:
        board_id = str(payload.get("board_id", ""))
        data_b64 = str(payload.get("data", ""))
        if not data_b64:
            return
        try:
            data = base64.b64decode(data_b64)
        except Exception:
            return
        local_board_id = board_id
        for module, master_bid in self._master_board_map.items():
            if master_bid == board_id:
                for bid, board in self._board_by_id.items():
                    if board.module_name == module:
                        local_board_id = bid
                        break
                break
        port = self._serial_ports.get(local_board_id)
        if not port:
            return
        try:
            port.write(data)
            port.flush()
        except Exception as exc:
            _log.warning("Serial write failed: %s", exc)


def run_panel_agent(block: bool = True) -> int:
    from app.services.pcb_manager import PcbManager

    settings = SettingsManager()
    if settings.distributed_mode != "agent":
        _log.error("Einstellungen: Modus „Agent“ wählen oder panel_agent.py nutzen.")
        return 1

    manager = PcbManager()
    manager.request_refresh(auto_identify=False)
    time.sleep(1.5)
    manager.wait_until_idle(timeout=5.0)

    agent = PanelAgentService(settings)
    agent.set_status_callback(lambda msg: print(f"[Agent] {msg}", flush=True))
    agent.start(manager.boards)
    if not block:
        return 0
    try:
        while True:
            time.sleep(1.0)
    except KeyboardInterrupt:
        pass
    agent.stop()
    return 0
