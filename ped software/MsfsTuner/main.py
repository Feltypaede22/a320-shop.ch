"""
MSFS Tuner – standalone PySide6 app.

Detects PC hardware and can apply MSFS UserCfg.opt presets.
This project is completely independent from CrewAnsagen.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Allow `python main.py` from this folder
ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication

from ui.main_window import MainWindow


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("MSFS Tuner")
    app.setOrganizationName("MSFSTuner")
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
