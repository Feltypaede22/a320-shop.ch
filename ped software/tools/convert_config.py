"""Konvertiert Mobiflight-Dateien in config/ JSON — nur für Entwicklung, nicht in der GUI."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.parsers.mobiflight import parse_mfmc, parse_project
from app.services.config_loader import slugify_module


def filter_mapping_by_module(project, module_prefix: str):
    prefix = module_prefix.strip().lower()

    def matches(module: str) -> bool:
        return module.split("/")[0].strip().lower().startswith(prefix)

    inputs = [item for item in project.inputs if matches(item.module)]
    outputs = [item for item in project.outputs if matches(item.module)]
    module_name = module_prefix.split("/")[0].strip()
    if inputs:
        module_name = inputs[0].module.split("/")[0].strip()
    elif outputs:
        module_name = outputs[0].module.split("/")[0].strip()

    project.inputs = inputs
    project.outputs = outputs
    project.module_name = module_name
    return project


def main() -> int:
    parser = argparse.ArgumentParser(description="Mobiflight → config/ JSON")
    parser.add_argument("--mfmc", help="Pfad zur .mfmc Datei")
    parser.add_argument("--project", help="Pfad zur .mcc Datei")
    parser.add_argument("--module", help="Nur Mapping-Eintraege fuer dieses Modul (z.B. OHP-RMP1)")
    parser.add_argument("--out", default=str(ROOT / "config"), help="Zielordner")
    args = parser.parse_args()

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    if args.mfmc:
        config = parse_mfmc(args.mfmc)
        slug = slugify_module(config.module_name)
        hardware_dir = out_dir / "hardware"
        hardware_dir.mkdir(parents=True, exist_ok=True)
        target = hardware_dir / f"{slug}.json"
        target.write_text(
            json.dumps(config.to_dict(), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        print(f"Hardware: {len(config.devices)} Geraete -> {target}")

    if args.project:
        project = parse_project(args.project)
        if args.module:
            project = filter_mapping_by_module(project, args.module)
        mappings_dir = out_dir / "mappings"
        mappings_dir.mkdir(parents=True, exist_ok=True)
        slug = slugify_module(project.module_name or args.module or project.project_name)
        target = mappings_dir / f"{slug}.json"
        target.write_text(
            json.dumps(project.to_dict(), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        total = len(project.inputs) + len(project.outputs)
        print(f"Mapping: {total} Eintraege -> {target}")

    if not args.mfmc and not args.project:
        parser.print_help()
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
