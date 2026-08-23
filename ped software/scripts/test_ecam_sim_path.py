"""Test: ECAM LVar an MSFS senden (WASM / FSUIPC / SimConnect)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.services.settings_manager import SettingsManager
from app.services.sim_backend.factory import create_sim_backend


def main() -> int:
    print("=== ECAM Sim-Pfad Test ===")
    try:
        backend = create_sim_backend(SettingsManager())
    except Exception as exc:
        print(f"MSFS nicht erreichbar: {exc}")
        return 1

    name = getattr(backend, "name", "?")
    route = getattr(backend, "lvar_route", "?")
    wasm = getattr(backend, "wasm_lvars_ready", False)
    print(f"Backend: {name}")
    print(f"Route:   {route}")
    print(f"WASM:    {wasm}")

    target = "L:S_ECAM_ENGINE"
    calc = f"1 (>{target})"
    ok = False
    send_calc = getattr(backend, "send_calc_code", None)
    if send_calc is not None:
        ok = bool(send_calc(calc))
    print(f"CalcCode {calc} -> {'OK' if ok else 'FEHLGESCHLAGEN'}")

    if not wasm:
        print()
        print("WICHTIG: WASM nicht geladen — Fenix ECAM-Tasten brauchen:")
        print("  1. scripts/install-msfs-wasm.ps1")
        print("  2. MSFS komplett neu starten")
        print("  3. Fenix A320 laden, dann App starten")
        if not ok:
            print("  Optional: FSUIPC7 starten für CalcCode-Fallback")

    try:
        backend.disconnect()
    except Exception:
        pass
    return 0 if ok or wasm else 2


if __name__ == "__main__":
    raise SystemExit(main())
