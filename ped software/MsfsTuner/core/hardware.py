"""Detect local PC hardware for MSFS profile selection."""

from __future__ import annotations

import platform
import re
import shutil
import subprocess
from dataclasses import dataclass


@dataclass(frozen=True)
class HardwareInfo:
    cpu_name: str
    cpu_cores_logical: int
    cpu_cores_physical: int
    ram_gb: float
    gpu_name: str
    gpu_vram_gb: float | None
    os_name: str

    @property
    def summary_lines(self) -> list[str]:
        vram = f"{self.gpu_vram_gb:.1f} GB" if self.gpu_vram_gb else "unbekannt"
        return [
            f"CPU: {self.cpu_name}",
            f"Kerne: {self.cpu_cores_physical} physisch / {self.cpu_cores_logical} logisch",
            f"RAM: {self.ram_gb:.1f} GB",
            f"GPU: {self.gpu_name}",
            f"VRAM: {vram}",
            f"OS: {self.os_name}",
        ]


def _run_powershell(script: str) -> str:
    exe = shutil.which("powershell") or shutil.which("pwsh")
    if not exe:
        return ""
    try:
        result = subprocess.run(
            [exe, "-NoProfile", "-Command", script],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return (result.stdout or "").strip()


def _cpu_name() -> str:
    out = _run_powershell("(Get-CimInstance Win32_Processor | Select-Object -First 1).Name")
    return out or platform.processor() or "Unbekannte CPU"


def _cpu_cores() -> tuple[int, int]:
    logical = 0
    physical = 0
    out = _run_powershell(
        "$c = Get-CimInstance Win32_Processor | Select-Object -First 1; "
        "Write-Output \"$($c.NumberOfLogicalProcessors)|$($c.NumberOfCores)\""
    )
    if "|" in out:
        left, right = out.split("|", 1)
        try:
            logical = int(left.strip())
            physical = int(right.strip())
        except ValueError:
            pass
    if not logical:
        import os

        logical = int(os.cpu_count() or 0)
    if not physical:
        physical = max(1, logical // 2)
    return physical, logical


def _ram_gb() -> float:
    out = _run_powershell(
        "[math]::Round((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory / 1GB, 1)"
    )
    try:
        return float(out.replace(",", "."))
    except ValueError:
        return 0.0


def _gpu_info() -> tuple[str, float | None]:
    out = _run_powershell(
        "Get-CimInstance Win32_VideoController | "
        "Sort-Object -Property AdapterRAM -Descending | "
        "Select-Object -First 1 | "
        "ForEach-Object { \"$($_.Name)|$($_.AdapterRAM)\" }"
    )
    if not out:
        return "Unbekannte GPU", None
    name, _, ram_raw = out.partition("|")
    name = name.strip() or "Unbekannte GPU"
    vram_gb: float | None = None
    try:
        ram_bytes = int(ram_raw.strip())
        # Some drivers report AdapterRAM capped / wrong; still useful as hint.
        if ram_bytes > 0:
            vram_gb = round(ram_bytes / (1024**3), 1)
    except ValueError:
        pass
    return name, vram_gb


def detect_hardware() -> HardwareInfo:
    physical, logical = _cpu_cores()
    gpu_name, gpu_vram = _gpu_info()
    return HardwareInfo(
        cpu_name=_cpu_name(),
        cpu_cores_logical=logical,
        cpu_cores_physical=physical,
        ram_gb=_ram_gb(),
        gpu_name=gpu_name,
        gpu_vram_gb=gpu_vram,
        os_name=f"{platform.system()} {platform.release()}",
    )


def score_gpu(gpu_name: str, vram_gb: float | None) -> int:
    """Rough 0–100 GPU strength score for preset selection."""
    name = gpu_name.lower()
    score = 40
    if vram_gb:
        score += min(35, int(vram_gb * 4))

    high = ("4090", "4080", "7900", "3080", "3090", "4070 ti", "4070ti", "6800", "6900")
    mid = ("4070", "4060", "3070", "3060", "6700", "7600", "2080", "2070")
    low = ("1650", "1660", "1050", "rx 580", "rx 570", "intel", "uhd", "iris")

    if any(token in name for token in high):
        score += 30
    elif any(token in name for token in mid):
        score += 18
    elif any(token in name for token in low):
        score -= 10

    # Extract RTX/GTX number as soft bonus
    m = re.search(r"(?:rtx|gtx)\s*(\d{3,4})", name)
    if m:
        try:
            n = int(m.group(1))
            if n >= 4070:
                score += 10
            elif n >= 3060:
                score += 5
        except ValueError:
            pass

    return max(0, min(100, score))


def score_cpu(cores_logical: int, ram_gb: float) -> int:
    score = min(40, cores_logical * 4)
    if ram_gb >= 64:
        score += 30
    elif ram_gb >= 32:
        score += 22
    elif ram_gb >= 16:
        score += 12
    else:
        score += 4
    return max(0, min(100, score))
