"""Capture Firmware Updater screenshots for docs and shop (DE + EN)."""
from __future__ import annotations

import os
import sys
from pathlib import Path

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT.parent / "firmware" / "docs" / "images"
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    from app.i18n.translator import Translator
    from app.services.settings_manager import SettingsManager
    from app.ui.firmware_update_window import FirmwareUpdateWindow

    app = QApplication(sys.argv)
    settings = SettingsManager()
    translator = Translator.instance()

    window = FirmwareUpdateWindow()
    window.show()
    window.raise_()
    window.activateWindow()

    def grab(name: str) -> None:
        app.processEvents()
        pix = window.grab()
        dest = OUT / name
        pix.save(str(dest))
        print("Saved", dest)

    def capture_de() -> None:
        translator.set_language("de")
        settings.set_language("de")
        window.retranslate_ui()
        window._tabs.setCurrentIndex(1)
        app.processEvents()
        QTimer.singleShot(800, lambda: (_grab_and_flash_de_step1()))

    def _grab_and_flash_de_step1() -> None:
        grab("01_updates_de.png")
        window._tabs.setCurrentIndex(0)
        app.processEvents()
        QTimer.singleShot(600, lambda: grab("02_flash_de.png"))

    def capture_en() -> None:
        translator.set_language("en")
        settings.set_language("en")
        window.retranslate_ui()
        window._tabs.setCurrentIndex(1)
        app.processEvents()
        QTimer.singleShot(800, lambda: (_grab_en_step1()))

    def _grab_en_step1() -> None:
        grab("03_updates_en.png")
        window._tabs.setCurrentIndex(0)
        app.processEvents()
        QTimer.singleShot(600, lambda: (_grab_en_step2()))

    def _grab_en_step2() -> None:
        grab("04_flash_en.png")
        grab("05_app_overview_en.png")
        QTimer.singleShot(300, app.quit)

    translator.set_language("de")
    settings.set_language("de")
    window.retranslate_ui()
    QTimer.singleShot(1200, capture_de)
    QTimer.singleShot(3500, capture_en)

    app.exec()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
