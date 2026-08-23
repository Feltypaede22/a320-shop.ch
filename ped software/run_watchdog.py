"""Watchdog-Starter fuer main.py — startet die App automatisch neu, wenn sie
durch einen nativen Absturz (z.B. "Windows fatal exception: access violation"
in einem seriellen Read/Write-Syscall bei instabiler USB-Hardware) beendet
wird, OHNE dass der Benutzer selbst etwas tun muss.

Hintergrund: Ein echter Access-Violation-Crash in einem Hintergrund-Thread
(z.B. pyserial's serialwin32.read()) kann in Python NICHT abgefangen werden
(kein try/except rettet davor) -- das Betriebssystem beendet in diesem Fall
den GESAMTEN Prozess sofort mit dem Exit-Code 0xC0000005
(STATUS_ACCESS_VIOLATION). main.py selbst kann sich davor nicht schuetzen;
das Einzige, was zuverlaessig hilft, ist ein AEUSSERER Watchdog-Prozess, der
main.py beobachtet und bei einem unsauberen Exit automatisch neu startet.

Benutzung: Statt main.py direkt zu starten, dieses Skript starten:
    python run_watchdog.py
(oder eine Verknuepfung/Batch-Datei darauf zeigen lassen).

Ein normales Schliessen des Hauptfensters (Exit-Code 0) beendet den
Watchdog ebenfalls sauber -- es wird NUR bei einem echten Crash automatisch
neu gestartet.

Der Watchdog gibt bei Absturzschleifen NIE dauerhaft auf: bei wiederholten
Abstuerzen (insbesondere wenn immer derselbe COM-Port haengt, siehe
_read_leaked_port/_resolve_board_name) schaltet er auf einen laengeren
Neustart-Abstand um und nennt in watchdog.log das konkret betroffene Board,
probiert aber unbegrenzt im Hintergrund weiter -- main.py muss vom Benutzer
nie manuell neu gestartet werden.
"""
from __future__ import annotations
import datetime, json, os, subprocess, sys, time
from pathlib import Path; _BASE_DIR = Path(__file__).resolve().parent; _MAIN_PY = _BASE_DIR / "skypanel.py"; _LOG_PATH = _BASE_DIR / "watchdog.log"; _LEAK_STATUS_PATH = _BASE_DIR / "leaked_port_status.json"; _PCBS_JSON_PATH = _BASE_DIR / "data" / "pcbs.json"; _DIAGNOSTIC_ENV = dict(os.environ); _MAX_RESTARTS_PER_WINDOW = 15; _RESTART_WINDOW_SEC = 900; _RESTART_COOLDOWN_SEC = 6.0; _RESTART_COOLDOWN_MAX_SEC = 60.0

_SAME_PORT_LEAK_ESCALATION_THRESHOLD = 3

_ACCESS_VIOLATION = 3221225477; _STACK_OVERFLOW = 3221225725; _LEAKED_SERIAL_HANDLE = 77
def _log(message: "str") -> "None":
    line = f"[{datetime.datetime.now()}] {message}"; print(line, flush=True)
    try:
        with open(_LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass

def _exit_code_signed_to_unsigned(code: "int") -> "int":
    if code < 0:
        return code & 4294967295
    
    return code

def _read_leaked_port() -> "str | None":
    try:
        raw = _LEAK_STATUS_PATH.read_text(encoding="utf-8")
        data = json.loads(raw)
        ts = float(data.get("ts", 0.0))
        if time.time() - ts > 20.0:
            return None
        port = data.get("port")
        if port:
            return str(port)
    except (OSError, ValueError, json.JSONDecodeError):
        pass

def _resolve_board_name(port: "str | None") -> "str | None":
    if not port:
        return None
    try:
        raw = _PCBS_JSON_PATH.read_text(encoding="utf-8")
        data = json.loads(raw)
        normalized = port.strip().upper()
        for board in data.get("boards", []):
            candidates = {str(board.get("serial_port") or "").strip().upper(),
                
                str(board.get("last_serial_port") or "").strip().upper()}
            if not normalized in candidates:
                continue
            elif not normalized:
                pass
            elif not board.get("name"):
                board.get("name")
            name = board.get("module_name")
            if name:
                return str(name)
        return
    except (OSError, ValueError, json.JSONDecodeError):
        pass

def main() -> "int":
    try:
        pass
    except Exception:
        exc = _RESTART_COOLDOWN_SEC
        _log(f"Konnte main.py nicht starten: {exc!r} — versuche es in 10s erneut.")
        time.sleep(10.0)
    
    t = ""

if __name__ == "__main__":
    sys.exit(main())
