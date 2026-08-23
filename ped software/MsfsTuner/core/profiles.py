"""MSFS 2024 graphics / CPU-oriented presets (nested UserCfg paths)."""

from __future__ import annotations

from dataclasses import dataclass

from core.hardware import HardwareInfo, score_cpu, score_gpu


@dataclass(frozen=True)
class MsfsProfile:
    key: str
    title: str
    description: str
    # Dotted paths into UserCfg.opt, e.g. Graphics.Traffic.RoadQuality
    settings: dict[str, str]


# German labels + short meaning for UI preview (keyed by dotted path)
SETTING_INFO: dict[str, tuple[str, str]] = {
    "Video.AntiAliasing": ("Anti-Aliasing", "Kantenglättung (DLSS = gut für Optik/FPS)"),
    "Video.DLSSMode": ("DLSS-Modus", "Qualität vs. Performance bei DLSS"),
    "Video.PrimaryScaling": ("Render-Skalierung", "Interne Auflösung (1.0 = 100%)"),
    "Video.VSync": ("VSync", "Bildschirm-Synchronisation"),
    "Video.FrameLimiter": ("FPS-Limiter", "Begrenzt die Bildrate (hilft CPU/GPU)"),
    "Video.TargetFrameRate": ("Ziel-FPS", "Limit wenn FrameLimiter an ist"),
    "Graphics.Preset": ("Grafik-Preset", "Custom = manuelle Werte bleiben aktiv"),
    "Graphics.Texture.MaxAnisotropy": ("Anisotrope Filterung", "Texturschärfe schräg zur Kamera (GPU)"),
    "Graphics.Texture.Quality": ("Texturqualität", "GPU-VRAM / Optik"),
    "Graphics.Terrain.LoDFactor": ("Terrain-LOD", "Geländeweite (CPU/GPU)"),
    "Graphics.ObjectsLoD.LoDFactor": ("Objekt-LOD", "Objekte in der Distanz (CPU)"),
    "Graphics.OffscreenTerrainPreCaching.Enabled": ("Terrain vorausladen", "Hintergrund-Preload"),
    "Graphics.Shadows.Size": ("Schatten-Auflösung", "GPU-Optik"),
    "Graphics.Shadows.MaxSliceCount": ("Schatten-Slices", "GPU-Optik"),
    "Graphics.ContactShadows.Enabled": ("Kontakt-Schatten", "Feine Schatten (GPU)"),
    "Graphics.HeightFieldShadows.Enabled": ("Höhenfeld-Schatten", "Gelände-Schatten"),
    "Graphics.VolumetricClouds.Quality": ("Volumetrische Wolken", "Sehr CPU-/GPU-lastig"),
    "Graphics.VolumetricLights.Quality": ("Volumetrische Lichter", "Atmosphäre / Lichtstrahlen"),
    "Graphics.RaytracedShadows.Enabled": ("Raytraced Shadows", "Sehr GPU-lastig"),
    "Graphics.SSR.Enabled": ("Screen-Space Reflections", "Spiegelungen (GPU)"),
    "Graphics.SSR.Quality": ("SSR-Qualität", "Reflexionsqualität"),
    "Graphics.SSAO.Enabled": ("Ambient Occlusion", "Weiche Schatten in Ecken"),
    "Graphics.SSAO.Quality": ("AO-Qualität", "GPU"),
    "Graphics.WindShield.Quality": ("Windschutzscheibe", "Tropfen/Effekte"),
    "Graphics.Buildings.Quality": ("Gebäude", "CPU + Optik"),
    "Graphics.Procedural.TreesQuality": ("Bäume", "CPU + Optik"),
    "Graphics.Procedural.PlantsQuality": ("Pflanzen", "CPU"),
    "Graphics.Procedural.RocksQuality": ("Felsen", "CPU"),
    "Graphics.Procedural.GrassQuality": ("Gras", "CPU-lastig"),
    "Graphics.Characters.Quantity": ("Personen-Anzahl", "CPU"),
    "Graphics.Traffic.AircraftTrafficQuantity": ("Flug-Traffic Menge", "KI-Flugzeuge (CPU)"),
    "Graphics.Traffic.AircraftTrafficVariety": ("Flug-Traffic Vielfalt", "CPU"),
    "Graphics.Traffic.AirportsServicesQuantity": ("Airport-Services", "Bodenfahrzeuge (CPU)"),
    "Graphics.Traffic.AirportsServicesVariety": ("Airport-Services Vielfalt", "CPU"),
    "Graphics.Traffic.ParkedAircraftQuantity": ("Geparkte Flugzeuge", "CPU"),
    "Graphics.Traffic.ParkedAircraftVariety": ("Geparkte Vielfalt", "CPU"),
    "Graphics.Traffic.RoadQuality": ("Straßen-Traffic", "Autos auf Straßen – großer CPU-Fresser"),
    "Graphics.Traffic.SeaQuality": ("See-Traffic", "Schiffe (CPU)"),
    "Graphics.Fauna.Quantity": ("Tiere/Fauna", "CPU"),
    "Graphics.MotionBlur.Enabled": ("Motion Blur", "Meist eher GPU, oft aus für Klarheit"),
    "Graphics.DOF.Enabled": ("Tiefenunschärfe", "GPU"),
    "Graphics.GlassCockpitsRefreshRate.Quality": ("Glass-Cockpit Refresh", "Display-Aktualisierung"),
}


def _human_value(path: str, value: str) -> str:
    key = path.split(".")[-1]
    if value in {"DLSS", "TAA", "AUTO", "ON", "OFF", "NONE", "BALANCED", "Custom"}:
        return value

    on_off = {"0": "Aus", "1": "An"}
    if key in {
        "Enabled",
        "VSync",
        "FrameLimiter",
        "RaytracedShadows",
    } or path.endswith(".Enabled"):
        return on_off.get(value, value)

    # Traffic quantities: -1 = aus/keine
    if "Traffic" in path or path.endswith("Characters.Quantity") or path.endswith("Fauna.Quantity"):
        if value == "-1":
            return "Aus / Keine"
        qty = {"0": "Sehr niedrig", "1": "Niedrig", "2": "Mittel", "3": "Hoch"}
        return qty.get(value, value)

    quality = {
        "0": "Niedrig",
        "1": "Mittel",
        "2": "Hoch",
        "3": "Ultra",
    }
    if key in {"Quality", "TreesQuality", "PlantsQuality", "RocksQuality", "GrassQuality"}:
        return quality.get(value, value)

    if key == "TargetFrameRate":
        return f"{value} FPS"
    if key == "MaxAnisotropy":
        return f"{value}x AF"
    if key in {"LoDFactor", "PrimaryScaling", "SecondaryScaling"}:
        try:
            return f"{float(value):.2f}"
        except ValueError:
            return value
    if key in {"Size", "MaxSliceCount"}:
        return value
    return value


def format_profile_settings(profile: MsfsProfile) -> str:
    lines: list[str] = []
    for path, value in profile.settings.items():
        label, meaning = SETTING_INFO.get(path, (path, "MSFS 2024 Config-Wert"))
        human = _human_value(path, value)
        lines.append(f"• {label}: {human}")
        lines.append(f"    {meaning}  [{path}={value}]")
    return "\n".join(lines)


# MSFS 2024 nested paths. GraphicsVR is never touched by the applier.
PROFILES: dict[str, MsfsProfile] = {
    "ultra_gpu_cpu_light": MsfsProfile(
        key="ultra_gpu_cpu_light",
        title="Ultra Optik · CPU schonen",
        description=(
            "MSFS 2024: Texturen/Schatten/SSR/DLSS hoch lassen, "
            "aber Straßen-Traffic, AI, Gras/Gebäude/Wolken gezielt für weniger CPU."
        ),
        settings={
            # Video / GPU look + frame cap for steadier CPU
            "Video.AntiAliasing": "DLSS",
            "Video.DLSSMode": "AUTO",
            "Video.PrimaryScaling": "1.000000",
            "Video.VSync": "0",
            # Keep FrameLimiter off here – in-game limiter is safer for loading/menus.
            "Video.FrameLimiter": "0",
            # Graphics look
            "Graphics.Preset": "Custom",
            "Graphics.Texture.MaxAnisotropy": "16",
            "Graphics.Texture.Quality": "1",
            "Graphics.Terrain.LoDFactor": "0.500000",
            "Graphics.ObjectsLoD.LoDFactor": "0.800000",
            # Keep precaching on – disabling it can hurt streaming/load behavior.
            "Graphics.OffscreenTerrainPreCaching.Enabled": "1",
            "Graphics.Shadows.MaxSliceCount": "4",
            "Graphics.Shadows.Size": "2048",
            "Graphics.ContactShadows.Enabled": "1",
            "Graphics.HeightFieldShadows.Enabled": "1",
            "Graphics.VolumetricClouds.Quality": "2",
            "Graphics.VolumetricLights.Quality": "2",
            "Graphics.RaytracedShadows.Enabled": "0",
            "Graphics.SSR.Enabled": "1",
            "Graphics.SSR.Quality": "1",
            "Graphics.SSAO.Enabled": "1",
            "Graphics.SSAO.Quality": "1",
            "Graphics.WindShield.Quality": "2",
            "Graphics.Buildings.Quality": "2",
            "Graphics.Procedural.TreesQuality": "2",
            "Graphics.Procedural.PlantsQuality": "1",
            "Graphics.Procedural.RocksQuality": "2",
            "Graphics.Procedural.GrassQuality": "1",
            "Graphics.MotionBlur.Enabled": "0",
            "Graphics.DOF.Enabled": "0",
            # CPU killers down
            "Graphics.Characters.Quantity": "-1",
            "Graphics.Traffic.AircraftTrafficQuantity": "-1",
            "Graphics.Traffic.AircraftTrafficVariety": "0",
            "Graphics.Traffic.AirportsServicesQuantity": "-1",
            "Graphics.Traffic.AirportsServicesVariety": "0",
            "Graphics.Traffic.ParkedAircraftQuantity": "-1",
            "Graphics.Traffic.ParkedAircraftVariety": "0",
            "Graphics.Traffic.RoadQuality": "-1",
            "Graphics.Traffic.SeaQuality": "-1",
            "Graphics.Fauna.Quantity": "-1",
            "Graphics.GlassCockpitsRefreshRate.Quality": "0",
        },
    ),
    "balanced": MsfsProfile(
        key="balanced",
        title="Ausgewogen",
        description="Guter Kompromiss: solide Optik, Traffic niedrig, Wolken/Gebäude mittel-hoch.",
        settings={
            "Video.AntiAliasing": "DLSS",
            "Video.DLSSMode": "AUTO",
            "Video.PrimaryScaling": "1.000000",
            "Video.FrameLimiter": "1",
            "Video.TargetFrameRate": "60",
            "Graphics.Preset": "Custom",
            "Graphics.Texture.MaxAnisotropy": "16",
            "Graphics.Texture.Quality": "1",
            "Graphics.Terrain.LoDFactor": "0.500000",
            "Graphics.ObjectsLoD.LoDFactor": "0.600000",
            "Graphics.Shadows.Size": "1024",
            "Graphics.VolumetricClouds.Quality": "2",
            "Graphics.VolumetricLights.Quality": "1",
            "Graphics.RaytracedShadows.Enabled": "0",
            "Graphics.SSR.Enabled": "1",
            "Graphics.SSR.Quality": "1",
            "Graphics.SSAO.Enabled": "1",
            "Graphics.Buildings.Quality": "2",
            "Graphics.Procedural.TreesQuality": "1",
            "Graphics.Procedural.PlantsQuality": "1",
            "Graphics.Procedural.GrassQuality": "1",
            "Graphics.Characters.Quantity": "0",
            "Graphics.Traffic.AircraftTrafficQuantity": "0",
            "Graphics.Traffic.AirportsServicesQuantity": "0",
            "Graphics.Traffic.ParkedAircraftQuantity": "0",
            "Graphics.Traffic.RoadQuality": "0",
            "Graphics.Traffic.SeaQuality": "0",
            "Graphics.Fauna.Quantity": "-1",
            "Graphics.MotionBlur.Enabled": "0",
        },
    ),
    "performance": MsfsProfile(
        key="performance",
        title="Performance",
        description="Maximale Entlastung: Traffic aus, Weltwerte niedrig, Optik bewusst reduziert.",
        settings={
            "Video.AntiAliasing": "DLSS",
            "Video.DLSSMode": "AUTO",
            "Video.PrimaryScaling": "0.850000",
            "Video.FrameLimiter": "1",
            "Video.TargetFrameRate": "45",
            "Graphics.Preset": "Custom",
            "Graphics.Texture.MaxAnisotropy": "8",
            "Graphics.Texture.Quality": "2",
            "Graphics.Terrain.LoDFactor": "0.400000",
            "Graphics.ObjectsLoD.LoDFactor": "0.400000",
            "Graphics.Shadows.Size": "512",
            "Graphics.VolumetricClouds.Quality": "1",
            "Graphics.VolumetricLights.Quality": "0",
            "Graphics.RaytracedShadows.Enabled": "0",
            "Graphics.SSR.Enabled": "0",
            "Graphics.SSAO.Enabled": "0",
            "Graphics.Buildings.Quality": "1",
            "Graphics.Procedural.TreesQuality": "0",
            "Graphics.Procedural.PlantsQuality": "0",
            "Graphics.Procedural.GrassQuality": "0",
            "Graphics.Characters.Quantity": "-1",
            "Graphics.Traffic.AircraftTrafficQuantity": "-1",
            "Graphics.Traffic.AirportsServicesQuantity": "-1",
            "Graphics.Traffic.ParkedAircraftQuantity": "-1",
            "Graphics.Traffic.RoadQuality": "-1",
            "Graphics.Traffic.SeaQuality": "-1",
            "Graphics.Fauna.Quantity": "-1",
            "Graphics.MotionBlur.Enabled": "0",
            "Graphics.DOF.Enabled": "0",
        },
    ),
}


def recommend_profile(hw: HardwareInfo) -> str:
    gpu = score_gpu(hw.gpu_name, hw.gpu_vram_gb)
    cpu = score_cpu(hw.cpu_cores_logical, hw.ram_gb)

    # RTX 3060-class + strong RAM → ultra look, CPU light
    if gpu >= 55 and cpu >= 50:
        return "ultra_gpu_cpu_light"
    if gpu >= 70 and cpu <= 70:
        return "ultra_gpu_cpu_light"
    if gpu < 45 or cpu < 40 or hw.ram_gb < 16:
        return "performance"
    return "balanced"


def profile_list() -> list[MsfsProfile]:
    return list(PROFILES.values())
