"""Top-Prozesse via psutil (für den Prozesse-Tab)."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Optional

logger = logging.getLogger(__name__)


@dataclass
class ProcessRow:
    pid: int
    name: str
    cpu_percent: float
    memory_percent: float


@dataclass
class ProcessSnapshot:
    total: int
    rows: list[ProcessRow]


def sample_top_processes(top_n: int = 10) -> ProcessSnapshot:
    try:
        import psutil
    except ImportError:
        return ProcessSnapshot(total=0, rows=[])

    rows: list[ProcessRow] = []
    total = 0
    try:
        # Baseline für cpu_percent
        for proc in psutil.process_iter(["pid", "name"]):
            total += 1
            try:
                proc.cpu_percent(interval=None)
            except (psutil.Error, AttributeError):
                continue

        # Kurze Pause für sinnvolle CPU-% – Caller läuft im Worker-Thread
        import time

        time.sleep(0.15)

        collected: list[ProcessRow] = []
        for proc in psutil.process_iter(["pid", "name", "cpu_percent", "memory_percent"]):
            try:
                info = proc.info
                name = info.get("name") or "?"
                pid = int(info.get("pid") or 0)
                cpu = float(info.get("cpu_percent") or 0.0)
                mem = float(info.get("memory_percent") or 0.0)
                collected.append(
                    ProcessRow(pid=pid, name=name, cpu_percent=cpu, memory_percent=mem)
                )
            except (psutil.Error, TypeError, ValueError):
                continue

        collected.sort(key=lambda r: r.cpu_percent, reverse=True)
        rows = collected[: max(1, top_n)]
        total = max(total, len(collected))
    except Exception as exc:  # noqa: BLE001
        logger.debug("Prozessliste Fehler: %s", exc)

    return ProcessSnapshot(total=total, rows=rows)


def kill_process(pid: int) -> tuple[bool, str]:
    try:
        import psutil
    except ImportError:
        return False, "psutil fehlt"

    try:
        proc = psutil.Process(pid)
        name = proc.name()
        proc.terminate()
        try:
            proc.wait(timeout=1.5)
        except psutil.TimeoutExpired:
            proc.kill()
        return True, f"Beendet: {name} (PID {pid})"
    except psutil.Error as exc:
        return False, str(exc)
