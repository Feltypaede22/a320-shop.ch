"""Konfigurations-Profile — Sim-only, Full Cockpit, Hardware-PC."""

from __future__ import annotations

from dataclasses import dataclass

from app.services.settings_manager import SettingsManager

PROFILE_SIM_ONLY = "sim_only"
PROFILE_FULL_COCKPIT = "full_cockpit"
PROFILE_HARDWARE_PC = "hardware_pc"
PROFILE_CUSTOM = "custom"

VALID_PROFILES = frozenset(
    {PROFILE_SIM_ONLY, PROFILE_FULL_COCKPIT, PROFILE_HARDWARE_PC, PROFILE_CUSTOM}
)


@dataclass(frozen=True)
class ProfileBehavior:
    wait_for_sim_before_bridge: bool
    usb_scan_interval_ms: int
    auto_bridge: bool
    distributed_mode_hint: str | None


PROFILE_BEHAVIOR: dict[str, ProfileBehavior] = {
    PROFILE_SIM_ONLY: ProfileBehavior(
        wait_for_sim_before_bridge=True,
        usb_scan_interval_ms=8000,
        auto_bridge=True,
        distributed_mode_hint="standalone",
    ),
    PROFILE_FULL_COCKPIT: ProfileBehavior(
        wait_for_sim_before_bridge=False,
        usb_scan_interval_ms=500,
        auto_bridge=True,
        distributed_mode_hint=None,
    ),
    PROFILE_HARDWARE_PC: ProfileBehavior(
        wait_for_sim_before_bridge=False,
        usb_scan_interval_ms=3000,
        auto_bridge=False,
        distributed_mode_hint="agent",
    ),
    PROFILE_CUSTOM: ProfileBehavior(
        wait_for_sim_before_bridge=True,
        usb_scan_interval_ms=4000,
        auto_bridge=True,
        distributed_mode_hint=None,
    ),
}


def normalize_profile(name: str) -> str:
    key = (name or PROFILE_FULL_COCKPIT).strip().lower()
    return key if key in VALID_PROFILES else PROFILE_FULL_COCKPIT


def behavior_for(settings: SettingsManager) -> ProfileBehavior:
    base = PROFILE_BEHAVIOR[normalize_profile(settings.app_profile)]
    return ProfileBehavior(
        wait_for_sim_before_bridge=settings.bridge_wait_for_sim
        if settings.app_profile == PROFILE_CUSTOM
        else base.wait_for_sim_before_bridge,
        usb_scan_interval_ms=base.usb_scan_interval_ms,
        auto_bridge=base.auto_bridge,
        distributed_mode_hint=base.distributed_mode_hint,
    )


def apply_profile_defaults(settings: SettingsManager, profile: str) -> None:
    key = normalize_profile(profile)
    settings.set_app_profile(key)
    behavior = PROFILE_BEHAVIOR[key]
    settings.set_bridge_wait_for_sim(behavior.wait_for_sim_before_bridge)
    if behavior.distributed_mode_hint and key == PROFILE_HARDWARE_PC:
        settings.set_distributed_mode(behavior.distributed_mode_hint)
