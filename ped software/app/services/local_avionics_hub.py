"""Lokale EFB/PFD/ND-Basis (ohne Web, nur lokale Datenquellen)."""

from __future__ import annotations

from dataclasses import dataclass

try:
    from app.services.backend_simvar_client import BackendSimVarClient
except ModuleNotFoundError:  # Direktstart per Dateipfad (python app/services/...)
    import sys
    from pathlib import Path

    _PROJECT_ROOT = Path(__file__).resolve().parents[2]
    if str(_PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(_PROJECT_ROOT))
    from app.services.backend_simvar_client import BackendSimVarClient


@dataclass(slots=True)
class LocalEfbState:
    airport: str = ""
    gate: str = ""
    runway: str = ""
    gross_weight_kg: float = 0.0
    zfw_kg: float = 0.0
    fuel_kg: float = 0.0


@dataclass(slots=True)
class LocalPfdState:
    altitude_ft: float = 0.0
    ias_kts: float = 0.0
    heading_deg: float = 0.0
    vs_fpm: float = 0.0
    on_ground: bool = True


@dataclass(slots=True)
class LocalNdState:
    heading_deg: float = 0.0
    track_deg: float = 0.0
    gs_kts: float = 0.0
    wind_dir_deg: float = 0.0
    wind_spd_kts: float = 0.0
    selected_runway: str = ""


def _sim_float(simvars: BackendSimVarClient, name: str, units: str = "Number") -> float:
    try:
        return float(simvars.get(name, units))
    except Exception:
        return 0.0


def _sim_bool(simvars: BackendSimVarClient, name: str) -> bool:
    try:
        return bool(float(simvars.get(name, "Bool")) >= 0.5)
    except Exception:
        return False


class LocalAvionicsHub:
    """Gemeinsamer Daten-Snapshot für lokale Cockpit-Anzeigen."""

    def build_pfd_state(self, simvars: BackendSimVarClient) -> LocalPfdState:
        return LocalPfdState(
            altitude_ft=_sim_float(simvars, "INDICATED ALTITUDE", "Feet"),
            ias_kts=_sim_float(simvars, "AIRSPEED INDICATED", "Knots"),
            heading_deg=_sim_float(simvars, "PLANE HEADING DEGREES MAGNETIC", "Degrees"),
            vs_fpm=_sim_float(simvars, "VERTICAL SPEED", "Feet per minute"),
            on_ground=_sim_bool(simvars, "SIM ON GROUND"),
        )

    def build_nd_state(self, simvars: BackendSimVarClient, *, selected_runway: str = "") -> LocalNdState:
        return LocalNdState(
            heading_deg=_sim_float(simvars, "PLANE HEADING DEGREES MAGNETIC", "Degrees"),
            track_deg=_sim_float(simvars, "GPS GROUND MAGNETIC TRACK", "Degrees"),
            gs_kts=_sim_float(simvars, "GROUND VELOCITY", "Knots"),
            wind_dir_deg=_sim_float(simvars, "AMBIENT WIND DIRECTION", "Degrees"),
            wind_spd_kts=_sim_float(simvars, "AMBIENT WIND VELOCITY", "Knots"),
            selected_runway=(selected_runway or "").strip().upper(),
        )

    def build_efb_state(
        self,
        *,
        airport: str,
        gate: str,
        runway: str,
        gross_weight_kg: float = 0.0,
        zfw_kg: float = 0.0,
        fuel_kg: float = 0.0,
    ) -> LocalEfbState:
        return LocalEfbState(
            airport=(airport or "").strip().upper(),
            gate=(gate or "").strip(),
            runway=(runway or "").strip().upper(),
            gross_weight_kg=max(0.0, float(gross_weight_kg)),
            zfw_kg=max(0.0, float(zfw_kg)),
            fuel_kg=max(0.0, float(fuel_kg)),
        )


def _main() -> None:
    print("LocalAvionicsHub bereit.")
    print("Dieses Modul startet keine eigene UI.")
    print("Für Fenster-Start nutze: python app/ui/local_avionics_window.py")
    print("Klassen: LocalEfbState, LocalPfdState, LocalNdState, LocalAvionicsHub")


if __name__ == "__main__":
    _main()
