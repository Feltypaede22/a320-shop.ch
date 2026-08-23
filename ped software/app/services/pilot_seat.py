"""Anzeige Pilot-Seite (Captain / First Officer) in Fenix Connect."""

from __future__ import annotations


def format_pilot_seat_display(
    pilot_seat: str = "",
    seat_label: str = "",
) -> str:
    label = (seat_label or "").strip()
    if label:
        return label
    seat = (pilot_seat or "").strip().upper()
    if seat == "CPT":
        return "Captain"
    if seat == "FO":
        return "First Officer"
    if seat:
        return seat
    return ""


def winwing_mode_seat_display(device_mode: str) -> str:
    mode = (device_mode or "").strip().upper()
    if mode in {"CAPTAIN", "CPT", "CAPT"}:
        return "Captain"
    if mode in {"CO-PILOT", "COPILOT", "FO", "FIRST OFFICER"}:
        return "First Officer"
    if mode:
        return device_mode.strip()
    return ""
