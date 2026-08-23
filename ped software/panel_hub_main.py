"""Panel Hub — schlichte PySide6 Main: COM-Panels ↔ WASM Bridge ↔ MSFS."""

from __future__ import annotations

import datetime
import logging
import os
import sys
import traceback

_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if _BASE_DIR not in sys.path:
    sys.path.insert(0, _BASE_DIR)
os.chdir(_BASE_DIR)

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    except Exception:
        pass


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


def _release_lock(fh) -> None:
    if not fh or fh is False:
        return
    if os.name == "nt":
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


def _is_locked(filename: str) -> bool:
    probe = _acquire_named_lock(filename)
    if probe is False:
        return True
    _release_lock(probe)
    return False


def main() -> int:
    lock = _acquire_named_lock("panel_hub.lock")
    if lock is False:
        print("Panel Hub läuft bereits.")
        return 0
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QMessageBox

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    from app.i18n.translator import Translator
    from app.services.settings_manager import SettingsManager

    _hub_settings = SettingsManager()
    Translator.instance().set_language(_hub_settings.language)

    app = QApplication(sys.argv)
    app.setApplicationName("Panel Hub")
    app.setOrganizationName("SkyTycoon")
    app.setQuitOnLastWindowClosed(True)
    # Hell erzwingen — sonst sind Tabellenzeilen unter dunklem Windows-Theme unsichtbar.
    app.setStyle("Fusion")

    # Volle Main / Integration teilen sich die COM-Ports — nicht parallel starten
    for other in ("skypanel.lock", "skypanel_integration.lock"):
        if _is_locked(other):
            msg = (
                f"Andere App läuft noch ({other}).\n\n"
                "Bitte zuerst SkyPanel / Integration schließen,\n"
                "sonst sind die COM-Ports belegt und Panel Hub bleibt leer."
            )
            print(msg)
            QMessageBox.warning(None, "Panel Hub", msg)
            _release_lock(lock)
            return 0

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[logging.StreamHandler(sys.stdout)],
        force=True,
    )
    for name in (
        "app.services.fenix_bridge",
        "app.services.bridge_autoconnect",
        "app.services.wasm_interface_service",
        "app.services.pcb_manager",
        "panel_hub",
    ):
        logging.getLogger(name).setLevel(logging.INFO)

    try:
        from app.services.module_warmup import (
            install_global_import_lock,
            install_shiboken_feature_import_lock,
            warm_up_background_import_modules,
        )

        install_global_import_lock()
        warm_up_background_import_modules()
        install_shiboken_feature_import_lock()
    except Exception as exc:
        print(f"Warmup Hinweis: {exc}")

    from panel_hub.hub import PanelHub
    from panel_hub.window import PanelHubWindow

    def _excepthook(exc_type, exc, tb):
        msg = "".join(traceback.format_exception(exc_type, exc, tb))
        print("Panel Hub Exception:", msg)
        try:
            with open("panel_hub_crash.log", "a", encoding="utf-8") as f:
                f.write(f"\n=== {datetime.datetime.now()} ===\n{msg}\n")
        except Exception:
            pass

    sys.excepthook = _excepthook

    hub = PanelHub(base_dir=_BASE_DIR)
    window = PanelHubWindow(hub)
    window.show()
    try:
        hub.start()
    except Exception as exc:
        print(f"Hub-Start Fehler (App bleibt offen): {exc}")
        traceback.print_exc()

    try:
        return int(app.exec())
    finally:
        try:
            hub.stop()
        except Exception:
            pass
        _release_lock(lock)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"Panel Hub Absturz: {exc}")
        traceback.print_exc()
        try:
            with open("panel_hub_crash.log", "a", encoding="utf-8") as f:
                f.write(f"\n=== {datetime.datetime.now()} ===\n")
                f.write(traceback.format_exc())
        except Exception:
            pass
        raise
