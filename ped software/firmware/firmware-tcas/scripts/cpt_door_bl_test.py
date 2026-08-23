"""Wrapper — BL-Test liegt im Projektroot unter scripts/."""
from __future__ import annotations

import runpy
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
runpy.run_path(str(_ROOT / "scripts" / "cpt_door_bl_test.py"), run_name="__main__")
