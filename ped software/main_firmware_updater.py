"""SkyPanel Firmware Updater — separate Main runtime (wie main_integration_diag)."""
from __future__ import annotations

import datetime
import faulthandler
import logging
import logging.handlers
import os
import sys
import time
import traceback

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from app.runtime_paths import configure_stdio_utf8, data_file, open_append_log, writable_app_dir

configure_stdio_utf8()

_CRASH_LOG = data_file("FirmwareUpdater", "crash_firmware_updater.log")

try:
    _crash_fd = open_append_log(_CRASH_LOG)
    _crash_fd.write(f"\n=== APP START {datetime.datetime.now()} ===\n")
    _crash_fd.flush()
    faulthandler.enable(file=_crash_fd)
except Exception:
    faulthandler.enable()


def debug_log(*args, **kwargs):
    pass


_BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def _default_firmware_repo_path() -> str:
    candidates = [
        os.path.join(_BASE_DIR, "firmware", "firmware-repo"),
        os.path.abspath(os.path.join(_BASE_DIR, "..", "firmware")),
    ]
    for cand in candidates:
        if os.path.isdir(os.path.join(cand, "panels")):
            return os.path.abspath(cand)
        if os.path.isdir(os.path.join(cand, "firmware", "panels")):
            return os.path.abspath(cand)
    return os.path.abspath(os.path.join(_BASE_DIR, "..", "firmware"))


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

    def _mark(stage: str) -> None:
        try:
            with open(_CRASH_LOG, "a", encoding="utf-8") as f:
                f.write(f"[MAIN] {datetime.datetime.now()}: {stage}\n")
        except Exception:
            pass

    _mark("main.enter")
    os.chdir(_BASE_DIR)

    from app.i18n.translator import Translator
    from app.services.settings_manager import SettingsManager

    settings = SettingsManager()
    translator = Translator.instance()
    translator.set_language(settings.language)

    lock_file = _acquire_named_lock(str(data_file("FirmwareUpdater", "skypanel_firmware_main.lock")))
    if lock_file is False:
        _mark("main.locked.already_running")
        from app.i18n.translator import tr

        print(tr("fw_updater.error.already_running"))
        return 0

    def _configure_logging() -> str:
        from app.i18n.translator import tr

        fmt = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
        handlers: list[logging.Handler] = []
        if sys.stdout is not None:
            handlers.append(logging.StreamHandler(sys.stdout))
        selected = ""
        log_dir = writable_app_dir("FirmwareUpdater") / "logs"

        candidates = [
            str(log_dir / "bridge_firmware_updater_run.log"),
            str(log_dir / f"bridge_firmware_updater_run_{os.getpid()}.log"),
            os.path.join(
                "logs",
                f"bridge_firmware_updater_run_{datetime.datetime.now():%Y%m%d_%H%M%S}.log",
            ),
        ]
        fallback_paths = [
            os.path.join(
                os.environ.get("TEMP", r"C:\Temp"),
                f"bridge_firmware_updater_run_{os.getpid()}.log",
            ),
            os.path.join(
                os.path.expanduser("~"),
                "Desktop",
                f"bridge_firmware_updater_run_{os.getpid()}.log",
            ),
        ]
        for path in candidates + fallback_paths:
            try:
                parent = os.path.dirname(path)
                if parent:
                    os.makedirs(parent, exist_ok=True)
                with open(path, "a", encoding="utf-8"):
                    pass
                file_handler = logging.handlers.RotatingFileHandler(
                    path,
                    mode="a",
                    encoding="utf-8",
                    maxBytes=20 * 1024 * 1024,
                    backupCount=5,
                )
                handlers.append(file_handler)
                selected = path
                print(tr("fw_updater.log.path", path=selected))
                break
            except (PermissionError, OSError) as exc:
                print(tr("fw_updater.log.write_failed", path=path, error=exc))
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
        from app.i18n.translator import tr

        print(tr("fw_updater.log.console_only"))
    _mark("logging.ready")

    _last_exc_key: tuple[type, str] | None = None
    _last_exc_at = 0.0

    def my_excepthook(type_, value, tback):
        nonlocal _last_exc_key, _last_exc_at
        key = (type_, str(value))
        now = time.monotonic()
        if key == _last_exc_key and (now - _last_exc_at) < 8.0:
            return
        _last_exc_key = key
        _last_exc_at = now
        msg = "".join(traceback.format_exception(type_, value, tback))
        from app.i18n.translator import tr

        print(tr("fw_updater.error.critical", message=msg))
        try:
            with open(_CRASH_LOG, "a", encoding="utf-8") as f:
                f.write(f"\n=== PYTHON EXCEPTION {datetime.datetime.now()} ===\n{msg}\n")
        except Exception:
            pass

    sys.excepthook = my_excepthook

    try:
        from PySide6.QtCore import qInstallMessageHandler

        def qt_msg_handler(mode, context, message):
            try:
                with open(_CRASH_LOG, "a", encoding="utf-8") as f:
                    f.write(f"[QT-{mode}] {datetime.datetime.now()}: {message}\n")
            except Exception:
                pass
            if sys.stderr and ("error" in str(mode).lower() or "fatal" in str(mode).lower()):
                print(f"[QT] {message}")

        qInstallMessageHandler(qt_msg_handler)
    except Exception:
        pass

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    _mark("qt.hidpi.ready")

    os.environ["FCP_ALLOW_FOREIGN_FIRMWARE"] = "1"
    settings.set_allow_foreign_firmware(True)

    app = QApplication(sys.argv)
    _mark("qapplication.created")
    app.setQuitOnLastWindowClosed(True)
    from app.i18n.translator import tr

    app.setApplicationName(tr("fw_updater.title"))
    app.setOrganizationName("SkyTycoon")

    from app.services.serial_diag import ensure_serial_diag_hub

    ensure_serial_diag_hub()
    _mark("serial_diag.ready")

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

    try:
        from app.ui.firmware_update_window import FirmwareUpdateWindow

        _mark("mainwindow.imported")
        window = FirmwareUpdateWindow()
        _mark("mainwindow.created")
        window.show()
        _mark("mainwindow.shown")

    except Exception as e:
        from app.i18n.translator import tr

        print(tr("fw_updater.error.init", error=e))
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
        from app.i18n.translator import tr

        print(tr("fw_updater.error.crash", error=e))
        raise
