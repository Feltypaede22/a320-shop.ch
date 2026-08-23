"""Test: Fenix RMP LVARs — SimConnect ohne Fenix-WASM."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.services.rmp_lvars import get_rmp_profile
from app.services.settings_manager import SettingsManager
from app.services.sim_backend.factory import create_rmp_sim_backend


def main() -> int:
    print("=== Fenix RMP LVAR Test ===")
    profile = get_rmp_profile("captain")
    try:
        backend = create_rmp_sim_backend(SettingsManager())
    except Exception as exc:
        print(f"Verbindung fehlgeschlagen: {exc}")
        print()
        print("Voraussetzungen:")
        print("  1. MSFS mit Fenix A320 im Cockpit")
        print("  2. Kein Fenix-WASM nötig — SimConnect reicht")
        return 1

    route = getattr(backend, "lvar_route", getattr(backend, "name", "?"))
    print(f"Backend: {getattr(backend, 'name', '?')}")
    print(f"Route:   {route}")
    print()

    probes = [
        profile.active_lvar,
        profile.standby_lvar,
        profile.power_lvar,
        profile.channels[0].indicator_lvar,
    ]
    values = backend.batch_get_lvars(probes)
    for name in probes:
        key = name if name.startswith("L:") else f"L:{name}"
        value = values.get(key)
        if value is None and key not in values:
            value = backend.get_lvar(key)
        print(f"  {key} = {value if value is not None else '—'}")

    switch = profile.channels[0].switch_lvar
    print()
    print(f"Puls {switch} …")
    ok = backend.set_lvar(switch, 1.0)
    print(f"  -> {'OK' if ok else 'FEHLGESCHLAGEN'}")
    if ok:
        backend.set_lvar(switch, 0.0)

    try:
        backend.disconnect()
    except Exception:
        pass

    any_value = any(v is not None for v in values.values())
    if not any_value:
        print()
        print("Keine LVAR-Werte — Fenix A320 muss im Cockpit geladen sein.")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
