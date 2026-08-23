"""Kompatibilitaets-Einstieg — bitte main_firmware_updater.py verwenden."""
from __future__ import annotations

import multiprocessing
import sys

from main_firmware_updater import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    try:
        sys.exit(main())
    except Exception as e:
        print(f"Firmware Updater abgestuerzt: {e}")
        raise
