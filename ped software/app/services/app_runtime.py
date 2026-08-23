"""CLI, Logging, Single-Instance, Versionsinfo."""

from __future__ import annotations

import argparse
import json
import logging
import sys
import threading
import time
import urllib.request
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path

APP_NAME = "SkyPanel"
APP_ORGANIZATION = "FenixOverhead"
APP_VERSION = "1.0.0"
DEBUG_ENV_FILE = Path(".dbg") / "main-unexpected-quit.env"
DEBUG_SERVER_URL_DEFAULT = "http://127.0.0.1:7777/event"
DEBUG_SESSION_ID_DEFAULT = "main-unexpected-quit"
SINGLE_INSTANCE_KEY = "FenixControlPanel_SingleInstance_v1"
_single_instance_guard = None


class SafeRotatingFileHandler(RotatingFileHandler):
    """RotatingFileHandler, der bei WinError 32 nicht mit Tracebacks zuspammt."""

    def doRollover(self) -> None:
        try:
            super().doRollover()
        except PermissionError:
            try:
                if self.stream:
                    self.stream.close()
            except Exception:
                pass
            self.stream = self._open()
        except OSError as exc:
            if getattr(exc, "winerror", None) == 32:
                try:
                    if self.stream:
                        self.stream.close()
                except Exception:
                    pass
                self.stream = self._open()
                return
            raise


def project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def log_file_path() -> Path:
    root = project_root()
    log_dir = root / "logs"
    log_dir.mkdir(exist_ok=True)
    return log_dir / "fenix_control_panel.log"


def setup_logging(*, verbose: bool = False) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    root = logging.getLogger()
    root.setLevel(level)
    fmt = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    if not any(isinstance(h, logging.StreamHandler) for h in root.handlers):
        # Konsole-Handler mit UTF-8
        if sys.platform == "win32":
            import io
            # Versuche, stdout mit UTF-8 zu öffnen
            try:
                sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
                sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")
            except Exception:
                pass
        console = logging.StreamHandler(sys.stdout)
        console.setFormatter(fmt)
        root.addHandler(console)
    log_path = log_file_path()
    if not any(
        isinstance(h, RotatingFileHandler)
        and getattr(h, "baseFilename", "") == str(log_path)
        for h in root.handlers
    ):
        file_handler = SafeRotatingFileHandler(
            log_path,
            maxBytes=2_000_000,
            backupCount=5,
            encoding="utf-8",
            delay=True,
        )
        file_handler.setFormatter(fmt)
        root.addHandler(file_handler)
    logging.getLogger("SimConnect").setLevel(logging.ERROR)

#region debug-point main-py-crash:debug-event
def debug_event(event: str, **data) -> None:
    """Debug-Telemetrie — nur wenn .dbg/*.env existiert, nie UI-blockierend."""

    env_path = project_root() / DEBUG_ENV_FILE
    if not env_path.is_file():
        return

    def _hypothesis_id(name: str) -> str:
        if "exception" in name:
            return "A"
        if "thread" in name:
            return "B"
        if "qt." in name:
            return "E"
        return "C"

    def _send() -> None:
        url = DEBUG_SERVER_URL_DEFAULT
        session_id = DEBUG_SESSION_ID_DEFAULT
        try:
            content = env_path.read_text(encoding="utf-8", errors="ignore")
            for line in content.splitlines():
                if line.startswith("DEBUG_SERVER_URL="):
                    url = line.split("=", 1)[1].strip() or url
                elif line.startswith("DEBUG_SESSION_ID="):
                    session_id = line.split("=", 1)[1].strip() or session_id
        except Exception:
            pass

        payload = {
            "sessionId": session_id,
            "runId": "pre-fix",
            "hypothesisId": _hypothesis_id(event),
            "location": "app_runtime.py:debug_event",
            "msg": f"[DEBUG] {event}",
            "data": data,
            "ts": int(time.time() * 1000),
        }
        try:
            req = urllib.request.Request(
                url,
                data=json.dumps(payload, ensure_ascii=True).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            urllib.request.urlopen(req, timeout=0.15).read()
        except Exception:
            pass

    try:
        threading.Thread(
            target=_send,
            daemon=True,
            name="debug-event",
        ).start()
    except Exception:
        pass
#endregion


def build_version_text() -> str:
    root = project_root()
    parts = [f"{APP_NAME} {APP_VERSION}"]
    git_dir = root / ".git"
    if git_dir.is_dir():
        head = git_dir / "HEAD"
        if head.is_file():
            ref = head.read_text(encoding="utf-8", errors="ignore").strip()
            if ref.startswith("ref:"):
                ref_path = git_dir / ref.split(":", 1)[1].strip()
                if ref_path.is_file():
                    parts.append(f"git {ref_path.read_text(encoding='utf-8', errors='ignore').strip()[:8]}")
            elif len(ref) >= 8:
                parts.append(f"git {ref[:8]}")
    parts.append(datetime.now(timezone.utc).strftime("%Y-%m-%d"))
    return " — ".join(parts)


def parse_cli_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="fenix_control_panel")
    parser.add_argument("--version", action="store_true", help="Versionsinfo anzeigen")
    parser.add_argument("--agent", action="store_true", help="Panel-Agent-Modus erzwingen")
    parser.add_argument("--no-wasm", action="store_true", help="wasm_interface.py nicht starten")
    parser.add_argument("-v", "--verbose", action="store_true", help="Ausführliches Logging")
    parser.add_argument(
        "--mode",
        choices=("full", "flash", "sim"),
        default="full",
        help="App-Modus: full=alles, flash=nur Flash/Log (keine Sim/Bridge-Autostarts), sim=nur Sim/Bridge",
    )
    parser.add_argument(
        "--allow-foreign-firmware",
        action="store_true",
        help="Fremde Firmware zulassen (überspringt Panel-Zielprüfung/Verifikation beim Flashen)",
    )
    parser.add_argument(
        "--allow-multiple",
        action="store_true",
        help="Mehrere App-Instanzen erlauben (COM-Konflikte möglich)",
    )
    return parser.parse_args(argv)


def ensure_single_instance(*, allow_multiple: bool = False) -> bool:
    """True wenn diese Instanz die einzige ist."""
    global _single_instance_guard
    if allow_multiple:
        _single_instance_guard = None
        return True
    try:
        from PySide6.QtCore import QSharedMemory
    except ImportError:
        return True

    shared = QSharedMemory(SINGLE_INSTANCE_KEY)
    if shared.attach():
        return False
    if not shared.create(1):
        return False
    # Die Referenz muss leben bleiben, sonst wird das Segment sofort wieder
    # freigegeben und der Single-Instance-Schutz ist wirkungslos.
    _single_instance_guard = shared
    return True
