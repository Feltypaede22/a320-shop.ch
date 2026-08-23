from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from pathlib import Path

from app.models.hardware import HardwareConfig, HardwareDevice
from app.models.mapping import InputMapping, OutputMapping, ProjectConfig

MFMC_DEVICE_TAGS = {
    "Button": "button",
    "Output": "led",
    "Encoder": "encoder",
    "ShiftRegister": "shift_register",
    "InputShiftRegister": "input_shift_register",
    "InputMultiplexer": "multiplexer",
    "LedModule": "led_module",
    "LcdDisplay": "lcd",
    "Servo": "servo",
    "Stepper": "stepper",
    "AnalogInput": "analog",
}

MFMC_PIN_ATTRS = {
    "Button": ["Pin"],
    "Output": ["Pin"],
    "Encoder": ["PinLeft", "PinRight", "EncoderType"],
    "ShiftRegister": ["LatchPin", "ClockPin", "DataPin", "NumModules"],
    "InputShiftRegister": ["LatchPin", "ClockPin", "DataPin", "NumModules"],
    "InputMultiplexer": ["DataPin", "NumChannels", "SelectorPins"],
    "LedModule": ["DinPin", "ClsPin", "ClkPin", "Brightness", "NumModules"],
    "LcdDisplay": ["Address", "Cols", "Lines"],
    "Servo": ["DataPin"],
    "Stepper": ["Pin1", "Pin2", "Pin3", "Pin4", "BtnPin", "Mode", "Backlash", "Deactivate", "Profile"],
    "AnalogInput": ["Pin", "Sensitivity"],
}

PROJECT_SECTIONS = (
    ("InputConfig", "inputs", True),
    ("OutputConfig", "outputs", False),
    ("inputs", "inputs", True),
    ("outputs", "outputs", False),
)


def parse_mfmc(path: str | Path) -> HardwareConfig:
    file_path = Path(path)
    root = ET.parse(file_path).getroot()

    module_type = _text(root.find("ModuleType"))
    config = HardwareConfig(
        module_name=_text(root.find("ModuleName")),
        power_saving_time=_int(_text(root.find("PowerSavingTime"))),
        source_file=str(file_path),
        controller="pro_micro" if "Micro" in module_type else "pico",
    )

    for tag, device_type in MFMC_DEVICE_TAGS.items():
        for element in root.findall(tag):
            pins: dict[str, str] = {}
            for attr in MFMC_PIN_ATTRS.get(tag, []):
                value = element.get(attr)
                if value is not None:
                    pins[attr.lower()] = value

            config.devices.append(
                HardwareDevice(
                    name=element.get("Name", "Unbenannt"),
                    device_type=device_type,
                    pins=pins,
                )
            )

    return config


def parse_project(path: str | Path) -> ProjectConfig:
    file_path = Path(path)
    raw = file_path.read_text(encoding="utf-8").strip()
    if raw.startswith("{"):
        return _parse_json_project(file_path, json.loads(raw))
    root = ET.parse(file_path).getroot()
    project = ProjectConfig(source_file=str(file_path))

    project_node = root.find("Project")
    if project_node is not None:
        project.project_name = project_node.get("Name", file_path.stem)
    else:
        project.project_name = file_path.stem

    seen_sections: set[str] = set()
    for section_name, _legacy_name, is_input in PROJECT_SECTIONS:
        if section_name in seen_sections:
            continue
        section = root.find(section_name)
        if section is None:
            continue
        seen_sections.add(section_name)

        for config_node in section.findall("config"):
            settings = config_node.find("settings")
            if settings is None:
                continue

            description = _text(config_node.find("description"))
            active = _text(config_node.find("active")).lower() != "false"

            if is_input:
                mapping = InputMapping(
                    name=description,
                    device=settings.get("name", ""),
                    hardware_name=settings.get("name", ""),
                    module=settings.get("serial", ""),
                    device_type=settings.get("type", ""),
                    active=active,
                )
                _fill_input_actions(settings, mapping)
                project.inputs.append(mapping)
            else:
                display = settings.find("display")
                mapping = OutputMapping(
                    name=description,
                    device=_output_device_name(display, settings),
                    module=display.get("serial", "") if display is not None else settings.get("serial", ""),
                    device_type=display.get("type", "") if display is not None else settings.get("type", ""),
                    active=active,
                )
                _fill_output_source(settings, mapping, display)
                _fill_output_modifiers(settings, mapping)
                project.outputs.append(mapping)

    return project


def _fill_input_actions(settings: ET.Element, mapping: InputMapping) -> None:
    for child in settings:
        tag = child.tag.lower()
        if tag == "button":
            mapping.action_on = _action_text(child.find("onPress"))
            mapping.action_off = _action_text(child.find("onRelease"))
        elif tag == "switch":
            mapping.action_on = _action_text(child.find("onActive"))
            mapping.action_off = _action_text(child.find("onInactive"))
        elif tag == "encoder":
            mapping.action_left = _action_text(child.find("onLeft"))
            mapping.action_right = _action_text(child.find("onRight"))


def _fill_output_modifiers(settings: ET.Element, mapping: OutputMapping) -> None:
    modifiers = settings.find("modifiers")
    if modifiers is None:
        return

    transform = modifiers.find("transformation")
    if transform is not None and transform.get("active", "").lower() == "true":
        mapping.transform = transform.get("expression", "").strip()

    comparison = modifiers.find("comparison")
    if comparison is not None and comparison.get("active", "").lower() == "true":
        mapping.compare_if = comparison.get("ifValue", "").strip()
        mapping.compare_else = comparison.get("elseValue", "").strip()
        mapping.compare_operand = comparison.get("operand", "").strip()
        mapping.compare_value = comparison.get("value", "").strip()


def _fill_output_source(
    settings: ET.Element,
    mapping: OutputMapping,
    display: ET.Element | None,
) -> None:
    source = settings.find("source")
    if source is not None:
        mapping.source = source.get("Value", "") or _text(source)

    if display is not None:
        pin = (
            display.get("pin", "")
            or display.get("registerOutputPin", "")
            or display.get("Pin", "")
        )
        mapping.pin = pin
        if display.get("shiftRegister"):
            mapping.device_type = f"{mapping.device_type}:{display.get('shiftRegister')}"

    for child in settings:
        tag = child.tag.lower()
        if tag in {"led", "output"} and not mapping.pin:
            mapping.pin = child.get("Pin", "") or child.get("pin", "")
            if not mapping.source:
                mapping.source = _text(child.find("source"))
        elif tag == "shiftregister" and not mapping.pin:
            mapping.pin = child.get("Pin", "") or child.get("registerOutputPin", "")


def _output_device_name(display: ET.Element | None, settings: ET.Element) -> str:
    if display is not None:
        return (
            display.get("pin", "")
            or display.get("registerOutputPin", "")
            or display.get("shiftRegister", "")
            or display.get("name", "")
        )
    return settings.get("name", "")


def _action_text(node: ET.Element | None) -> str:
    if node is None:
        return ""
    action_type = node.get("type", "")
    path = node.get("path", "") or node.get("event", "") or node.get("command", "")
    if not path:
        return ""
    label = node.get("label", "")
    parts = [part for part in (action_type, path, label) if part]
    return " | ".join(parts)


def _text(node: ET.Element | None) -> str:
    if node is None or node.text is None:
        return ""
    return node.text.strip()


def _int(value: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _parse_json_project(file_path: Path, data: dict) -> ProjectConfig:
    project = ProjectConfig(
        project_name=data.get("Name", file_path.stem),
        source_file=str(file_path),
    )

    for config_file in data.get("ConfigFiles", []):
        for item in config_file.get("ConfigItems", []):
            if not item.get("Active", True):
                continue
            item_type = item.get("Type", "")
            if item_type == "InputConfigItem":
                project.inputs.append(_json_input_mapping(item))
            elif item_type == "OutputConfigItem":
                project.outputs.append(_json_output_mapping(item))

    return project


def _json_action_text(node: dict | None) -> str:
    if not node:
        return ""
    action_type = node.get("Type", "")
    command = node.get("Command", "") or node.get("Event", "")
    if not command:
        return ""
    return f"{action_type} | {command}"


def _json_input_mapping(item: dict) -> InputMapping:
    device_name = item.get("DeviceName", "")
    device_type = item.get("DeviceType", "")
    hardware_name = device_name

    mux = item.get("inputMultiplexer")
    if isinstance(mux, dict) and device_type == "InputMultiplexer":
        channel = mux.get("DataPin", mux.get("ExtPin", ""))
        return InputMapping(
            name=item.get("Name", ""),
            device=device_name,
            hardware_name=f"{device_name}:{channel}",
            module=item.get("ModuleSerial", ""),
            device_type=device_type,
            action_on=_json_action_text(mux.get("onPress")),
            action_off=_json_action_text(mux.get("onRelease")),
        )

    for key in ("analog", "button", "inputShiftRegister", "encoder", "switch"):
        block = item.get(key)
        if not isinstance(block, dict):
            continue
        if key == "analog":
            return InputMapping(
                name=item.get("Name", ""),
                device=device_name,
                hardware_name=hardware_name,
                module=item.get("ModuleSerial", ""),
                device_type=item.get("DeviceType", ""),
                action_on=_json_action_text(block.get("onChange")),
                action_off="",
            )
        if key == "inputShiftRegister":
            ext_pin = block.get("ExtPin", "")
            hardware_name = f"{device_name}:{ext_pin}"
            mapping = InputMapping(
                name=item.get("Name", ""),
                device=device_name,
                hardware_name=hardware_name,
                module=item.get("ModuleSerial", ""),
                device_type=item.get("DeviceType", ""),
                action_on=_json_action_text(block.get("onPress")),
                action_off=_json_action_text(block.get("onRelease")),
            )
            return mapping
        if key == "encoder":
            return InputMapping(
                name=item.get("Name", ""),
                device=device_name,
                hardware_name=hardware_name,
                module=item.get("ModuleSerial", ""),
                device_type=item.get("DeviceType", ""),
                action_left=_json_action_text(block.get("onLeft")),
                action_right=_json_action_text(block.get("onRight")),
            )
        mapping = InputMapping(
            name=item.get("Name", ""),
            device=device_name,
            hardware_name=hardware_name,
            module=item.get("ModuleSerial", ""),
            device_type=item.get("DeviceType", ""),
            action_on=_json_action_text(block.get("onPress") or block.get("onActive")),
            action_off=_json_action_text(block.get("onRelease") or block.get("onInactive")),
        )
        return mapping

    return InputMapping(
        name=item.get("Name", ""),
        device=device_name,
        hardware_name=hardware_name,
        module=item.get("ModuleSerial", ""),
        device_type=item.get("DeviceType", ""),
    )


def _json_output_mapping(item: dict) -> OutputMapping:
    source = item.get("Source", {})
    sim_value = source.get("SimConnectValue", {}) if isinstance(source, dict) else {}
    source_text = sim_value.get("Value", "") if isinstance(sim_value, dict) else ""

    device = item.get("Device", {})
    pin = ""
    device_name = item.get("DeviceName", "")
    if isinstance(device, dict):
        device_type = device.get("Type", "")
        if device_type == "ShiftRegister":
            pin = device.get("Pin", "") or device_name
        elif device_type == "LedModule":
            connector = device.get("DisplayLedConnector", 1)
            pin = f"Display {connector}"
        elif device_type == "Output":
            pin = device.get("DisplayPin", "") or device.get("Pin", "") or device_name
        else:
            pin = (
                device.get("Pin", "")
                or device.get("DisplayPin", "")
                or device.get("DisplayLedAddress", "")
                or device_name
            )

    mapping = OutputMapping(
        name=item.get("Name", ""),
        device=device_name or pin,
        module=item.get("ModuleSerial", ""),
        source=source_text,
        device_type=item.get("DeviceType", ""),
        pin=pin,
    )

    modifiers = item.get("Modifiers", {})
    for mod in modifiers.get("Items", []) if isinstance(modifiers, dict) else []:
        if mod.get("Type") == "Transformation" and mod.get("Active"):
            mapping.transform = str(mod.get("Expression", "")).strip()
        if mod.get("Type") == "Comparison" and mod.get("Active"):
            mapping.compare_if = str(mod.get("IfValue", "")).strip()
            mapping.compare_else = str(mod.get("ElseValue", "")).strip()
            mapping.compare_operand = str(mod.get("Operand", "")).strip()
            mapping.compare_value = str(mod.get("Value", "")).strip()

    return mapping
