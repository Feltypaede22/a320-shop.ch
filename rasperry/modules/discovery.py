"""
Auto-Discovery: Shelly (mDNS + HTTP /shelly) und Raspberry Pi (.local / Subnetz).
"""

from __future__ import annotations

import concurrent.futures
import ipaddress
import logging
import socket
from dataclasses import dataclass, field
from typing import Callable, Optional

import requests

logger = logging.getLogger(__name__)

# Häufige Raspberry-Pi MAC-OUI (für optionale Hinweise)
PI_MAC_PREFIXES = (
    "B8:27:EB",
    "DC:A6:32",
    "E4:5F:01",
    "28:CD:C1",
    "D8:3A:DD",
    "2C:CF:67",
)


@dataclass
class DiscoveredDevice:
    kind: str  # shelly | raspberry_pi
    ip: str
    name: str = ""
    online: bool = True
    detail: str = ""
    source: str = ""  # mdns | http | dns


@dataclass
class DiscoveryResult:
    shelly: list[DiscoveredDevice] = field(default_factory=list)
    raspberry: list[DiscoveredDevice] = field(default_factory=list)
    log: list[str] = field(default_factory=list)
    ok: bool = True

    @property
    def primary_shelly_ip(self) -> Optional[str]:
        return self.shelly[0].ip if self.shelly else None

    @property
    def primary_pi_ip(self) -> Optional[str]:
        return self.raspberry[0].ip if self.raspberry else None


ProgressCb = Optional[Callable[[str], None]]


def discover_network(
    subnet_hint: str = "",
    mdns_timeout_s: float = 3.0,
    http_workers: int = 32,
    http_scan: bool = True,
    progress: ProgressCb = None,
) -> DiscoveryResult:
    result = DiscoveryResult()

    def log(msg: str) -> None:
        result.log.append(msg)
        logger.info("Discovery: %s", msg)
        if progress:
            try:
                progress(msg)
            except Exception:  # noqa: BLE001
                pass

    # 1) mDNS / Zeroconf
    log("mDNS-Scan gestartet…")
    try:
        mdns_hits = _mdns_scan(timeout_s=mdns_timeout_s)
        for d in mdns_hits:
            _add_device(result, d)
            log(f"mDNS: {d.kind} {d.name} @ {d.ip}")
    except Exception as exc:  # noqa: BLE001
        log(f"mDNS übersprungen ({exc})")

    # 2) DNS Hostnamen
    for host, kind, label in (
        ("raspberrypi.local", "raspberry_pi", "raspberrypi.local"),
        ("shelly.local", "shelly", "shelly.local"),
    ):
        ip = _resolve_hostname(host)
        if ip:
            _add_device(
                result,
                DiscoveredDevice(kind=kind, ip=ip, name=label, source="dns", detail=host),
            )
            log(f"DNS: {label} -> {ip}")

    # 3) HTTP-Subnet-Scan (/shelly + Pi-Hinweise)
    if http_scan:
        cidr = subnet_hint or _guess_subnet_cidr()
        if cidr:
            log(f"HTTP-Scan {cidr}…")
            http_hits = _http_subnet_scan(
                cidr, workers=http_workers, progress=progress
            )
            for d in http_hits:
                _add_device(result, d)
                log(f"HTTP: {d.kind} {d.name} @ {d.ip} ({d.detail})")
        else:
            log("Kein Subnetz ermittelt – HTTP-Scan übersprungen")
    else:
        log("HTTP-Subnet-Scan deaktiviert")

    log(
        f"Fertig: {len(result.shelly)} Shelly, {len(result.raspberry)} Raspberry Pi"
    )
    return result


def _add_device(result: DiscoveryResult, device: DiscoveredDevice) -> None:
    bucket = result.shelly if device.kind == "shelly" else result.raspberry
    if any(d.ip == device.ip for d in bucket):
        return
    bucket.append(device)


def _resolve_hostname(host: str) -> Optional[str]:
    try:
        infos = socket.getaddrinfo(host, None, family=socket.AF_INET)
        if infos:
            return infos[0][4][0]
    except OSError:
        return None
    return None


def _guess_subnet_cidr() -> str:
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.connect(("8.8.8.8", 80))
        local_ip = sock.getsockname()[0]
        sock.close()
        if local_ip.startswith("127."):
            return ""
        net = ipaddress.ip_network(f"{local_ip}/24", strict=False)
        return str(net)
    except OSError:
        return ""


def _mdns_scan(timeout_s: float = 3.0) -> list[DiscoveredDevice]:
    try:
        from zeroconf import ServiceBrowser, ServiceListener, Zeroconf
    except ImportError as exc:
        raise RuntimeError("zeroconf nicht installiert") from exc

    found: list[DiscoveredDevice] = []

    class Listener(ServiceListener):
        def add_service(self, zc: Zeroconf, type_: str, name: str) -> None:
            info = zc.get_service_info(type_, name)
            if info is None:
                return
            addrs = info.parsed_addresses()
            if not addrs:
                return
            ip = addrs[0]
            lname = (name or "").lower()
            server = (info.server or "").lower()
            blob = f"{lname} {server}"
            if "shelly" in blob:
                found.append(
                    DiscoveredDevice(
                        kind="shelly",
                        ip=ip,
                        name=name.split(".")[0],
                        source="mdns",
                        detail=server or name,
                    )
                )
            elif "raspberry" in blob or "rpizero" in blob or "home-cockpit" in blob:
                found.append(
                    DiscoveredDevice(
                        kind="raspberry_pi",
                        ip=ip,
                        name=name.split(".")[0],
                        source="mdns",
                        detail=server or name,
                    )
                )

        def remove_service(self, zc: Zeroconf, type_: str, name: str) -> None:
            pass

        def update_service(self, zc: Zeroconf, type_: str, name: str) -> None:
            pass

    zc = Zeroconf()
    listener = Listener()
    browsers = []
    for stype in (
        "_http._tcp.local.",
        "_shelly._tcp.local.",
        "_ssh._tcp.local.",
    ):
        try:
            browsers.append(ServiceBrowser(zc, stype, listener))
        except Exception:  # noqa: BLE001
            pass
    try:
        import time

        time.sleep(max(1.0, timeout_s))
    finally:
        zc.close()
    return found


def _http_subnet_scan(
    cidr: str,
    workers: int = 32,
    progress: ProgressCb = None,
) -> list[DiscoveredDevice]:
    net = ipaddress.ip_network(cidr, strict=False)
    hosts = [str(h) for h in net.hosts()]
    # Eigenes Gateway / Broadcast meiden – hosts() tut das bereits
    hits: list[DiscoveredDevice] = []

    def probe(ip: str) -> Optional[DiscoveredDevice]:
        # Shelly
        shelly = _probe_shelly(ip)
        if shelly:
            return shelly
        # Raspberry Pi Heuristik: SSH offen + optional Hostname
        return _probe_pi(ip)

    done = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(probe, ip): ip for ip in hosts}
        for fut in concurrent.futures.as_completed(futures):
            done += 1
            if progress and done % 25 == 0:
                progress(f"HTTP-Scan {done}/{len(hosts)}…")
            try:
                device = fut.result()
            except Exception:  # noqa: BLE001
                continue
            if device is not None:
                hits.append(device)
    return hits


def _probe_shelly(ip: str, timeout: float = 0.45) -> Optional[DiscoveredDevice]:
    url = f"http://{ip}/shelly"
    try:
        resp = requests.get(url, timeout=timeout)
        if resp.status_code != 200:
            return None
        data = resp.json()
        if not isinstance(data, dict):
            return None
        # Gen1: type/mac | Gen2: id/model/app
        if not any(k in data for k in ("type", "mac", "id", "model", "app", "ver")):
            return None
        name = str(
            data.get("name")
            or data.get("id")
            or data.get("type")
            or data.get("model")
            or "Shelly"
        )
        return DiscoveredDevice(
            kind="shelly",
            ip=ip,
            name=name,
            source="http",
            detail=str(data.get("type") or data.get("model") or "shelly"),
        )
    except Exception:  # noqa: BLE001
        return None


def _probe_pi(ip: str, timeout: float = 0.35) -> Optional[DiscoveredDevice]:
    # Port 22 SSH
    if not _tcp_open(ip, 22, timeout=timeout):
        return None
    # Hostname versuchen
    host = ""
    try:
        host = socket.gethostbyaddr(ip)[0]
    except OSError:
        host = ""
    host_l = host.lower()
    looks_pi = any(
        x in host_l for x in ("raspberry", "rpi", "cockpit", "door")
    )
    # Ohne Hostname: nur melden wenn SSH + Port 80 (typisches Pi-Dashboard)
    if not looks_pi and not _tcp_open(ip, 80, timeout=timeout):
        return None
    if not looks_pi:
        # Viele Geräte haben SSH – ohne Hinweis nicht als Pi melden
        return None
    return DiscoveredDevice(
        kind="raspberry_pi",
        ip=ip,
        name=host or "raspberrypi",
        source="http",
        detail="ssh:22" + (" http:80" if _tcp_open(ip, 80, timeout=0.2) else ""),
    )


def _tcp_open(ip: str, port: int, timeout: float = 0.35) -> bool:
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except OSError:
        return False
