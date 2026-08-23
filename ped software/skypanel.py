"""SkyPanel - MAX PERFORMANCE - Clean & Minimal."""
from __future__ import annotations

import sys
import traceback
import faulthandler
import datetime
import time
import os
import threading

# Schuetzt ALLE Python-seitigen Schreibzugriffe auf main_events.log (_mark(),
# qt_msg_handler(), my_excepthook()) untereinander. Vorher oeffnete jede dieser
# drei Stellen bei jedem Aufruf ihr eigenes, unabhaengiges open(path, "a")-
# Handle auf crash_last.log -- ruft z.B. ein Qt-Warning-Handler und ein
# periodischer _mark()-Call aus verschiedenen Threads nahezu gleichzeitig auf,
# koennen sich ihre Schreibvorgaenge auf Windows gegenseitig "zerhacken" (ein
# write() haengt mitten in einem anderen, unvollstaendigen write()). Das
# erzeugte in der Praxis genau solche verwirrenden Fragmente wie
# 'File "<shim>"Windows fatal exception: access violation' mitten in einem
# ansonsten normalen periodischen Thread-Dump -- sah wie ein zweiter Absturz
# aus, war aber nur ein Log-Schreib-Artefakt. Fix: diese drei Python-Stellen
# schreiben jetzt gemeinsam Lock-geschuetzt in eine EIGENE Datei
# (main_events.log), komplett getrennt von faulthandlers crash_last.log.
# faulthandler selbst (echte Signal-Handler + periodischer
# dump_traceback_later) schreibt bewusst NICHT ueber diesen Lock (das waere
# im Signal-Kontext unsicher/deadlock-gefaehrdet), sondern weiterhin direkt in
# die separate _crash_fd-Datei (siehe unten) -- dadurch koennen sich die
# beiden Schreiber nie mehr gegenseitig zerhacken.
_LOG_WRITE_LOCK = threading.Lock()

# Windows-Konsole nutzt oft cp1252/cp850 statt UTF-8 — Log-Zeilen mit
# Sonderzeichen (→, Umlaute) würden sonst mit UnicodeEncodeError abbrechen
# und das Logging-Modul spammt "--- Logging error ---" auf die Konsole.
from app.runtime_paths import configure_stdio_utf8, data_file, open_append_log, writable_app_dir

configure_stdio_utf8()

_CRASH_LOG = data_file("SkyPanel", "crash_last.log")
_MAIN_EVENTS_LOG = data_file("SkyPanel", "main_events.log")

# SimConnect spamt sonst „OS error: 0xc00000b0“ auf die Konsole.
try:
    class _OsErrorFilter:
        def __init__(self, stream):
            self._stream = stream
        def write(self, text):
            if not self._stream:
                return len(text) if text else 0
            if text and "OS error:" in text and ("0xc00000b0" in text or "WinError -1073741648" in text):
                return len(text)
            return self._stream.write(text) if text else 0
        def flush(self):
            if self._stream:
                self._stream.flush()
        def __getattr__(self, name):
            if not self._stream:
                raise AttributeError(name)
            return getattr(self._stream, name)
    if sys.stdout is not None and not isinstance(sys.stdout, _OsErrorFilter):
        sys.stdout = _OsErrorFilter(sys.stdout)
    if sys.stderr is not None and not isinstance(sys.stderr, _OsErrorFilter):
        sys.stderr = _OsErrorFilter(sys.stderr)
except Exception:
    pass

# faulthandler: schreibt C-Level-Stacktrace bei Absturz (segfault, abort, qFatal)
try:
    # crash_last.log wurde bisher NIE gekuerzt und bei haeufigen Crash-
    # Schleifen (jeder Neustart haengt ein neues Thread-Dump-APP-START an)
    # innerhalb weniger Stunden auf hunderttausende Zeilen / zweistellige MB
    # angewachsen -- unnoetiger Disk-I/O bei jedem Start und macht die Datei
    # fuer Diagnose praktisch unlesbar. Ab einer Groesse von 5 MB wird sie
    # hier VOR dem Oeffnen in Append-Modus einmalig gekuerzt (nur die letzten
    # ~2 MB bleiben erhalten -- reicht fuer den letzten Crash-Kontext).
    try:
        if _CRASH_LOG.is_file() and _CRASH_LOG.stat().st_size > 5 * 1024 * 1024:
            with _CRASH_LOG.open("rb") as _old_fd:
                _old_fd.seek(-2 * 1024 * 1024, os.SEEK_END)
                _tail = _old_fd.read()
            with _CRASH_LOG.open("wb") as _trunc_fd:
                _trunc_fd.write(
                    b"=== (aeltere Eintraege automatisch gekuerzt, Datei war > 5 MB) ===\n"
                )
                _trunc_fd.write(_tail)
    except OSError:
        pass
    _crash_fd = open_append_log(_CRASH_LOG)
    _crash_fd.write(f"\n=== APP START {datetime.datetime.now()} ===\n")
    _crash_fd.flush()
    faulthandler.enable(file=_crash_fd)
    # GEFUNDENER HAUPTVERURSACHER der wochenlangen "Windows fatal exception:
    # access violation"-Abstuerze (per Windows-Minidump-Analyse in
    # C:\CrashDumps bestaetigt -- siehe python.exe.*.dmp): faulthandler.
    # dump_traceback_later() lief hier frueher alle 30s als "TEMP-DIAGNOSE"
    # fuer Hang-Suche und wurde nie wieder entfernt. Diese Funktion laeuft in
    # einem eigenen C-Hilfsthread und liest dabei OHNE GIL/Synchronisierung
    # die rohen Frame-Ketten JEDES anderen Python-Threads, WAEHREND diese
    # Threads normal weiterlaufen und ihre Frames staendig pushen/poppen.
    # Bei dieser App mit 10+ Dauerthreads (Serial-Worker, WASM-Dispatch,
    # MCDU-HID-Reader/Writer, EFB-WebSocket, ...) fuehrte dieses Race
    # wiederholt zu einem Use-after-free auf ein bereits freigegebenes
    # Frame-/Code-Objekt -- die Analyse der echten Minidumps zeigte den
    # Absturz 3x exakt in _Py_DumpTracebackThreads() und 2x in
    # PyCode_Addr2Line() (beide NUR von dump_traceback_later() benutzt),
    # bei IDENTISCHER Instruktionsadresse in python312.dll -- also
    # reproduzierbarer Interpreter-Bug durch diese Funktion, keine instabile
    # USB-Hardware. faulthandler.enable() (oben, echter Signal-Handler bei
    # TATSAECHLICHEN Crashes) bleibt aktiv und ist sicher -- nur der
    # periodische Hintergrund-Dump wird entfernt.
except Exception:
    faulthandler.enable()

# MAX GESCHWINDIGKEIT: Keine überflüssigen Imports
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import Qt

# Alle Debug Funktionen DEAKTIVIERT für MAX SPEED
def debug_log(*args, **kwargs):
    pass


_BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# Cache-Aufräumen (alte __pycache__/.pio/.tmp_*-Ordner aus vorherigen
# Sitzungen) läuft NICHT mehr automatisch bei jedem Start -- das hat bei
# jedem Start eine Rückfrage-Meldung gezeigt, die genervt hat. Die Logik
# lebt jetzt in app.services.cache_cleanup und wird nur noch manuell über
# Einstellungen → Allgemein → "Alten Cache jetzt löschen" ausgelöst.


def main() -> int:
    """MAX SPEED Startmodus."""
    lock_file = None

    def _acquire_named_lock(filename: str):
        # Verhindert Doppelstarts/Konflikte ueber Lock-Dateien.
        if os.name != "nt":
            return None
        try:
            import msvcrt

            path = os.path.abspath(filename)
            fh = open(path, "a+b")
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            return fh
        except Exception:
            return False

    def _release_single_instance_lock(fh) -> None:
        if not fh or fh is False:
            return
        if os.name != "nt":
            try:
                fh.close()
            except Exception:
                pass
            return
        try:
            import msvcrt

            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        except Exception:
            pass
        try:
            fh.close()
        except Exception:
            pass

    def _is_other_instance_running(filename: str) -> bool:
        probe = _acquire_named_lock(filename)
        if probe is False:
            return True
        _release_single_instance_lock(probe)
        return False

    def _mark(stage: str) -> None:
        try:
            with _LOG_WRITE_LOCK, open(_MAIN_EVENTS_LOG, "a", encoding="utf-8") as f:
                f.write(f"[MAIN] {datetime.datetime.now()}: {stage}\n")
        except Exception:
            pass

    _mark("skypanel.enter")
    lock_file = _acquire_named_lock(str(data_file("SkyPanel", "skypanel.lock")))
    if lock_file is False:
        _mark("skypanel.locked.already_running")
        print("SkyPanel laeuft bereits. Zweiten Start abgebrochen.")
        return 0
    if _is_other_instance_running(str(data_file("SkyPanel", "skypanel_integration.lock"))):
        _mark("integration.locked.already_running")
        print("SkyPanel Integration laeuft bereits. Bitte zuerst Integration Main schliessen.")
        _release_single_instance_lock(lock_file)
        return 0
    # Logging robust initialisieren:
    # Wenn bridge_run.log gesperrt ist, auf alternativen Dateinamen ausweichen
    # statt den App-Start zu blockieren.
    import logging.handlers

    def _configure_logging() -> str:
        fmt = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
        handlers: list[logging.Handler] = []
        if sys.stdout is not None:
            handlers.append(logging.StreamHandler(sys.stdout))
        selected = ""
        log_dir = writable_app_dir("SkyPanel") / "logs"

        candidates = [
            str(log_dir / "bridge_run.log"),
            str(log_dir / f"bridge_run_{os.getpid()}.log"),
        ]
        fallback_paths = [
            os.path.join(os.environ.get("TEMP", r"C:\Temp"), f"bridge_run_{os.getpid()}.log"),
            os.path.join(os.path.expanduser("~"), "Desktop", f"bridge_run_{os.getpid()}.log"),
        ]
        for path in candidates + fallback_paths:
            try:
                parent = os.path.dirname(path)
                if parent:
                    os.makedirs(parent, exist_ok=True)
                # Vorab kurzer Schreibtest, damit gesperrte Pfade direkt erkannt werden.
                with open(path, "a", encoding="utf-8"):
                    pass
                # RotatingFileHandler statt normalem FileHandler: bridge_run.log
                # wuchs bisher unbegrenzt (append-only seit Wochen) und war
                # zuletzt >1 GB gross -- das macht die Datei praktisch unlesbar
                # (jedes Tool/jeder Editor braucht ewig zum Oeffnen) und ist
                # unnoetiger Festplatten-/IO-Ballast im Dauerbetrieb. 20 MB pro
                # Datei, 5 Backups (bridge_run.log.1 .. .5) sind mehr als genug
                # fuer jede realistische Fehlersuche.
                file_handler = logging.handlers.RotatingFileHandler(
                    path,
                    mode="a",
                    encoding="utf-8",
                    maxBytes=20 * 1024 * 1024,
                    backupCount=5,
                )
                handlers.append(file_handler)
                selected = path
                print(f"Logging nach: {selected}")
                break
            except (PermissionError, OSError) as exc:
                print(f"Kann nicht in {path} schreiben: {exc}")
                continue
        try:
            logging.basicConfig(
                level=logging.WARNING,
                format=fmt,
                handlers=handlers,
                force=True,
            )
        except Exception:
            # Absolute fallback: console-only logging, app must still boot.
            handlers_fb: list[logging.Handler] = []
            if sys.stdout is not None:
                handlers_fb.append(logging.StreamHandler(sys.stdout))
            logging.basicConfig(
                level=logging.WARNING,
                format=fmt,
                handlers=handlers_fb,
                force=True,
            )
        if not selected:
            print("WARN: Nur Konsolen-Logging aktiv")
        return selected

    _log_path = _configure_logging()
    if not _log_path:
        print("WARN: Logdatei gesperrt, laufe nur mit Konsolen-Logging.")
    # Key-Module auf INFO damit wir Bridge-Start und Panel-Verbindungen sehen
    for name in ("app.services.fenix_bridge", "app.services.bridge_autoconnect",
                 "app.services.wasm_interface_service", "app.services.mcdu_fenix_bridge",
                 "app.services.fcu_fenix_bridge", "app.services.pcb_manager",
                 # 2026-07-13: winwing_hid_device.py loggt seit heute die
                 # HID-Interface-Diagnose (Kandidaten/gewaehltes Interface/
                 # Backend/Report-Groessen) fuer das MCDU-Logo-Problem --
                 # ohne diesen Eintrag wird das per Root-Level (WARNING)
                 # verschluckt und landet nie in bridge_run.log.
                 "app.services.winwing_hid_device"):
        logging.getLogger(name).setLevel(logging.INFO)
    _mark("logging.ready")
    
    # Exception handling: in Datei UND auf Konsole schreiben (Duplikate drosseln)
    _last_exc_key: tuple[type, str] | None = None
    _last_exc_at = 0.0

    def my_excepthook(type, value, tback):
        nonlocal _last_exc_key, _last_exc_at
        key = (type, str(value))
        now = time.monotonic()
        if key == _last_exc_key and (now - _last_exc_at) < 8.0:
            return
        _last_exc_key = key
        _last_exc_at = now
        msg = "".join(traceback.format_exception(type, value, tback))
        print("Kritischer Fehler:", msg)
        try:
            with _LOG_WRITE_LOCK, open(_MAIN_EVENTS_LOG, "a", encoding="utf-8") as f:
                f.write(f"\n=== PYTHON EXCEPTION {datetime.datetime.now()} ===\n{msg}\n")
        except Exception:
            pass
    sys.excepthook = my_excepthook
    
    # Qt-Nachrichten (inkl. qWarning/qCritical/qFatal) abfangen
    try:
        from PySide6.QtCore import qInstallMessageHandler
        def qt_msg_handler(mode, context, message):
            try:
                with _LOG_WRITE_LOCK, open(_MAIN_EVENTS_LOG, "a", encoding="utf-8") as f:
                    f.write(f"[QT-{mode}] {datetime.datetime.now()}: {message}\n")
            except Exception:
                pass
            if "error" in str(mode).lower() or "fatal" in str(mode).lower():
                print(f"[QT] {message}")
        qInstallMessageHandler(qt_msg_handler)
    except Exception:
        pass
    
    # HiDPI sofort setzen (schnell, kein Overhead)
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    _mark("qt.hidpi.ready")
    
    # App erzeugen: MAX SPEED
    app = QApplication(sys.argv)
    _mark("qapplication.created")
    app.setQuitOnLastWindowClosed(True)
    app.setApplicationName("SkyPanel")
    app.setOrganizationName("SkyTycoon")

    from app.services.serial_diag import ensure_serial_diag_hub

    ensure_serial_diag_hub()
    _mark("serial_diag.ready")

    # Import-Warmup GEGEN Absturz "Windows fatal exception: access violation"
    # in shibokensupport/signature/loader.py (feature_imported):
    # Bridge/WASM/MCDU/EFB starten gleich mehrere Hintergrund-Threads, die
    # viele app.services-Module + wasm_interface.py erst beim ersten
    # tatsaechlichen Gebrauch lazy importieren. Importiert ein Hintergrund-
    # Thread ein Modul zum allerersten Mal, WAEHREND der Haupt-Thread noch
    # Qt-Klassen fuer das MainWindow aufbaut, kann PySide6s Feature-Import-
    # Hook von zwei Threads gleichzeitig ausgeloest werden -- das ist NICHT
    # threadsicher und liess main.py bisher lautlos (ohne Python-Traceback)
    # abstuerzen. Fix: alle diese Module hier einmalig auf dem Haupt-Thread
    # importieren, BEVOR das MainWindow (und damit irgendein Hintergrund-
    # Thread) ueberhaupt existiert.
    try:
        from app.services.module_warmup import (
            install_global_import_lock,
            install_shiboken_feature_import_lock,
            warm_up_background_import_modules,
        )

        # Zusaetzliche Absicherung NEBEN dem gezielten Warmup unten: serialisiert
        # ALLE künftigen Importe im Prozess, falls doch mal ein Hintergrund-Thread
        # etwas zum allerersten Mal importiert, das der Warmup nicht kennt (siehe
        # module_warmup.py für Details zum "access violation"-Absturzmuster).
        install_global_import_lock()
        warm_up_background_import_modules()
        # MUSS NACH warm_up_background_import_modules() laufen, da dort bereits
        # PySide6-abhaengige app.services-Module importiert werden und damit
        # shibokensupport.feature/loader in sys.modules existieren. Deckt den
        # Crash-Pfad ab, den install_global_import_lock() NICHT abdeckt (siehe
        # Docstring von install_shiboken_feature_import_lock()).
        install_shiboken_feature_import_lock()
    except Exception as exc:
        _mark(f"module_warmup.error: {exc!r}")
    _mark("module_warmup.ready")

    # WASM-Client NICHT im Main-Startup erzwingen.
    # Er wird kontrolliert/lazy aus den Services heraus gestartet.
    _mark("wasm.bootstrap.skipped")
    # Wichtig: Qt Style nicht setzen (erzeugt Overhead)
    
    # Import & UI SOFORT laden, keine Verzögerungen!
    try:
        from app.ui.main_window import MainWindow
        _mark("mainwindow.imported")

        window = MainWindow(app_mode="full", delayed_init=True)
        _mark("mainwindow.created")
        window.show()
        _mark("mainwindow.shown")
        # SAFE STARTUP MODE:
        # Kein Full-Autostart der Background-Services beim Öffnen.
        # Nur leichte Initialisierung + Portscan, um Startup-Crashes zu vermeiden.
        from PySide6.QtCore import QTimer

        # Navigation sofort freischalten (kein Warten).
        if hasattr(window, "_unlock_navigation_immediately"):
            try:
                window._unlock_navigation_immediately()  # type: ignore[attr-defined]
            except Exception:
                pass

        # Startup im Hintergrund starten (blockiert nicht die UI).
        def _background_startup() -> None:
            try:
                if hasattr(window, "_ensure_services_initialized"):
                    window._ensure_services_initialized()  # type: ignore[attr-defined]
                if hasattr(window, "_start_services_in_background"):
                    window._start_services_in_background()  # type: ignore[attr-defined]
            except Exception as e:
                print(f"Background-Startup Fehler: {e}")
                _mark(f"background_startup.error: {e!r}")

        QTimer.singleShot(100, _background_startup)
        
    except Exception as e:
        print(f"Fehler bei Initialisierung: {e}")
        _mark(f"init.exception: {e!r}")
        _release_single_instance_lock(lock_file)
        raise
    
    # Event Loop sofort starten
    _mark("eventloop.enter")
    rc = 0
    try:
        rc = app.exec()
        _mark(f"eventloop.exit rc={rc}")
    finally:
        _release_single_instance_lock(lock_file)
    # Sauberer Exit: kein erzwungenes os._exit(), damit Qt-Threads regulär
    # auslaufen können und die App nicht wie ein Crash wirkt.
    _mark("process.clean-exit")
    return int(rc)

if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()
    try:
        sys.exit(main())
    except Exception as e:
        print(f"App abgestürzt: {e}")
        raise