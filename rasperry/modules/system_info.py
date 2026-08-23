"""CPU / RAM / Temperatur / Disk / WLAN für Raspberry Pi & Desktop."""

from __future__ import annotations

import logging
import platform
import re
import subprocess
from dataclasses import dataclass
from typing import Optional

logger = logging.getLogger(__name__)


@dataclass
class SystemStats:
    cpu_percent: float
    ram_percent: float
    temp_c: Optional[float]
    wifi_rssi_dbm: Optional[int] = None
    ram_used_gb: float = 0.0
    ram_total_gb: float = 0.0
    disk_free_gb: Optional[float] = None
    disk_total_gb: Optional[float] = None


def read_system_stats() -> SystemStats:
    try:
        import psutil
    except ImportError:
        return SystemStats(0.0, 0.0, None)

    try:
        cpu = float(psutil.cpu_percent(interval=None))
        vm = psutil.virtual_memory()
        ram = float(vm.percent)
        used_gb = float(vm.used) / (1024**3)
        total_gb = float(vm.total) / (1024**3)
        temp = _read_cpu_temp(psutil)
        rssi = read_wifi_rssi()
        disk_free, disk_total = _read_disk_gb(psutil)
        return SystemStats(
            cpu_percent=cpu,
            ram_percent=ram,
            temp_c=temp,
            wifi_rssi_dbm=rssi,
            ram_used_gb=used_gb,
            ram_total_gb=total_gb,
            disk_free_gb=disk_free,
            disk_total_gb=disk_total,
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("System-Stats Fehler: %s", exc)
        return SystemStats(0.0, 0.0, None)


def read_wifi_rssi() -> Optional[int]:
    """WLAN-Signal in dBm (Linux/Pi bevorzugt)."""
    system = platform.system().lower()
    if system == "linux":
        for cmd in (
            ["iwconfig"],
            ["iw", "dev"],
        ):
            try:
                raw = subprocess.check_output(
                    cmd, stderr=subprocess.DEVNULL, timeout=1.5
                )
            except (OSError, subprocess.SubprocessError):
                continue
            out = raw.decode("utf-8", errors="replace")
            match = re.search(r"Signal level[=:]?\s*(-?\d+)", out, re.I)
            if match:
                return int(match.group(1))
            match = re.search(r"signal:\s*(-?\d+)\s*dBm", out, re.I)
            if match:
                return int(match.group(1))
    return None


def ping_latency_ms(host: str, timeout_s: float = 1.0) -> Optional[float]:
    """Einfache Ping-Latenz in ms oder None (Windows-cp1252-sicher)."""
    if not host or "XX" in host:
        return None

    system = platform.system().lower()
    if system == "windows":
        cmd = ["ping", "-n", "1", "-w", str(int(timeout_s * 1000)), host]
    else:
        cmd = ["ping", "-c", "1", "-W", str(int(max(1, timeout_s))), host]

    try:
        raw = subprocess.check_output(
            cmd,
            stderr=subprocess.STDOUT,
            timeout=timeout_s + 1.5,
        )
    except subprocess.CalledProcessError as exc:
        raw = exc.output or b""
    except (OSError, subprocess.SubprocessError):
        return None

    if not raw:
        return None

    out = raw.decode("utf-8", errors="replace")
    match = re.search(r"(?:Zeit|time)[=<>]\s*([\d.]+)\s*ms", out, re.I)
    if match:
        return float(match.group(1))
    return None


def _read_disk_gb(psutil_mod) -> tuple[Optional[float], Optional[float]]:
    try:
        # Pi: Root-FS der SD-Karte; Windows: aktuelles Laufwerk
        path = "/" if platform.system().lower() == "linux" else "C:\\"
        usage = psutil_mod.disk_usage(path)
        return float(usage.free) / (1024**3), float(usage.total) / (1024**3)
    except Exception:  # noqa: BLE001
        return None, None


def _read_cpu_temp(psutil_mod) -> Optional[float]:
    # 1) Linux sysfs (Raspberry Pi)
    try:
        with open("/sys/class/thermal/thermal_zone0/temp", encoding="utf-8") as fh:
            return int(fh.read().strip()) / 1000.0
    except (OSError, ValueError):
        pass
    # 2) psutil sensors (Desktop / manche Boards)
    try:
        temps = psutil_mod.sensors_temperatures(fahrenheit=False)
        if temps:
            for key in ("cpu_thermal", "coretemp", "k10temp", "acpi"):
                entries = temps.get(key)
                if entries:
                    return float(entries[0].current)
            for entries in temps.values():
                if entries:
                    return float(entries[0].current)
    except Exception:  # noqa: BLE001
        pass
    return None
