from __future__ import annotations

from dataclasses import dataclass, field, fields
from typing import Any


@dataclass
class InputMapping:
    name: str
    device: str
    module: str
    hardware_name: str = ""
    action_on: str = ""
    action_off: str = ""
    action_left: str = ""
    action_right: str = ""
    device_type: str = ""
    active: bool = True
    # Physischer Pin (z.B. "5") oder Schieberegister-Bit (z.B. "SR:12"), vom
    # Pin-Scan im Integration-Diag-Lernmodus ermittelt. Wird vom
    # firmware_generator bevorzugt statt automatischer Pin-Vergabe genutzt.
    # Leer = keine Vorgabe, Pin wird automatisch aus dem Pool vergeben.
    fw_pin: str = ""
    # Optionaler LVar-Hinweis (z.B. OHP-Light/Air-Cond Mapping-Dateien).
    lvar: str = ""


@dataclass
class OutputMapping:
    name: str
    device: str
    module: str
    source: str = ""
    device_type: str = ""
    pin: str = ""
    transform: str = ""
    compare_if: str = ""
    compare_else: str = ""
    compare_operand: str = ""
    compare_value: str = ""
    active: bool = True
    lvar: str = ""


@dataclass
class ProjectConfig:
    project_name: str = ""
    module_name: str = ""
    inputs: list[InputMapping] = field(default_factory=list)
    outputs: list[OutputMapping] = field(default_factory=list)
    source_file: str = ""
    # CPT = Captain (links), FO = First Officer (rechts) — Pedestal RMP1/ACP1 = CPT
    pilot_seat: str = ""
    seat_label: str = ""

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "project_name": self.project_name,
            "module_name": self.module_name,
            "source_file": self.source_file,
            "inputs": [mapping.__dict__ for mapping in self.inputs],
            "outputs": [mapping.__dict__ for mapping in self.outputs],
        }
        if self.pilot_seat:
            payload["pilot_seat"] = self.pilot_seat
        if self.seat_label:
            payload["seat_label"] = self.seat_label
        return payload

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ProjectConfig:
        module_name = str(data.get("module_name", "") or "")
        inputs = [
            _input_from_dict(item, module_name)
            for item in data.get("inputs", [])
            if isinstance(item, dict)
        ]
        outputs = [
            _output_from_dict(item, module_name)
            for item in data.get("outputs", [])
            if isinstance(item, dict)
        ]
        if not module_name:
            module_name = _module_from_entries(inputs, outputs)
        return cls(
            project_name=data.get("project_name", ""),
            module_name=module_name,
            source_file=data.get("source_file", ""),
            inputs=inputs,
            outputs=outputs,
            pilot_seat=str(data.get("pilot_seat", "") or "").strip().upper(),
            seat_label=str(data.get("seat_label", "") or "").strip(),
        )


def _known_field_values(cls: type, data: dict[str, Any]) -> dict[str, Any]:
    allowed = {f.name for f in fields(cls)}
    return {key: value for key, value in data.items() if key in allowed}


def _input_from_dict(item: dict[str, Any], module_name: str) -> InputMapping:
    payload = _known_field_values(InputMapping, item)
    device = str(payload.get("device", "") or "")
    name = str(payload.get("name", "") or device or payload.get("lvar", "") or "unnamed")
    module = str(payload.get("module", "") or module_name)
    payload["name"] = name
    payload["device"] = device or name
    payload["module"] = module
    if not payload.get("hardware_name"):
        payload["hardware_name"] = device or name
    return InputMapping(**payload)


def _output_from_dict(item: dict[str, Any], module_name: str) -> OutputMapping:
    payload = _known_field_values(OutputMapping, item)
    device = str(payload.get("device", "") or "")
    name = str(payload.get("name", "") or device or payload.get("lvar", "") or "unnamed")
    module = str(payload.get("module", "") or module_name)
    payload["name"] = name
    payload["device"] = device or name
    payload["module"] = module
    if not payload.get("source") and payload.get("lvar"):
        payload["source"] = str(payload["lvar"])
    return OutputMapping(**payload)


def _module_from_entries(
    inputs: list[InputMapping],
    outputs: list[OutputMapping],
) -> str:
    for entry in (*inputs, *outputs):
        if entry.module:
            return entry.module.split("/")[0].strip()
    return ""
