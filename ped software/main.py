"""Kompatibilitaets-Einstieg — bitte skypanel.py verwenden."""
from __future__ import annotations

import multiprocessing
import sys

from skypanel import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    try:
        sys.exit(main())
    except Exception as e:
        print(f"App abgestuerzt: {e}")
        raise
