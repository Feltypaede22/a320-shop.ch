"""TCP-Server auf dem Sim-PC — nimmt Panel-Agents an."""

from __future__ import annotations

import logging
import socket
import threading
from collections.abc import Callable
from typing import Any

from app.services.distributed.protocol import AgentBoardInfo, DistributedMessage
from app.services.distributed.remote_port import RemoteSerialPort

_log = logging.getLogger(__name__)


class _AgentConnection:
    def __init__(
        self,
        sock: socket.socket,
        address: tuple[str, int],
        agent_id: str,
        boards: list[AgentBoardInfo],
        send_lock: threading.Lock,
    ) -> None:
        self.sock = sock
        self.address = address
        self.agent_id = agent_id
        self.boards = boards
        self.send_lock = send_lock
        self.modules = {b.module_name for b in boards if b.module_name}
        self._buffer = ""

    def send_message(self, message: DistributedMessage) -> None:
        with self.send_lock:
            try:
                self.sock.sendall(message.encode())
            except OSError as exc:
                _log.warning("Agent %s send failed: %s", self.agent_id, exc)
                raise


class DistributedMasterHub:
    """Lauscht auf Panel-Agents. Nur aktiv wenn distributed_mode == master."""

    def __init__(
        self,
        port: int,
        *,
        on_agent_connected: Callable[[str, dict[str, str], list[str]], None] | None = None,
        on_agent_disconnected: Callable[[str, list[str]], None] | None = None,
        on_serial_line: Callable[[str, str, str], None] | None = None,
        on_log: Callable[[str, str], None] | None = None,
    ) -> None:
        self._port = port
        self._on_agent_connected = on_agent_connected
        self._on_agent_disconnected = on_agent_disconnected
        self._on_serial_line = on_serial_line
        self._on_log = on_log
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._agents: dict[str, _AgentConnection] = {}
        self._module_to_agent: dict[str, str] = {}
        self._module_to_master_board: dict[str, str] = {}
        self._remote_ports: dict[str, RemoteSerialPort] = {}
        self._send_lock = threading.Lock()

    @property
    def claimed_modules(self) -> frozenset[str]:
        with self._lock:
            return frozenset(self._module_to_agent.keys())

    def is_module_claimed(self, module_name: str) -> bool:
        with self._lock:
            return module_name in self._module_to_agent

    def remote_board_count(self) -> int:
        with self._lock:
            return len(self._remote_ports)

    def status_snapshot(self) -> dict[str, object]:
        with self._lock:
            agents = []
            for agent_id, conn in self._agents.items():
                agents.append(
                    {
                        "agent_id": agent_id,
                        "address": f"{conn.address[0]}:{conn.address[1]}",
                        "modules": sorted(conn.modules),
                    }
                )
            return {
                "running": self._thread is not None and self._thread.is_alive(),
                "port": self._port,
                "agent_count": len(self._agents),
                "claimed_modules": sorted(self._module_to_agent.keys()),
                "agents": agents,
            }

    def get_remote_port(self, board_id: str) -> RemoteSerialPort | None:
        with self._lock:
            return self._remote_ports.get(board_id)

    def set_master_board_map(self, module_to_board_id: dict[str, str]) -> None:
        with self._lock:
            self._module_to_master_board = dict(module_to_board_id)

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._serve,
            name="DistributedMasterHub",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            agents = list(self._agents.values())
            self._agents.clear()
            self._module_to_agent.clear()
            self._remote_ports.clear()
        for agent in agents:
            try:
                agent.sock.close()
            except OSError:
                pass
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._thread = None

    def _log(self, message: str, level: str = "info") -> None:
        if self._on_log:
            self._on_log(message, level)
        else:
            _log.log(logging.INFO if level == "info" else logging.WARNING, message)

    def _serve(self) -> None:
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            server.bind(("0.0.0.0", self._port))
            server.listen(4)
            server.settimeout(0.5)
            self._log(
                f"Multi-PC Master lauscht auf Port {self._port} "
                "(Panel-Agents können verbinden).",
                "ok",
            )
            while not self._stop.is_set():
                try:
                    client, address = server.accept()
                except socket.timeout:
                    continue
                except OSError:
                    break
                threading.Thread(
                    target=self._handle_client,
                    args=(client, address),
                    daemon=True,
                    name=f"Agent-{address[0]}",
                ).start()
        except OSError as exc:
            self._log(f"Multi-PC Master konnte nicht starten: {exc}", "error")
        finally:
            try:
                server.close()
            except OSError:
                pass

    def _handle_client(self, sock: socket.socket, address: tuple[str, int]) -> None:
        sock.settimeout(30.0)
        buffer = ""
        agent: _AgentConnection | None = None
        try:
            while not self._stop.is_set():
                try:
                    chunk = sock.recv(4096)
                except socket.timeout:
                    if agent:
                        try:
                            agent.send_message(DistributedMessage("ping", {}))
                        except OSError:
                            break
                    continue
                if not chunk:
                    break
                buffer += chunk.decode("utf-8", errors="replace")
                while "\n" in buffer:
                    line, buffer = buffer.split("\n", 1)
                    msg = DistributedMessage.decode_line(line)
                    if msg is None:
                        continue
                    if msg.type == "hello":
                        agent = self._accept_hello(sock, address, msg.payload)
                        if agent is None:
                            return
                    elif agent is not None:
                        self._dispatch(agent, msg)
        except OSError:
            pass
        finally:
            if agent is not None:
                self._drop_agent(agent)
            try:
                sock.close()
            except OSError:
                pass

    def _accept_hello(
        self,
        sock: socket.socket,
        address: tuple[str, int],
        payload: dict[str, Any],
    ) -> _AgentConnection | None:
        agent_id = str(payload.get("agent_id", "")).strip() or f"agent-{address[0]}"
        agent_name = str(payload.get("agent_name", agent_id)).strip()
        raw_boards = payload.get("boards") or []
        boards: list[AgentBoardInfo] = []
        if isinstance(raw_boards, list):
            for item in raw_boards:
                if isinstance(item, dict):
                    info = AgentBoardInfo.from_dict(item)
                    if info.module_name:
                        boards.append(info)
        modules = [b.module_name for b in boards]
        if not modules:
            self._send(sock, DistributedMessage("reject", {"reason": "no_modules"}))
            self._log(f"Agent {agent_id}: abgelehnt (keine Module).", "warn")
            return None

        conflicts: list[str] = []
        with self._lock:
            for module in modules:
                if module in self._module_to_agent:
                    conflicts.append(module)

        if conflicts:
            self._send(
                sock,
                DistributedMessage(
                    "reject",
                    {
                        "reason": "module_conflict",
                        "modules": conflicts,
                    },
                ),
            )
            self._log(
                f"Agent „{agent_name}“ abgelehnt — Module bereits belegt: "
                f"{', '.join(conflicts)}",
                "warn",
            )
            return None

        agent = _AgentConnection(sock, address, agent_id, boards, self._send_lock)
        accepted: list[str] = []
        board_map: dict[str, str] = {}
        remote_ports: dict[str, RemoteSerialPort] = {}

        with self._lock:
            self._agents[agent_id] = agent
            for info in boards:
                master_board_id = self._module_to_master_board.get(info.module_name, "")
                if not master_board_id:
                    continue
                self._module_to_agent[info.module_name] = agent_id
                accepted.append(info.module_name)
                board_map[info.module_name] = master_board_id

                def _send_fn(bid: str, data: bytes, aid=agent_id) -> None:
                    self._send_serial_out(aid, bid, data)

                port = RemoteSerialPort(master_board_id, _send_fn)
                self._remote_ports[master_board_id] = port
                remote_ports[master_board_id] = port

        if not accepted:
            self._send(sock, DistributedMessage("reject", {"reason": "no_master_boards"}))
            self._log(
                f"Agent „{agent_name}“: keine passenden Boards auf dem Sim-PC.",
                "warn",
            )
            return None

        self._send(
            sock,
            DistributedMessage(
                "welcome",
                {"agent_id": agent_id, "modules": accepted, "board_map": board_map},
            ),
        )
        self._log(
            f"Panel-Agent „{agent_name}“ verbunden ({address[0]}) — "
            f"Remote: {', '.join(accepted)}",
            "ok",
        )
        if self._on_agent_connected:
            self._on_agent_connected(agent_id, board_map, accepted)
        return agent

    def _dispatch(self, agent: _AgentConnection, msg: DistributedMessage) -> None:
        if msg.type == "serial_in":
            module_name = str(msg.payload.get("module_name", ""))
            board_id = str(msg.payload.get("board_id", ""))
            line = str(msg.payload.get("line", ""))
            with self._lock:
                master_board_id = self._module_to_master_board.get(module_name, board_id)
                port = self._remote_ports.get(master_board_id)
            if port and line:
                port.feed_text(line)
            if self._on_serial_line and line:
                self._on_serial_line(module_name, master_board_id, line)
        elif msg.type == "heartbeat":
            return

    def _send_serial_out(self, agent_id: str, board_id: str, data: bytes) -> None:
        with self._lock:
            agent = self._agents.get(agent_id)
        if not agent:
            return
        import base64

        try:
            agent.send_message(
                DistributedMessage(
                    "serial_out",
                    {"board_id": board_id, "data": base64.b64encode(data).decode("ascii")},
                )
            )
        except OSError:
            self._drop_agent(agent)

    def _send(self, sock: socket.socket, message: DistributedMessage) -> None:
        with self._send_lock:
            sock.sendall(message.encode())

    def _drop_agent(self, agent: _AgentConnection) -> None:
        modules: list[str] = []
        with self._lock:
            if agent.agent_id in self._agents:
                del self._agents[agent.agent_id]
            for module, aid in list(self._module_to_agent.items()):
                if aid == agent.agent_id:
                    del self._module_to_agent[module]
                    modules.append(module)
            for board_id, port in list(self._remote_ports.items()):
                module = next(
                    (m for m, bid in self._module_to_master_board.items() if bid == board_id),
                    "",
                )
                if module in modules:
                    port.close()
                    del self._remote_ports[board_id]
        if modules:
            self._log(
                f"Panel-Agent getrennt — frei: {', '.join(modules)}",
                "warn",
            )
            if self._on_agent_disconnected:
                self._on_agent_disconnected(agent.agent_id, modules)
