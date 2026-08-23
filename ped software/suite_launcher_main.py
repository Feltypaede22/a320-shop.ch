"""Suite Launcher — schlichte PySide6 Main mit Start/Beenden (Dark Mode).

Erkennt MSFS und startet danach Active Sky, FS Live Chatter, Crew Announcement,
Panel Hub, IVAO und vATIS im 3-Sekunden-Takt. „Beenden“ schließt die Suite wieder.
"""
from __future__ import annotations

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


def main() -> int:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QMessageBox

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )

    app = QApplication(sys.argv)
    app.setApplicationName("Suite Launcher")
    app.setOrganizationName("SkyTycoon")

    from suite_launcher.theme import apply_dark_theme

    apply_dark_theme(app)

    from suite_launcher.manager import SuiteManager
    from suite_launcher.window import SuiteLauncherWindow

    manager = SuiteManager()
    window = SuiteLauncherWindow(manager)
    window.show()
    window.raise_()
    window.activateWindow()
    return int(app.exec())


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        msg = f"Suite Launcher Absturz: {exc}\n\n{traceback.format_exc()}"
        print(msg)
        try:
            with open(
                os.path.join(_BASE_DIR, "suite_launcher_crash.log"),
                "a",
                encoding="utf-8",
            ) as f:
                f.write(msg + "\n")
        except Exception:
            pass
        try:
            from PySide6.QtWidgets import QApplication, QMessageBox

            app = QApplication.instance() or QApplication(sys.argv)
            QMessageBox.critical(None, "Suite Launcher", msg)
        except Exception:
            pass
        raise
