"""Panel-Namen und Firmware-Dateinamen (müssen exakt übereinstimmen)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class PanelFirmwareSpec:
    panel_name: str
    filename: str
    controller: str
    profile_key: str
    project_dir: str | None = None
    repo_dir: str = ""


PANEL_FIRMWARE_SPECS: tuple[PanelFirmwareSpec, ...] = (
    PanelFirmwareSpec(
        panel_name="RMP",
        filename="RMP.hex",
        controller="pro_micro",
        profile_key="rmp",
        project_dir="firmware-rmp",
        repo_dir="rmp",
    ),
    PanelFirmwareSpec(
        panel_name="ACP",
        filename="ACP.hex",
        controller="pro_micro",
        profile_key="acp",
        project_dir="firmware-acp",
        repo_dir="acp",
    ),
    PanelFirmwareSpec(
        panel_name="ATC-TCAS",
        filename="ATC-TCAS.hex",
        controller="pro_micro",
        profile_key="tcas",
        project_dir="firmware-tcas",
        repo_dir="atc-tcas",
    ),
    PanelFirmwareSpec(
        panel_name="PED-WXR",
        filename="PED-WXR.hex",
        controller="pro_micro",
        profile_key="wxr",
        project_dir="firmware-wxr",
        repo_dir="ped-wxr",
    ),
    PanelFirmwareSpec(
        panel_name="PED-ECAM-SW",
        filename="PED-ECAM-SW.hex",
        controller="pro_micro",
        profile_key="ecam",
        project_dir="firmware-ecam",
        repo_dir="ped-ecam-sw",
    ),
    PanelFirmwareSpec(
        panel_name="MIP-HYD-PRS",
        filename="MIP-HYD-PRS.hex",
        controller="pro_micro",
        profile_key="accu_press",
        project_dir="firmware-accu-press",
        repo_dir="mip-hyd-prs",
    ),
    PanelFirmwareSpec(
        panel_name="Chrono",
        filename="Chrono.hex",
        controller="pro_micro",
        profile_key="chrono",
        project_dir="firmware-ecam",
        repo_dir="chrono",
    ),
    PanelFirmwareSpec(
        panel_name="Autobrake",
        filename="Autobrake.hex",
        controller="pro_micro",
        profile_key="autobrake",
        project_dir="firmware-ecam",
        repo_dir="autobrake",
    ),
    PanelFirmwareSpec(
        panel_name="Hyd Fuel",
        filename="Hyd Fuel.uf2",
        controller="pico",
        profile_key="hyd_fuel",
        project_dir="firmware",
        repo_dir="hyd-fuel",
    ),
)

PANEL_BY_NAME: dict[str, PanelFirmwareSpec] = {
    spec.panel_name: spec for spec in PANEL_FIRMWARE_SPECS
}

FILENAME_TO_PANEL: dict[str, str] = {
    spec.filename: spec.panel_name for spec in PANEL_FIRMWARE_SPECS
}


def panel_for_filename(filename: str) -> str | None:
    return FILENAME_TO_PANEL.get(filename.strip())


def firmware_filename(panel_name: str) -> str | None:
    spec = PANEL_BY_NAME.get(panel_name)
    return spec.filename if spec else None
