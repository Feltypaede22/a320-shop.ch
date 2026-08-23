"""Panel-Agent auf Hardware-PC — verbindet RMP/ACP usw. mit Sim-PC."""
from __future__ import annotations

import sys

from app.ui.agent_window import run_agent_app


def main() -> int:
    return run_agent_app()


if __name__ == "__main__":
    raise SystemExit(main())
