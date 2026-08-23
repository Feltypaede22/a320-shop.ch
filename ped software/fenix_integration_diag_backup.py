"""Fenix Integration Diag - Separate Main runtime."""
from __future__ import annotations

import datetime
import faulthandler
import os
import sys
import time
import traceback

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    except Exception:
        pass

try:
    _crash_fd = open("crash_integration_last.log", "a", encoding="utf-8")
    _crash_fd.write(f"\n=== APP START {datetime.datetime.now()} ===\n")
    _crash_fd.flush()
    faulthandler.enable(file=_crash_fd)
except Exception:
    faulthandler.enable()


def debug_log(*args, **kwargs):
    pass


_BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# Cache-Aufräumen laeuft NICHT mehr automatisch bei jedem Start (siehe
# main.py) -- die Logik liegt jetzt zentral in app.services.cache_cleanup
# und wird nur noch manuell über Einstellungen → Allgemein → "Alten Cache
# jetzt löschen" ausgeloest (main.py und main_integration_diag.py teilen
# sich dieselbe Cache-Erkennung, statt sie zweimal zu pflegen).


def main() -> int:
    lock_file = None

    def _acquire_named_lock(filename: str):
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
            with open("crash_integration_last.log", "a", encoding="utf-8") as f:
                f.write(f"[MAIN] {datetime.datetime.now()}: {stage}\n")
        except Exception:
            pass

    _mark("main.enter")
    lock_file = _acquire_named_lock("skypanel_integration.lock")
    if lock_file is False:
        _mark("main.locked.already_running")
        print("Fenix Integration Main laeuft bereits. Zweiten Start abgebrochen.")
        return 0
    if _is_other_instance_running("skypanel.lock"):
        _mark("skypanel.locked.already_running")
        print("SkyPanel laeuft bereits. Integration Main bitte erst starten, wenn SkyPanel beendet ist.")
        _release_single_instance_lock(lock_file)
        return 0

    import logging.handlers

    def _configure_logging() -> str:
        fmt = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
        handlers: list[logging.Handler] = [logging.StreamHandler(sys.stdout)]
        selected = ""

        candidates = [
            "bridge_integration_run.log",
            f"bridge_integration_run_{os.getpid()}.log",
            os.path.join(
                "logs",
                f"bridge_integration_run_{datetime.datetime.now():%Y%m%d_%H%M%S}.log",
            ),
        ]
        fallback_paths = [
            os.path.join(
                os.environ.get("TEMP", r"C:\Temp"),
                f"bridge_integration_run_{os.getpid()}.log",
            ),
            os.path.join(
                os.path.expanduser("~"),
                "Desktop",
                f"bridge_integration_run_{os.getpid()}.log",
            ),
        ]
        for path in candidates + fallback_paths:
            try:
                parent = os.path.dirname(path)
                if parent:
                    os.makedirs(parent, exist_ok=True)
                with open(path, "a", encoding="utf-8"):
                    pass
                # RotatingFileHandler statt normalem FileHandler -- gleiche
                # Begründung wie main.py: unbegrenztes Append-Logging führt
                # über viele Sitzungen zu riesigen, unlesbaren Log-Dateien.
                # WICHTIG: "import logging.handlers" NICHT hier lokal in dieser
                # verschachtelten Funktion -- ein lokaler "import x.y"-Statement
                # macht den Namen "logging" fuer die GESAMTE Funktion lokal
                # (Python bindet ihn ab dem ersten Vorkommen im Funktionskoerper),
                # wodurch der Zugriff auf "logging.Handler"/"logging.StreamHandler"
                # weiter oben in dieser Funktion (vor dem Erreichen dieser Zeile)
                # mit "UnboundLocalError: cannot access local variable 'logging'"
                # abstuerzte. Der Import steht jetzt stattdessen bereits oben in
                # main() (vor der Definition von _configure_logging()), sodass
                # diese verschachtelte Funktion "logging" korrekt per Closure aus
                # dem umschliessenden Scope sieht.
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
            logging.basicConfig(
                level=logging.WARNING,
                format=fmt,
                handlers=[logging.StreamHandler(sys.stdout)],
                force=True,
            )
        return selected

    _log_path = _configure_logging()
    if not _log_path:
        print("WARN: Logdatei gesperrt, laufe nur mit Konsolen-Logging.")
    _mark("logging.ready")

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
            with open("crash_integration_last.log", "a", encoding="utf-8") as f:
                f.write(f"\n=== PYTHON EXCEPTION {datetime.datetime.now()} ===\n{msg}\n")
        except Exception:
            pass

    sys.excepthook = my_excepthook

    try:
        from PySide6.QtCore import qInstallMessageHandler

        def qt_msg_handler(mode, context, message):
            try:
                with open("crash_integration_last.log", "a", encoding="utf-8") as f:
                    f.write(f"[QT-{mode}] {datetime.datetime.now()}: {message}\n")
            except Exception:
                pass
            if "error" in str(mode).lower() or "fatal" in str(mode).lower():
                print(f"[QT] {message}")

        qInstallMessageHandler(qt_msg_handler)
    except Exception:
        pass

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    _mark("qt.hidpi.ready")

    app = QApplication(sys.argv)
    _mark("qapplication.created")
    app.setQuitOnLastWindowClosed(True)
    app.setApplicationName("Fenix Integration Diag")
    app.setOrganizationName("SkyTycoon")

    from app.services.serial_diag import ensure_serial_diag_hub

    ensure_serial_diag_hub()
    _mark("serial_diag.ready")

    # Siehe main.py: warmt Module vor, die Hintergrund-Threads sonst lazy
    # importieren wuerden -- verhindert den "shiboken feature_imported"
    # Access-Violation-Crash bei parallelem Erst-Import waehrend des
    # UI-Aufbaus.
    try:
        from app.services.module_warmup import (
            install_global_import_lock,
            warm_up_background_import_modules,
        )

        install_global_import_lock()
        warm_up_background_import_modules()
    except Exception as exc:
        _mark(f"module_warmup.error: {exc!r}")
    _mark("module_warmup.ready")
    _mark("wasm.bootstrap.skipped")

    try:
        from app.ui.integration_main_window import IntegrationMainWindow

        _mark("mainwindow.imported")
        window = IntegrationMainWindow()
        _mark("mainwindow.created")
        window.show()
        _mark("mainwindow.shown")

    except Exception as e:
        print(f"Fehler bei Initialisierung: {e}")
        _mark(f"init.exception: {e!r}")
        _release_single_instance_lock(lock_file)
        raise

    _mark("eventloop.enter")
    rc = 0
    try:
        rc = app.exec()
        _mark(f"eventloop.exit rc={rc}")
    finally:
        _release_single_instance_lock(lock_file)

    _mark("process.clean-exit")
    return int(rc)


if __name__ == "__main__":
    import multiprocessing

    multiprocessing.freeze_support()
    try:
        sys.exit(main())
    except Exception as e:
        print(f"Integration Main abgestürzt: {e}")
        raise
