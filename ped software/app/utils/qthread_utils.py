"""Shared QThread stop/release helpers — single place for crash-safe cleanup."""

from __future__ import annotations

import time

from PySide6.QtCore import QThread
from PySide6.QtWidgets import QApplication


def safe_release_qthread(thread: QThread | None) -> None:
    """Schedule deletion only after the OS thread has exited."""
    if thread is None:
        return
    if thread.isRunning():
        thread.finished.connect(thread.deleteLater)
    else:
        thread.deleteLater()


def wait_for_qthread_worker(
    worker: QThread | None,
    *,
    timeout: float = 5.0,
) -> bool:
    """Wait until worker exits while keeping the UI responsive."""
    if worker is None or not worker.isRunning():
        return True
    stop = getattr(worker, "stop", None)
    if callable(stop):
        stop()
    deadline = time.monotonic() + max(0.1, float(timeout))
    while worker.isRunning() and time.monotonic() < deadline:
        app = QApplication.instance()
        if app is not None:
            app.processEvents()
        time.sleep(0.02)
    if worker.isRunning():
        remaining_ms = int(max(500.0, (deadline - time.monotonic()) * 1000.0))
        return bool(worker.wait(remaining_ms))
    return True


def stop_qthread_worker(
    worker: QThread | None,
    *,
    timeout: float = 8.0,
) -> bool:
    """Signal worker.stop(), wait for exit, then release safely."""
    if worker is None:
        return True
    stopped = wait_for_qthread_worker(worker, timeout=timeout)
    safe_release_qthread(worker)
    return stopped
