from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from app.models.hardware import HardwareConfig
from app.models.mapping import ProjectConfig


@dataclass
class LoadedConfig:
    hardware: list[HardwareConfig]
    mappings: dict[str, ProjectConfig]
    config_dir: Path

    @property
    def mapping(self) -> ProjectConfig | None:
        if not self.mappings:
            return None
        return next(iter(self.mappings.values()))


def load_config(config_dir: str | Path | None = None) -> LoadedConfig:
    root = Path(config_dir or Path.cwd() / "config")
    hardware = _load_hardware_configs(root)
    mappings = _load_mapping_configs(root)
    return LoadedConfig(hardware=hardware, mappings=mappings, config_dir=root)


def _load_hardware_configs(config_dir: Path) -> list[HardwareConfig]:
    configs: list[HardwareConfig] = []

    hardware_dir = config_dir / "hardware"
    if hardware_dir.is_dir():
        for path in sorted(hardware_dir.glob("*.json")):
            config = _read_hardware_file(path)
            if config:
                configs.append(config)

    single_file = config_dir / "hardware_config.json"
    if single_file.exists():
        config = _read_hardware_file(single_file)
        if config and not _already_loaded(configs, config):
            configs.append(config)

    return configs


def _load_mapping_configs(config_dir: Path) -> dict[str, ProjectConfig]:
    mappings: dict[str, ProjectConfig] = {}

    mappings_dir = config_dir / "mappings"
    if mappings_dir.is_dir():
        for path in sorted(mappings_dir.glob("*.json")):
            project = _read_mapping_file(path)
            if project and project.module_name:
                mappings[project.module_name] = project

    legacy = config_dir / "fenix_mapping.json"
    if legacy.exists():
        project = _read_mapping_file(legacy)
        if project:
            key = project.module_name or "Hyd Fuel"
            mappings.setdefault(key, project)

    return mappings


def _read_hardware_file(path: Path) -> HardwareConfig | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None

    if isinstance(data, list) or "devices" not in data:
        return None

    config = HardwareConfig.from_dict(data)
    if not config.source_file:
        config.source_file = str(path)
    return config


def _read_mapping_file(path: Path) -> ProjectConfig | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    project = ProjectConfig.from_dict(data)
    if not project.source_file:
        project.source_file = str(path)
    return project


def _already_loaded(configs: list[HardwareConfig], candidate: HardwareConfig) -> bool:
    return any(
        existing.source_file == candidate.source_file
        or existing.module_name == candidate.module_name
        for existing in configs
    )


def slugify_module(name: str) -> str:
    slug = name.strip().lower()
    slug = re.sub(r"[^a-z0-9]+", "_", slug)
    return slug.strip("_") or "panel"
