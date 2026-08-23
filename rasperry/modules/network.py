"""Netzwerk-Hilfen: Ping, Local-IP, Wake-on-LAN."""

from __future__ import annotations

import logging
import platform
import socket
import subprocess
from typing import Optional

logger = logging.getLogger(__name__)

LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost"}


def is_localhost(ip: str) -> bool:
    return (ip or "").strip().lower() in LOCAL_HOSTS


def ping_host(ip: str, timeout_s: float = 1.0) -> bool:
    """
    Prüft, ob ein Host erreichbar ist.
    Localhost (127.0.0.1) gilt immer als online – ideal zum GUI-Test.
    """
    target = (ip or "").strip()
    if not target:
        return False

    if is_localhost(target):
        return True

    # 1) ICMP-Ping
    if _icmp_ping(target, timeout_s):
        return True

    # 2) Fallback: TCP-Connect auf gängige Ports (falls ICMP blockiert)
    return _tcp_probe(target, timeout_s=min(timeout_s, 0.8))


def _icmp_ping(ip: str, timeout_s: float) -> bool:
    system = platform.system().lower()
    if system == "windows":
        cmd = ["ping", "-n", "1", "-w", str(int(timeout_s * 1000)), ip]
    else:
        cmd = ["ping", "-c", "1", "-W", str(int(max(1, timeout_s))), ip]

    try:
        result = subprocess.run(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=timeout_s + 1.5,
        )
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.debug("ICMP-Ping fehlgeschlagen für %s: %s", ip, exc)
        return False


def _tcp_probe(ip: str, timeout_s: float = 0.8, ports: tuple[int, ...] = (80, 443, 22, 3389)) -> bool:
    for port in ports:
        try:
            with socket.create_connection((ip, port), timeout=timeout_s):
                return True
        except OSError:
            continue
    return False


def get_local_ipv4() -> str:
    """Ermittelt die LAN-IPv4 dieser Maschine (Pi / Dev-PC)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            return sock.getsockname()[0]
    except OSError:
        try:
            return socket.gethostbyname(socket.gethostname())
        except OSError:
            return "—"


def wake_on_lan(mac: str, ip: Optional[str] = None) -> bool:
    """Sendet ein Magic Packet an die angegebene MAC-Adresse."""
    try:
        from wakeonlan import send_magic_packet

        kwargs = {}
        if ip and not is_localhost(ip):
            kwargs["ip_address"] = ip
        send_magic_packet(mac, **kwargs)
        logger.info("Wake-on-LAN gesendet an %s", mac)
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("Wake-on-LAN fehlgeschlagen: %s", exc)
        return False
