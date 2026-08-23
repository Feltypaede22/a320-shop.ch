"""Start/Stop der Suite-Programme mit 3s Abstand + MSFS-Erkennung."""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from suite_launcher.programs import (
    MSFS_PROCESS_NAMES,
    PYTHON,
    START_GAP_S,
    SUITE_PROGRAMS,
    SuiteProgram,
)

_NO_WINDOW = 0
if sys.platform == "win32":
    _NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)


@dataclass
class ProgramState:
    key: str
    label: str
    running: bool = False
    launchable: bool = False
    exe_path: str = ""
    last_action: str = "—"
    pid: int | None = None
    error: str = ""


def _running_names() -> set[str]:
    names: set[str] = set()
    if sys.platform != "win32":
        return names
    try:
        import psutil

        for proc in psutil.process_iter(["name"]):
            name = proc.info.get("name")
            if name:
                names.add(name.lower())
    except Exception:
        pass
    return names


def _is_running(prog: SuiteProgram, running: set[str] | None = None) -> bool:
    names = running if running is not None else _running_names()
    if any(n.lower() in names for n in prog.process_names):
        return True
    if prog.match_contains:
        return any(token in proc for proc in names for token in prog.match_contains)
    return False


def _msfs_running(running: set[str] | None = None) -> bool:
    names = running if running is not None else _running_names()
    return any(n.lower() in names for n in MSFS_PROCESS_NAMES)


class SuiteManager(QObject):
    """Startet Active Sky → Crew → Panel Hub → IVAO → vATIS im 3s-Takt."""

    status_changed = Signal()
    log_message = Signal(str, str)  # text, level

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._busy = False
        self._cancel = False
        self._stop_after_cancel = False
        self._owned_pids: dict[str, int] = {}
        self._exe_cache: dict[str, str | None] = {}
        self._states: dict[str, ProgramState] = {
            p.key: ProgramState(key=p.key, label=p.label) for p in SUITE_PROGRAMS
        }
        self.msfs_running = False
        self.refresh()

    @property
    def is_busy(self) -> bool:
        return self._busy

    @property
    def states(self) -> list[ProgramState]:
        return [self._states[p.key] for p in SUITE_PROGRAMS]

    def resolve_exe(self, prog: SuiteProgram) -> str | None:
        if prog.key in self._exe_cache:
            return self._exe_cache[prog.key]
        found: str | None = None
        if prog.python_script:
            script = Path(prog.python_script)
            if script.is_file():
                found = str(script)
        if found is None:
            for candidate in prog.exe_candidates:
                if candidate and Path(candidate).is_file():
                    found = candidate
                    break
        self._exe_cache[prog.key] = found
        return found

    def refresh(self) -> None:
        running = _running_names()
        self.msfs_running = _msfs_running(running)
        for prog in SUITE_PROGRAMS:
            st = self._states[prog.key]
            st.running = _is_running(prog, running)
            path = self.resolve_exe(prog)
            st.launchable = path is not None
            st.exe_path = path or ""
            if not st.running:
                st.pid = None
                self._owned_pids.pop(prog.key, None)
        self.status_changed.emit()

    def start_all(self) -> None:
        if self._busy:
            return
        self._busy = True
        self._cancel = False
        self._stop_after_cancel = False
        threading.Thread(target=self._do_start_all, daemon=True).start()

    def stop_all(self) -> None:
        if self._busy:
            self._cancel = True
            self._stop_after_cancel = True
            self.log_message.emit("Start wird abgebrochen, danach Beenden …", "warn")
            return
        self._busy = True
        self._cancel = True
        threading.Thread(target=self._do_stop_all, daemon=True).start()

    def _do_start_all(self) -> None:
        try:
            self.refresh()
            if not self.msfs_running:
                self.log_message.emit(
                    "MSFS läuft nicht — bitte zuerst Flight Simulator starten.",
                    "error",
                )
                return

            self.log_message.emit("MSFS erkannt — starte Suite …", "ok")
            first = True
            for prog in SUITE_PROGRAMS:
                if self._cancel:
                    self.log_message.emit("Start abgebrochen.", "warn")
                    break
                if not first:
                    self.log_message.emit(
                        f"Warte {START_GAP_S:.0f}s …",
                        "info",
                    )
                    deadline = time.time() + START_GAP_S
                    while time.time() < deadline:
                        if self._cancel:
                            break
                        time.sleep(0.2)
                    if self._cancel:
                        self.log_message.emit("Start abgebrochen.", "warn")
                        break
                first = False
                self._start_one(prog)
                self.refresh()
        finally:
            self._busy = False
            self.refresh()
            if self._stop_after_cancel:
                self._stop_after_cancel = False
                self.stop_all()

    def _start_one(self, prog: SuiteProgram) -> None:
        st = self._states[prog.key]
        if _is_running(prog):
            st.last_action = "läuft bereits"
            st.error = ""
            self.log_message.emit(f"{prog.label}: läuft bereits.", "info")
            return

        path = self.resolve_exe(prog)
        if not path:
            st.last_action = "nicht gefunden"
            st.error = "EXE/Skript nicht gefunden"
            self.log_message.emit(
                f"{prog.label}: Pfad nicht gefunden — ggf. installieren.",
                "warn",
            )
            return

        if sys.platform != "win32":
            st.last_action = "nur Windows"
            st.error = "nur Windows"
            return

        try:
            pid = self._launch(prog, path)
            if pid is not None:
                self._owned_pids[prog.key] = pid
                st.pid = pid
            st.last_action = "gestartet"
            st.error = ""
            pid_txt = f" (PID {pid})" if pid else ""
            self.log_message.emit(f"{prog.label}: gestartet{pid_txt}.", "ok")
        except Exception as exc:
            st.last_action = "Fehler"
            st.error = str(exc)
            self.log_message.emit(f"{prog.label}: Start fehlgeschlagen ({exc}).", "error")

    def _launch(self, prog: SuiteProgram, path: str) -> int | None:
        """Startet EXE/Skript so, dass GUI-Fenster wirklich sichtbar werden."""
        cwd = str(Path(path).parent)

        env = os.environ.copy()
        if prog.key == "crew":
            env["CREW_FROM_SUITE"] = "1"

        # Native EXE: unter Windows mit Suite-Flag starten wenn möglich.
        if not prog.python_script and sys.platform == "win32":
            if prog.key == "crew":
                flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                proc = subprocess.Popen(
                    [path, "--from-suite"],
                    cwd=cwd,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=flags,
                    close_fds=True,
                    env=env,
                )
                return proc.pid
            os.startfile(path)  # noqa: S606
            time.sleep(0.4)
            return self._find_pid(prog)

        cmd = [PYTHON, path] if prog.python_script else [path]
        # Crew Announcement: Suite-Herkunft markieren (Onboarding/Status)
        if prog.python_script and prog.key == "crew":
            cmd = [PYTHON, path, "--from-suite"]
        # Kein DETACHED_PROCESS — der verhindert bei manchen PySide-Apps das Fenster.
        flags = 0
        if sys.platform == "win32":
            flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        proc = subprocess.Popen(
            cmd,
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
            close_fds=True,
            env=env,
        )
        return proc.pid

    def _find_pid(self, prog: SuiteProgram) -> int | None:
        try:
            import psutil
        except ImportError:
            return None
        for proc in psutil.process_iter(["pid", "name"]):
            try:
                name = (proc.info.get("name") or "").lower()
                if any(n.lower() == name for n in prog.process_names):
                    return int(proc.info["pid"])
                if prog.match_contains and any(t in name for t in prog.match_contains):
                    return int(proc.info["pid"])
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
        return None

    def _do_stop_all(self) -> None:
        try:
            self.log_message.emit("Beende Suite …", "info")
            for prog in reversed(SUITE_PROGRAMS):
                self._stop_one(prog)
                time.sleep(0.3)
        finally:
            self._busy = False
            self.refresh()

    def _stop_one(self, prog: SuiteProgram) -> None:
        st = self._states[prog.key]
        killed = False

        pid = self._owned_pids.pop(prog.key, None)
        if pid is not None:
            killed = self._kill_pid(pid) or killed

        if sys.platform == "win32":
            for name in prog.process_names:
                try:
                    result = subprocess.run(
                        ["taskkill", "/F", "/T", "/IM", name],
                        capture_output=True,
                        text=True,
                        creationflags=_NO_WINDOW,
                        timeout=15,
                    )
                    if result.returncode == 0:
                        killed = True
                except Exception:
                    pass

            # Python-Apps: Lock-Dateien / Prozess-Commandline prüfen
            if prog.python_script:
                killed = self._kill_python_script(prog.python_script) or killed

        if killed:
            st.last_action = "beendet"
            st.error = ""
            st.pid = None
            self.log_message.emit(f"{prog.label}: beendet.", "ok")
        else:
            st.last_action = "war nicht aktiv"
            self.log_message.emit(f"{prog.label}: war nicht aktiv.", "info")

    def _kill_pid(self, pid: int) -> bool:
        if sys.platform != "win32":
            return False
        try:
            result = subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(pid)],
                capture_output=True,
                text=True,
                creationflags=_NO_WINDOW,
                timeout=15,
            )
            return result.returncode == 0
        except Exception:
            return False

    def _kill_python_script(self, script: str) -> bool:
        """Beendet Python-Prozesse, deren Kommandozeile das Skript enthält."""
        try:
            import psutil
        except ImportError:
            return False

        script_norm = str(Path(script).resolve()).lower()
        script_name = Path(script).name.lower()
        killed = False
        for proc in psutil.process_iter(["pid", "name", "cmdline"]):
            try:
                name = (proc.info.get("name") or "").lower()
                if name not in ("python.exe", "pythonw.exe", "py.exe"):
                    continue
                cmdline = proc.info.get("cmdline") or []
                joined = " ".join(cmdline).lower().replace("/", "\\")
                if script_norm in joined or script_name in joined:
                    if proc.pid == os.getpid():
                        continue
                    proc.kill()
                    killed = True
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
        return killed
