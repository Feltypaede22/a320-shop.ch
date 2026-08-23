#!/usr/bin/env python3
"""Nacht-Job: Backup, Reminder, Review-Mails, Admin-Digest."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from automation import run_night_jobs  # noqa: E402


def _notify(order_id: int, kind: str):
    from app import notify_customer

    return notify_customer(order_id, kind)


def main() -> int:
    result = run_night_jobs(_notify)
    print("backup", result.get("backup"))
    print("reminders", result.get("reminders"))
    print("reviews", result.get("reviews"))
    print("admin_mail", result.get("admin_mail"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
