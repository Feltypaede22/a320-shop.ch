"""Startet / stoppt simconnect_lvar_bridge.py als Hintergrund-Prozess."""

from __future__ import annotations

import atexit
import logging
import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Optional, TextIO

logger = logging.getLogger(__name__)

_proc: Optional[subprocess.Popen] = None
_log_fh: Optional[TextIO] = None
_LOCK = Path(__file__).resolve().parent.parent / "data" / "lvar_bridge.pid"


def _script_path() -> Path:
    return Path(__file__).resolve().parent.parent / "simconnect_lvar_bridge.py"


def is_bridge_running() -> bool:
    global _proc
    if _proc is not None and _proc.poll() is None:
        return True
    if _LOCK.exists():
        try:
            pid = int(_LOCK.read_text(encoding="utf-8").strip())
            if sys.platform == "win32":
                import ctypes

                kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
                SYNCHRONIZE = 0x00100000
                handle = kernel32.OpenProcess(SYNCHRONIZE, False, pid)
                if handle:
                    kernel32.CloseHandle(handle)
                    return True
            else:
                os.kill(pid, 0)
                return True
        except Exception:  # noqa: BLE001
            try:
                _LOCK.unlink(missing_ok=True)
            except Exception:  # noqa: BLE001
                pass
    return False


def _tee_stdout(proc: subprocess.Popen, log_fh: TextIO) -> None:
    """Bridge-Stdout → Logdatei + Parent-Terminal (SIMVAR EVENT sichtbar)."""
    try:
        assert proc.stdout is not None
        for line in iter(proc.stdout.readline, ""):
            if not line:
                break
            try:
                log_fh.write(line)
                log_fh.flush()
            except Exception:  # noqa: BLE001
                pass
            try:
                sys.stdout.write(line)
                sys.stdout.flush()
            except Exception:  # noqa: BLE001
                pass
    except Exception:  # noqa: BLE001
        pass


def start_lvar_bridge(*, force: bool = False) -> bool:
    """Startet die Bridge im Hintergrund. True bei Start/bereits laufend."""
    global _proc, _log_fh
    if not force and is_bridge_running():
        logger.info("SimConnect-Bridge läuft bereits")
        return True

    script = _script_path()
    if not script.is_file():
        logger.warning("Bridge-Skript fehlt: %s", script)
        return False

    log_path = script.parent / "data" / "lvar_bridge.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)

    creationflags = 0
    if sys.platform == "win32":
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

    try:
        try:
            import config as _cfg

            default_host = str(getattr(_cfg, "DOOR_DISPLAY_HOST", "127.0.0.1"))
            default_hosts = getattr(_cfg, "DOOR_DISPLAY_HOSTS", (default_host,))
            if isinstance(default_hosts, (list, tuple)):
                hosts_csv = ",".join(str(h) for h in default_hosts)
            else:
                hosts_csv = str(default_hosts or default_host)
            default_port = str(getattr(_cfg, "DOOR_DISPLAY_PORT", 5005))
            cmd_bind = str(getattr(_cfg, "BRIDGE_CMD_BIND", "0.0.0.0"))
            cmd_port = str(getattr(_cfg, "BRIDGE_CMD_PORT", 5006))
        except Exception:  # noqa: BLE001
            default_host, hosts_csv = "127.0.0.1", "127.0.0.1"
            default_port, cmd_bind, cmd_port = "5005", "0.0.0.0", "5006"

        _log_fh = open(log_path, "a", encoding="utf-8")  # noqa: SIM115
        _proc = subprocess.Popen(
            [sys.executable, "-u", str(script)],
            cwd=str(script.parent),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            creationflags=creationflags,
            env={
                **os.environ,
                "DOOR_DISPLAY_HOST": os.environ.get("DOOR_DISPLAY_HOST", default_host),
                "DOOR_DISPLAY_HOSTS": os.environ.get("DOOR_DISPLAY_HOSTS", hosts_csv),
                "DOOR_DISPLAY_PORT": os.environ.get("DOOR_DISPLAY_PORT", default_port),
                "BRIDGE_CMD_BIND": os.environ.get("BRIDGE_CMD_BIND", cmd_bind),
                "BRIDGE_CMD_PORT": os.environ.get(
                    "BRIDGE_CMD_PORT",
                    os.environ.get("CAMERA_LOCK_CMD_PORT", cmd_port),
                ),
                "CAMERA_LOCK_CMD_PORT": os.environ.get(
                    "CAMERA_LOCK_CMD_PORT",
                    os.environ.get("BRIDGE_CMD_PORT", cmd_port),
                ),
                "PYTHONIOENCODING": "utf-8",
                "PYTHONUTF8": "1",
            },
        )
        _LOCK.write_text(str(_proc.pid), encoding="utf-8")
        atexit.register(stop_lvar_bridge)
        threading.Thread(
            target=_tee_stdout,
            args=(_proc, _log_fh),
            name="BridgeTee",
            daemon=True,
        ).start()
        logger.info("SimConnect-Bridge gestartet pid=%s log=%s", _proc.pid, log_path)
        print(
            f"[BRIDGE] Hintergrund gestartet (pid={_proc.pid}) → log: {log_path}",
            flush=True,
        )
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("SimConnect-Bridge Start fehlgeschlagen: %s", exc)
        print(f"[BRIDGE] Start fehlgeschlagen: {exc}", flush=True)
        return False


def stop_lvar_bridge() -> None:
    global _proc, _log_fh
    proc = _proc
    _proc = None
    if proc is not None and proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=3)
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass
        try:
            if proc.stdout is not None:
                proc.stdout.close()
        except Exception:  # noqa: BLE001
            pass
    if _log_fh is not None:
        try:
            _log_fh.close()
        except Exception:  # noqa: BLE001
            pass
        _log_fh = None
    try:
        _LOCK.unlink(missing_ok=True)
    except Exception:  # noqa: BLE001
        pass


def should_autostart_bridge() -> bool:
    import config

    if not getattr(config, "AUTO_START_LVAR_BRIDGE", True):
        return False

    # Fenix Control Panel liefert selbst UDP — keine Parallel-Bridge
    if getattr(config, "PREFER_FENIX_CONTROL_UDP", True):
        try:
            from modules.fenix_control_link import is_fenix_control_running

            if is_fenix_control_running():
                return False
        except Exception:  # noqa: BLE001
            pass

    if not getattr(config, "OFFLINE_TEST_MODE", False):
        return True
    try:
        from modules.msfs_simconnect import is_msfs_running

        return bool(is_msfs_running())
    except Exception:  # noqa: BLE001
        return False
