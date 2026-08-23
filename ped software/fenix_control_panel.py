import argparse
import logging
import os
import signal
import sys

from PySide6.QtWidgets import QApplication, QMessageBox

from app.services.app_runtime import (
    APP_NAME,
    APP_ORGANIZATION,
    build_version_text,
    ensure_single_instance,
    parse_cli_args,
    setup_logging,
)
from app.services.app_runtime import debug_event
from app.i18n.translator import Translator
from app.services.settings_manager import SettingsManager
from app.services.wasm_interface_service import (
    bootstrap_wasm_interface,
    shutdown_wasm_interface,
)
from app.ui.main_window import MainWindow


def _print_terminal_crash_dialog(title: str, exc_type: str, message: str, traceback_text: str) -> None:
    """Zeigt Absturzinfos nur im Terminal an, ohne zusätzliche GUI-Dialoge."""
    try:
        from app.services.app_runtime import log_file_path

        log_path = str(log_file_path())
    except Exception:
        log_path = "logs/fenix_control_panel.log"

    lines = [
        "",
        "=" * 78,
        f" {title}",
        "-" * 78,
        f" Typ: {exc_type or 'Unbekannt'}",
        f" Meldung: {message or '-'}",
        f" Log: {log_path}",
    ]
    if traceback_text:
        lines.extend(
            [
                "-" * 78,
                traceback_text.rstrip(),
            ]
        )
    lines.extend(
        [
            "=" * 78,
            "",
        ]
    )
    try:
        sys.stderr.write("\n".join(lines))
        sys.stderr.flush()
    except Exception:
        pass


def main(argv: list[str] | None = None, on_quit=None) -> int:
    import traceback

    cli_argv = list(argv) if argv is not None else None
    qt_argv = [sys.argv[0], *(cli_argv or [])]
    args = parse_cli_args(cli_argv)
    app_mode = str(getattr(args, "mode", "full") or "full").strip().lower()
    if app_mode == "flash":
        args.no_wasm = True
    if args.version:
        print(build_version_text())
        return 0

    setup_logging(verbose=args.verbose)
    try:
        import faulthandler

        from app.services.app_runtime import log_file_path

        fh = log_file_path().open("a", encoding="utf-8", errors="replace")
        faulthandler.enable(file=fh, all_threads=True)
    except Exception:
        pass
    if getattr(args, "allow_foreign_firmware", False):
        os.environ["FCP_ALLOW_FOREIGN_FIRMWARE"] = "1"
    if app_mode in {"flash", "sim"}:
        os.environ["FCP_APP_MODE"] = app_mode
    debug_event(
        "app.start",
        argv=list(qt_argv),
        verbose=bool(args.verbose),
        allow_foreign_firmware=bool(getattr(args, "allow_foreign_firmware", False)),
        app_mode=app_mode,
    )

    def _log_unhandled(exc_type, exc, tb) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc, tb)
            return
        
        # KRITISCH: Exception-Details sofort ausgeben
        tb_text = "".join(traceback.format_exception(exc_type, exc, tb))
        print(f"\n{'='*78}", file=sys.stderr)
        print(f"KRITISCHER ABSTURZ", file=sys.stderr)
        print(f"{'='*78}", file=sys.stderr)
        print(f"Typ: {getattr(exc_type, '__name__', str(exc_type))}", file=sys.stderr)
        print(f"Meldung: {exc}", file=sys.stderr)
        print(f"{'-'*78}", file=sys.stderr)
        print(tb_text, file=sys.stderr)
        print(f"{'='*78}\n", file=sys.stderr)
        sys.stderr.flush()
        
        # Auch ins normale Logging
        logging.getLogger(__name__).critical(
            "KRITISCHER ABSTURZ:\n%s", tb_text
        )
        
        # Original Exception-Handler aufrufen
        sys.__excepthook__(exc_type, exc, tb)

    sys.excepthook = _log_unhandled

    try:
        def _signal_handler(signum, _frame) -> None:
            debug_event("app.signal", signum=int(signum))

        for sig_name in ("SIGINT", "SIGTERM", "SIGBREAK"):
            sig = getattr(signal, sig_name, None)
            if sig is not None:
                signal.signal(sig, _signal_handler)
    except Exception:
        pass

    try:
        import threading

        def _thread_hook(args) -> None:
            tb_text = "".join(
                traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)
            )
            debug_event(
                "app.thread_exception",
                thread_name=getattr(args.thread, "name", ""),
                exc_type=getattr(args.exc_type, "__name__", str(args.exc_type)),
                message=str(args.exc_value),
                traceback=tb_text,
            )
            logging.getLogger(__name__).error(
                "Thread-Fehler in %s:\n%s",
                getattr(args.thread, "name", ""),
                tb_text,
            )
            _print_terminal_crash_dialog(
                f"ABSTURZ IM HINTERGRUND-THREAD {getattr(args.thread, 'name', '')}".strip(),
                getattr(args.exc_type, "__name__", str(args.exc_type)),
                str(args.exc_value),
                tb_text,
            )

        threading.excepthook = _thread_hook
    except Exception:
        pass

    try:
        from PySide6.QtCore import QtMsgType, qInstallMessageHandler

        def _qt_handler(msg_type, context, message) -> None:
            try:
                kind = {
                    QtMsgType.QtDebugMsg: "debug",
                    QtMsgType.QtInfoMsg: "info",
                    QtMsgType.QtWarningMsg: "warning",
                    QtMsgType.QtCriticalMsg: "critical",
                    QtMsgType.QtFatalMsg: "fatal",
                }.get(msg_type, "unknown")
                debug_event(
                    "qt.message",
                    kind=kind,
                    message=str(message),
                    file=getattr(context, "file", "") or "",
                    line=int(getattr(context, "line", 0) or 0),
                    function=getattr(context, "function", "") or "",
                )
            except Exception:
                return

        qInstallMessageHandler(_qt_handler)
    except Exception:
        pass

    settings = SettingsManager()
    if getattr(args, "allow_foreign_firmware", False):
        settings.set_allow_foreign_firmware(True)

    translator = Translator.instance()
    translator.set_language(settings.language)

    app = QApplication(qt_argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(APP_ORGANIZATION)
    debug_event("qt.app_created")
    #region debug-point B:window-state-helpers
    def _window_debug_payload(widget) -> dict[str, object]:
        if widget is None:
            return {
                "type": "",
                "name": "",
                "title": "",
                "visible": False,
            }
        title = ""
        try:
            title = widget.windowTitle()
        except Exception:
            try:
                title = widget.title()
            except Exception:
                title = ""
        return {
            "type": type(widget).__name__,
            "name": widget.objectName() if hasattr(widget, "objectName") else "",
            "title": title,
            "visible": bool(widget.isVisible()) if hasattr(widget, "isVisible") else False,
        }
    #endregion
    try:
        import atexit
        import os
        import time

        start_monotonic = time.monotonic()
        debug_event("app.process_info", pid=int(os.getpid()))

        def _on_atexit() -> None:
            try:
                debug_event(
                    "app.atexit",
                    uptime_ms=int((time.monotonic() - start_monotonic) * 1000),
                )
            except Exception:
                return

        atexit.register(_on_atexit)

        def _on_about_to_quit() -> None:
            try:
                debug_event(
                    "qt.about_to_quit",
                    uptime_ms=int((time.monotonic() - start_monotonic) * 1000),
                )
            except Exception:
                return

        app.aboutToQuit.connect(_on_about_to_quit)

        from PySide6.QtCore import QTimer

        heartbeat = {"n": 0}

        def _beat() -> None:
            heartbeat["n"] += 1
            debug_event(
                "app.heartbeat",
                n=int(heartbeat["n"]),
                uptime_ms=int((time.monotonic() - start_monotonic) * 1000),
            )

        timer = QTimer(app)
        timer.setInterval(2000)
        timer.timeout.connect(_beat)
        timer.start()

        gui_watchdog = {
            "last_tick": time.monotonic(),
            "stall_reported": False,
        }

        def _gui_tick() -> None:
            gui_watchdog["last_tick"] = time.monotonic()
            gui_watchdog["stall_reported"] = False

        gui_timer = QTimer(app)
        gui_timer.setInterval(500)
        gui_timer.timeout.connect(_gui_tick)
        gui_timer.start()

        def _watch_gui() -> None:
            while True:
                try:
                    stalled_ms = int((time.monotonic() - gui_watchdog["last_tick"]) * 1000)
                    if stalled_ms >= 4000:
                        if not gui_watchdog["stall_reported"]:
                            gui_watchdog["stall_reported"] = True
                            debug_event("qt.gui_stall", stalled_ms=stalled_ms)
                    time.sleep(1.0)
                except Exception:
                    return

        import threading
        threading.Thread(target=_watch_gui, daemon=True).start()
    except Exception:
        pass

    if not ensure_single_instance(allow_multiple=args.allow_multiple):
        QMessageBox.warning(
            None,
            APP_NAME,
            "Die Anwendung läuft bereits.\n"
            "Nur eine Instanz — sonst COM-Port-Konflikte.",
        )
        return 1

    if not args.no_wasm:
        app.aboutToQuit.connect(shutdown_wasm_interface)
    if on_quit is not None:
        app.aboutToQuit.connect(on_quit)

    debug_event("qt.main_window.create.enter")
    window = MainWindow(app_mode=app_mode)
    debug_event("qt.main_window.create.exit")
    app.aboutToQuit.connect(window.shutdown_panels)
    try:
        #region debug-point B:last-window-closed
        def _on_last_window_closed() -> None:
            debug_event(
                "qt.last_window_closed",
                quit_on_last_window_closed=bool(app.quitOnLastWindowClosed()),
                active_window=_window_debug_payload(app.activeWindow()),
                focus_window=_window_debug_payload(app.focusWindow()),
                top_level_count=len(app.topLevelWidgets()),
                top_levels=[
                    _window_debug_payload(widget)
                    for widget in app.topLevelWidgets()
                ][:8],
            )

        app.lastWindowClosed.connect(_on_last_window_closed)
        #endregion
    except Exception:
        pass
    try:
        #region debug-point B:window-destroyed
        window.destroyed.connect(
            lambda: debug_event(
                "qt.window_destroyed",
                active_window=_window_debug_payload(app.activeWindow()),
                focus_window=_window_debug_payload(app.focusWindow()),
            )
        )
        #endregion
    except Exception:
        pass
    try:
        #region debug-point B:focus-window-changed
        def _on_focus_window_changed(widget) -> None:
            payload = _window_debug_payload(widget)
            if payload["type"] or payload["visible"]:
                debug_event("qt.focus_window_changed", focus_window=payload)

        app.focusWindowChanged.connect(_on_focus_window_changed)
        #endregion
    except Exception:
        pass
    window.show()
    debug_event("qt.window_shown")

    debug_event("qt.exec.enter")
    rc = app.exec()
    debug_event("qt.exec.exit", rc=int(rc))
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
