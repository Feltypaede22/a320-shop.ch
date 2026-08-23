# -*- coding: utf-8 -*-
"""Prüft angeschlossene Panels auf doppelte Firmware / SN / Rolle."""
from __future__ import annotations

import sys
from collections import defaultdict

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, ".")

from app.services.serial_devices import (
    invalidate_comports_cache,
    list_serial_ports,
    probe_panel_identity,
)

KNOWN_SN_ROLE = {
    "RMP-AEF5F5F2": "rmp",
    "RMP-4D96C9CF": "rmp_fo",
    "ACP-C063046E": "acp",
    "ACP-57CBBDB4": "acp_fo",
    "DOOR-42003E52": "cpt_door",
}


def role_from_panel(panel: str) -> str | None:
    p = (panel or "").strip().upper().replace(" ", "")
    if p in {"RMP", "RMPCPT", "RMP1"}:
        return "rmp"
    if p in {"RMP-FO", "RMPFO", "RMP2"}:
        return "rmp_fo"
    if "ACP" in p and "FO" in p:
        return "acp_fo"
    if "ACP" in p:
        return "acp"
    if "DOOR" in p:
        return "cpt_door"
    return None


def expect_role(panel: str, sn: str) -> str | None:
    sn_u = (sn or "").strip().upper()
    if sn_u in KNOWN_SN_ROLE:
        return KNOWN_SN_ROLE[sn_u]
    return role_from_panel(panel)


def main() -> int:
    invalidate_comports_cache()
    devices = list(list_serial_ports())
    rows: list[dict] = []

    print("=== Angeschlossene Panels ===")
    for d in devices:
        if d.controller not in {"pro_micro", "generic"}:
            continue
        port = d.port
        err = ""
        try:
            ident = probe_panel_identity(port, timeout=2.0)
        except Exception as exc:
            ident = None
            err = str(exc)
        panel = (ident.panel if ident else "") or ""
        sn = (ident.hardware_sn if ident else "") or ""
        fw = (ident.firmware_version if ident else "") or ""
        usb = (d.usb_serial or "").strip()
        role = expect_role(panel, sn)
        rows.append(
            {
                "port": port,
                "panel": panel,
                "sn": sn,
                "fw": fw,
                "usb": usb,
                "role": role,
                "ok": bool(panel),
                "err": err,
            }
        )
        print(
            f"{port:6}  {panel or '(keine IDENT)':22}  "
            f"SN={sn or '-':16}  FW={fw or '-':8}  "
            f"Rolle={role or '?'}  usb={usb or '-'}"
        )
        if err:
            print(f"       ERR: {err}")

    issues: list[str] = []
    by_sn: dict[str, list] = defaultdict(list)
    by_role: dict[str, list] = defaultdict(list)
    by_usb: dict[str, list] = defaultdict(list)

    for r in rows:
        if r["sn"]:
            by_sn[r["sn"].strip().upper()].append(r)
        if r["role"]:
            by_role[r["role"]].append(r)
        if r["usb"]:
            by_usb[r["usb"].strip().upper()].append(r)

        sn_role = KNOWN_SN_ROLE.get((r["sn"] or "").upper())
        panel_role = role_from_panel(r["panel"])
        if sn_role and panel_role and sn_role != panel_role:
            issues.append(
                f"MISMATCH {r['port']}: Panel={r['panel']!r} "
                f"passt nicht zu SN={r['sn']!r} (SN → {sn_role}, Panel → {panel_role})"
            )

    for sn, group in by_sn.items():
        if len(group) > 1:
            issues.append(
                f"DUP SN {sn}: Ports {[x['port'] for x in group]} "
                f"panels {[x['panel'] for x in group]}"
            )
    for role, group in by_role.items():
        if len(group) > 1:
            issues.append(
                f"DUP ROLLE/FIRMWARE {role}: Ports {[x['port'] for x in group]} "
                f"SNs {[x['sn'] for x in group]} panels {[x['panel'] for x in group]}"
            )
    for usb, group in by_usb.items():
        if len(group) > 1:
            issues.append(
                f"DUP USB-PATH {usb}: Ports {[x['port'] for x in group]}"
            )

    no_ident = [r["port"] for r in rows if not r["ok"]]
    if no_ident:
        issues.append(f"KEINE IDENT: {no_ident}")

    print()
    print("=== Prüfung doppelte Firmware ===")
    if not issues:
        print("OK — keine doppelten Firmwares, SNs oder Rollen.")
    else:
        for item in issues:
            print(f"PROBLEM: {item}")

    print(
        f"\nGesamt: {len(rows)} Panels, "
        f"mit IDENT: {sum(1 for r in rows if r['ok'])}"
    )
    return 1 if issues else 0


if __name__ == "__main__":
    raise SystemExit(main())
