"""Flight-Sim Erkennung (optional: Prozesse oder TCP-Ports)."""

from __future__ import annotations

import logging
import socket
from typing import Iterable, Optional

from modules.network import is_localhost

logger = logging.getLogger(__name__)


def check_sim_running(
    host: str,
    process_names: Iterable[str],
    tcp_ports: Iterable[int] = (),
    enabled: bool = True,
) -> tuple[bool, str, str]:
    """
    Returns (running, detail, kind)
    kind: on | off | standby | unknown
    """
    if not enabled:
        return False, "Scan deaktiviert", "standby"

    names = [n.lower() for n in process_names if n]

    if is_localhost(host):
        found = _find_local_process(names)
        if found:
            return True, found, "on"
        for port in tcp_ports:
            if _tcp_open("127.0.0.1", port):
                return True, f"TCP:{port}", "on"
        return False, "Sim nicht aktiv", "off"

    ports = list(tcp_ports)
    if not ports:
        return False, "Kein SIM_TCP_PORT (optional)", "standby"

    for port in ports:
        if _tcp_open(host, int(port)):
            return True, f"{host}:{port}", "on"
    return False, "Sim offline", "off"


def _find_local_process(names_lower: list[str]) -> Optional[str]:
    try:
        import psutil
    except ImportError:
        return None

    try:
        for proc in psutil.process_iter(["name"]):
            name = proc.info.get("name") or ""
            if name.lower() in names_lower:
                return name
    except Exception as exc:  # noqa: BLE001
        logger.debug("Prozess-Scan fehlgeschlagen: %s", exc)
    return None


def _tcp_open(host: str, port: int, timeout_s: float = 0.6) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout_s):
            return True
    except OSError:
        return False
