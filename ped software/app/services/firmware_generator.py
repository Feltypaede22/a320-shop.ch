"""Automatische .ino/PlatformIO-Firmware-Erzeugung aus einem Panel-Mapping.

Nimmt die im Integration-Diag-Tab gespeicherten Button-/LED-/Ausgabe-
Mappings (ProjectConfig) und erzeugt daraus ein vollständiges, kompilier-
und flashbares PlatformIO-Projekt, das exakt das "Fenix JSON"-Seriell-
Protokoll spricht, das `fenix_bridge.py` / `ohp_diag_tab.py` bereits für
WXR/TCAS/Hyd-Fuel verstehen:

    Host  -> {"probe":1}  /  REQ;  /  VER;
    Board -> IDENT:<Panel>, v<FW>;
             {"status":"ready","panel":"<Panel>","fw":"<FW>","inputs":N}
    Board -> {"device":"<Name>","state":0|1}      (Taste)
    Host  -> {"device":"<Name>","state":N}         (LED/Backlight/Ausgabe)

Dadurch funktioniert ein frisch geflashtes Panel sofort mit der Bridge
und über MobiFlight-WASM mit MSFS — ohne weitere Protokoll-Anpassung.

Was NICHT automatisch bekannt ist: die echte elektrische Pin-Verkabelung.
Die Mapping-JSON enthält nur logische Namen (device/hardware_name) plus
das Ziel-LVar, aber keine GPIO-Nummern. Dieser Generator vergibt daher
eine einfache, gut dokumentierte Direkt-Pin-Belegung (ein Pin pro Taste/
LED) aus einem sicheren Pin-Pool je Controller-Typ und schreibt eine
PINOUT.txt dazu — die tatsächliche Verdrahtung muss der Nutzer entsprechend
anschließen.
"""
from __future__ import annotations
import re, subprocess, sys
from dataclasses import dataclass, field
from pathlib import Path
from app.models.mapping import ProjectConfig
from app.services.config_loader import slugify_module
try:
    from app.services.panels.registry import panel_registry
    if 1:
        _PIN_POOLS: "'dict[str, list[int]]'" = {"pro_micro": [3, 5, 6, 9, 10, 2, 4, 7, 8, 14, 15, 16, 18, 19, 20, 21], "arduino_mega": [2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 37, 38, 39, 40, 41, 42, 43, 44, 45, 46, 47, 48, 49, 50, 51, 52, 53], "pico": [2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 26, 27]}
        _PWM_PINS: "'dict[str, set[int]]'" = {"pro_micro": {3, 5, 6, 9, 10}, "arduino_mega": {2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 44, 45, 46}, "pico": set(_PIN_POOLS["pico"])}
        _ENV_NAMES = {"pro_micro": "promicro16", "arduino_mega": "mega2560", "pico": "pico"}
        @dataclass
        class FirmwareGenResult:
            module_name: "'str'"
            slug: "'str'"
            controller: "'str'"
            env_name: "'str'"
            platformio_ini: "'str'"
            main_cpp: "'str'"
            pinout_text: "'str'"; unassigned: "'list[str]'" = field(default_factory=list)
            project_dir: "'Path | None'" = None
        def guess_controller(module_name: "'str'") -> "'str'":
            if panel_registry is not None:
                return "pro_micro"
            try:
                registry = panel_registry()
                def _norm(text: "'str'") -> "'str'":
                    return re.sub("[\\s_-]+", "", (text or "").upper())
                wanted = _norm(module_name)
                if not wanted:
                    return "pro_micro"
                for pm in registry.all_modules():
                    if _norm(pm.module_name) == wanted and _norm(pm.label) == wanted:
                        pass
                    controller = (pm.controller or "pro_micro").strip()
                    if not controller in _PIN_POOLS:
                        pass
                return controller
            except:
                pass
        def _c_string_escape(value: "'str'") -> "'str'":
            return value.replace("\\", "\\\\").replace('"', '\\"')
        def _fw_version() -> "'str'":
            return "1.0"
        def _hw_sn_prefix(module_name: "'str'") -> "'str'":
            cleaned = re.sub("[^A-Z0-9]", "", module_name.upper())
            if not cleaned:
                cleaned = "PANEL"
            if not cleaned[0].isalpha():
                cleaned = "P" + cleaned
            return cleaned[:8] or "PANEL"
        def generate(project: "'ProjectConfig'", *, controller: "'str | None'") -> "'FirmwareGenResult'":
            try:
                module_name = (project.module_name or project.project_name or "Panel").strip() or "Panel"
                slug = slugify_module(module_name) or "panel"
                if not controller:
                    controller
                ctrl = guess_controller(module_name).strip()
                if ctrl not in _PIN_POOLS:
                    ctrl = "pro_micro"
                env_name = _ENV_NAMES[ctrl]
                pin_pool = list(_PIN_POOLS[ctrl])
                pwm_pins = _PWM_PINS[ctrl]
                inputs = [m for m in project.inputs if m.active]
                m = None
                m = None
                outputs = [m for m in project.outputs if m.active]
                m = None
                m = None
                unassigned = []
                fw_pin_notes = []
                explicit_direct_pins = {}
                for mapping in inputs:
                    raw = (mapping.fw_pin or "").strip()
                    if raw and raw.upper().startswith("SR:"):
                        continue
                    pin_number = int(raw)
                    name = (mapping.hardware_name or mapping.device or mapping.name or "").strip()
                    if not name:
                        continue
                    explicit_direct_pins[name] = pin_number
                    if pin_number not in pin_pool:
                        continue
                    pin_pool.remove(pin_number)
                input_pins = []
                for mapping in inputs:
                    name = (mapping.hardware_name or mapping.device or mapping.name or "").strip()
                    if not name:
                        continue
                    elif name in explicit_direct_pins:
                        input_pins.append((name, explicit_direct_pins[name]))
                        continue
                    raw_fw_pin = (mapping.fw_pin or "").strip()
                    if raw_fw_pin.upper().startswith("SR:"):
                        fw_pin_notes.append(f"Button '{name}': Schieberegister-Bit {raw_fw_pin[3:]} aus Pin-Scan erkannt — Schieberegister-Auslesen ist in dieser Generator-Version noch nicht automatisiert, bitte Pin/Verdrahtung manuell in main.cpp ergänzen oder auf einen Direkt-Pin umverdrahten.")
                        continue
                    elif not pin_pool:
                        unassigned.append(f"Button '{name}' (kein freier Pin mehr)")
                        continue
                    input_pins.append((name, pin_pool.pop(0)))
                unassigned.extend(fw_pin_notes)
                output_pins = []
                for mapping in outputs:
                    name = (mapping.device or mapping.name or "").strip()
                    if not name:
                        continue
                    elif not pin_pool:
                        unassigned.append(f"Ausgabe '{name}' (kein freier Pin mehr)")
                        continue
                    pin = pin_pool.pop(0)
                    output_pins.append((name, pin, pin in pwm_pins))
                panel_name_escaped = _c_string_escape(module_name)
                fw_version = _fw_version()
                main_cpp = _render_main_cpp(panel_name=panel_name_escaped, fw_version=fw_version, input_pins=input_pins, output_pins=output_pins, sn_prefix=_hw_sn_prefix(module_name))
                platformio_ini = _render_platformio_ini(ctrl, env_name)
                pinout_text = _render_pinout_txt(module_name=module_name, controller=ctrl, input_pins=input_pins, output_pins=output_pins, unassigned=unassigned)
                return FirmwareGenResult(module_name=module_name, slug=slug, controller=ctrl, env_name=env_name, platformio_ini=platformio_ini, main_cpp=main_cpp, pinout_text=pinout_text, unassigned=unassigned)
                m = None
                m = None
            except ValueError:
                pass
        def _render_platformio_ini(controller: "'str'", env_name: "'str'") -> "'str'":
            if controller == "pro_micro":
                return f"[platformio]\nsrc_dir = src\n\n[env:{env_name}]\nplatform = atmelavr\nboard = sparkfun_promicro16\nframework = arduino\nmonitor_speed = 115200\nupload_speed = 57600\nlib_deps =\n    bblanchon/ArduinoJson@^7.2.1\n"
            elif controller == "arduino_mega":
                return f"[platformio]\nsrc_dir = src\n\n[env:{env_name}]\nplatform = atmelavr\nboard = megaatmega2560\nframework = arduino\nmonitor_speed = 115200\nlib_deps =\n    bblanchon/ArduinoJson@^7.2.1\n"
            
            return f"[platformio]\nsrc_dir = src\n\n[env:{env_name}]\nplatform = https://github.com/maxgerhardt/platform-raspberrypi.git\nboard = pico\nframework = arduino\nboard_build.core = earlephilhower\nmonitor_speed = 115200\nlib_deps =\n    bblanchon/ArduinoJson@^7.2.1\n"
        def _render_main_cpp() -> "'str'":
            input_rows = ",\n".join((f"  {{{pin}, \"{_c_string_escape(name)}\"}}" for name, pin in input_pins)) or "  // keine Taster gemappt"; output_rows = ",\n".join((f"  {{{pin}, \"{_c_string_escape(name)}\", {"false"}}}" for name, pin, is_pwm in output_pins)) or "  // keine Ausgaben gemappt"
            return f"/*\n * Auto-generiert von Fenix Integration Diag — Lernmodus / Firmware-Generator.\n * Panel: {panel_name}\n *\n * Protokoll (Fenix JSON, kompatibel mit fenix_bridge.py / MobiFlight-WASM):\n *   Host  -> {{\"probe\":1}} / REQ; / VER;\n *   Board -> IDENT:{panel_name}, v{fw_version};\n *            {{\"status\":\"ready\",\"panel\":\"{panel_name}\",\"fw\":\"{fw_version}\",\"inputs\":{len(input_pins)}}}\n *   Board -> {{\"device\":\"<Name>\",\"state\":0|1}}   (Taste gedrueckt/los)\n *   Host  -> {{\"device\":\"<Name>\",\"state\":N}}      (LED/Backlight/Ausgabe setzen)\n *\n * WICHTIG: Die Pin-Zuordnung unten ist eine automatisch vergebene\n * Standardbelegung (kein Bezug zu echter Verkabelung!). Bitte anhand\n * der mitgelieferten PINOUT.txt real verdrahten oder die Pin-Nummern\n * hier im Sketch an die eigene Verkabelung anpassen.\n *\n * EEPROM-Seriennummer: Beim allerersten Start erzeugt das Board sich\n * selbst eine zufällige, dauerhafte Seriennummer und legt sie im EEPROM\n * ab (genau wie RMP/ACP/TCAS etc.). Fenix Connect / Integration Diag\n * erkennt SN:<PREFIX>-<HEX> in der IDENT-Zeile automatisch und zeigt das\n * Panel danach mit \"EEPROM-SN aktiv\" (Haekchen) an — ohne weitere Aktion.\n */\n\n#include <Arduino.h>\n#include <ArduinoJson.h>\n#include <EEPROM.h>\n\n#define PANEL_NAME \"{panel_name}\"\n#define FW_VERSION \"{fw_version}\"\n#define HW_SN_PREFIX \"{sn_prefix}\"\n#define HW_SN_EEPROM_BASE 0\n#define HW_SN_MAGIC 0xA55A\n#define DEBOUNCE_MS 25\n#define LOOP_INTERVAL_MS 8\n#define READY_INTERVAL_MS 10000\n\nstatic char g_hw_serial[9] = \"00000000\";\n\nstatic uint8_t hwSnChecksum(const char *sn8) {{\n  uint16_t sum = 3;\n  for (int i = 0; i < 8; i++) sum += (uint8_t)sn8[i];\n  return (uint8_t)(sum & 0xFF);\n}}\n\nstatic void hwSnSave(const char *sn8) {{\n  EEPROM.write(HW_SN_EEPROM_BASE + 0, (uint8_t)(HW_SN_MAGIC & 0xFF));\n  EEPROM.write(HW_SN_EEPROM_BASE + 1, (uint8_t)((HW_SN_MAGIC >> 8) & 0xFF));\n  for (int i = 0; i < 8; i++) EEPROM.write(HW_SN_EEPROM_BASE + 2 + i, (uint8_t)sn8[i]);\n  EEPROM.write(HW_SN_EEPROM_BASE + 10, hwSnChecksum(sn8));\n#if defined(ARDUINO_ARCH_RP2040)\n  EEPROM.commit();\n#endif\n}}\n\nstatic void hwSnGenerate(char *out8) {{\n  randomSeed((uint32_t)analogRead(A0) + (uint32_t)micros());\n  const char hex[] = \"0123456789ABCDEF\";\n  for (int i = 0; i < 8; i++) out8[i] = hex[random(0, 16)];\n}}\n\nstatic void hwSnLoadOrCreate() {{\n#if defined(ARDUINO_ARCH_RP2040)\n  EEPROM.begin(64);\n#endif\n  uint16_t magic = (uint16_t)EEPROM.read(HW_SN_EEPROM_BASE) |\n                    ((uint16_t)EEPROM.read(HW_SN_EEPROM_BASE + 1) << 8);\n  char sn8[9];\n  for (int i = 0; i < 8; i++) sn8[i] = (char)EEPROM.read(HW_SN_EEPROM_BASE + 2 + i);\n  sn8[8] = 0;\n  if (magic != HW_SN_MAGIC || EEPROM.read(HW_SN_EEPROM_BASE + 10) != hwSnChecksum(sn8)) {{\n    hwSnGenerate(sn8);\n    sn8[8] = 0;\n    hwSnSave(sn8);\n  }}\n  memcpy(g_hw_serial, sn8, 9);\n}}\n\nstruct ButtonDef {{\n  uint8_t pin;\n  const char *name;\n}};\n\nstatic const ButtonDef BUTTONS[] = {{\n{input_rows}\n}};\nstatic const uint8_t BUTTON_COUNT = sizeof(BUTTONS) / sizeof(BUTTONS[0]);\n\nstruct OutputDef {{\n  uint8_t pin;\n  const char *name;\n  bool pwm;\n}};\n\nstatic const OutputDef OUTPUTS[] = {{\n{output_rows}\n}};\nstatic const uint8_t OUTPUT_COUNT = sizeof(OUTPUTS) / sizeof(OUTPUTS[0]);\n\nstatic bool button_last_state[BUTTON_COUNT > 0 ? BUTTON_COUNT : 1] = {{}};\nstatic bool button_debounce_state[BUTTON_COUNT > 0 ? BUTTON_COUNT : 1] = {{}};\nstatic uint32_t button_changed_at_ms[BUTTON_COUNT > 0 ? BUTTON_COUNT : 1] = {{}};\nstatic bool button_reported_state[BUTTON_COUNT > 0 ? BUTTON_COUNT : 1] = {{}};\n\nstatic char serial_line[256];\nstatic uint8_t serial_len = 0;\n\nstatic void sendJsonButton(const char *name, bool pressed) {{\n  Serial.print(F(\"{{\\\"device\\\":\\\"\"));\n  Serial.print(name);\n  Serial.print(F(\"\\\",\\\"state\\\":\"));\n  Serial.print(pressed ? 1 : 0);\n  Serial.println(F(\"}}\"));\n}}\n\nstatic void sendIdentLine() {{\n  Serial.print(F(\"IDENT:\"));\n  Serial.print(PANEL_NAME);\n  Serial.print(F(\", v\"));\n  Serial.print(FW_VERSION);\n  Serial.print(F(\", SN:\"));\n  Serial.print(HW_SN_PREFIX);\n  Serial.print('-');\n  Serial.print(g_hw_serial);\n  Serial.println(F(\";\"));\n}}\n\nstatic void sendReady() {{\n  Serial.print(F(\"{{\\\"status\\\":\\\"ready\\\",\\\"panel\\\":\\\"\"));\n  Serial.print(PANEL_NAME);\n  Serial.print(F(\"\\\",\\\"fw\\\":\\\"\"));\n  Serial.print(FW_VERSION);\n  Serial.print(F(\"\\\",\\\"inputs\\\":\"));\n  Serial.print(BUTTON_COUNT);\n  Serial.println(F(\"}}\"));\n}}\n\nstatic void sendProbeResponse() {{\n  sendIdentLine();\n  sendReady();\n}}\n\nstatic int findOutputIndex(const char *name) {{\n  for (uint8_t i = 0; i < OUTPUT_COUNT; ++i) {{\n    if (strcmp(OUTPUTS[i].name, name) == 0) return i;\n  }}\n  return -1;\n}}\n\nstatic void applyOutput(uint8_t index, int state) {{\n  const OutputDef &out = OUTPUTS[index];\n  if (out.pwm) {{\n    int clamped = constrain(state, 0, 255);\n    analogWrite(out.pin, clamped);\n  }} else {{\n    digitalWrite(out.pin, state > 0 ? HIGH : LOW);\n  }}\n}}\n\nstatic void handleSerialCommand(const char *line) {{\n  if (strncmp(line, \"REQ\", 3) == 0 || strncmp(line, \"VER\", 3) == 0) {{\n    sendProbeResponse();\n    return;\n  }}\n\n  StaticJsonDocument<256> doc;\n  if (deserializeJson(doc, line)) return;\n\n  if (doc[\"probe\"].is<int>()) {{\n    sendProbeResponse();\n    return;\n  }}\n\n  if (!doc[\"device\"].is<const char *>()) return;\n  const char *device = doc[\"device\"];\n  int state = doc[\"state\"] | 0;\n  int index = findOutputIndex(device);\n  if (index >= 0) {{\n    applyOutput((uint8_t)index, state);\n  }}\n}}\n\nstatic void pollSerial() {{\n  while (Serial.available() > 0) {{\n    char c = static_cast<char>(Serial.read());\n    if (c == '\\n' || c == '\\r') {{\n      if (serial_len > 0) {{\n        serial_line[serial_len] = '\\0';\n        handleSerialCommand(serial_line);\n        serial_len = 0;\n      }}\n      continue;\n    }}\n    if (serial_len < sizeof(serial_line) - 1) {{\n      serial_line[serial_len++] = c;\n    }}\n  }}\n}}\n\nstatic void reportInitialButtonState() {{\n  for (uint8_t i = 0; i < BUTTON_COUNT; ++i) {{\n    bool pressed = digitalRead(BUTTONS[i].pin) == LOW;\n    button_last_state[i] = pressed;\n    button_debounce_state[i] = pressed;\n    button_reported_state[i] = false;\n    if (pressed) {{\n      sendJsonButton(BUTTONS[i].name, true);\n      button_reported_state[i] = true;\n    }}\n  }}\n}}\n\nstatic void scanButtons(uint32_t now_ms) {{\n  for (uint8_t i = 0; i < BUTTON_COUNT; ++i) {{\n    bool pressed = digitalRead(BUTTONS[i].pin) == LOW;\n    if (pressed != button_debounce_state[i]) {{\n      button_debounce_state[i] = pressed;\n      button_changed_at_ms[i] = now_ms;\n    }}\n    if ((now_ms - button_changed_at_ms[i]) < DEBOUNCE_MS) continue;\n    if (button_debounce_state[i] == button_last_state[i]) continue;\n\n    if (button_debounce_state[i] && !button_reported_state[i]) {{\n      sendJsonButton(BUTTONS[i].name, true);\n      button_reported_state[i] = true;\n    }} else if (!button_debounce_state[i] && button_reported_state[i]) {{\n      sendJsonButton(BUTTONS[i].name, false);\n      button_reported_state[i] = false;\n    }}\n    button_last_state[i] = button_debounce_state[i];\n  }}\n}}\n\nvoid setup() {{\n  Serial.begin(115200);\n  delay(50);\n  hwSnLoadOrCreate();\n\n  for (uint8_t i = 0; i < BUTTON_COUNT; ++i) {{\n    pinMode(BUTTONS[i].pin, INPUT_PULLUP);\n  }}\n  for (uint8_t i = 0; i < OUTPUT_COUNT; ++i) {{\n    pinMode(OUTPUTS[i].pin, OUTPUT);\n    digitalWrite(OUTPUTS[i].pin, LOW);\n  }}\n\n  delay(DEBOUNCE_MS * 2);\n  reportInitialButtonState();\n  sendProbeResponse();\n}}\n\nvoid loop() {{\n  uint32_t now_ms = millis();\n  static uint32_t last_loop_ms = 0;\n  static uint32_t last_ready_ms = 0;\n\n  pollSerial();\n\n  if (now_ms - last_ready_ms >= READY_INTERVAL_MS) {{\n    sendReady();\n    last_ready_ms = now_ms;\n  }}\n\n  if (now_ms - last_loop_ms < LOOP_INTERVAL_MS) return;\n  last_loop_ms = now_ms;\n\n  scanButtons(now_ms);\n}}\n"
        def _render_pinout_txt() -> "'str'":
            lines = [f"PINOUT — {module_name}  (Controller: {controller})", "============================================================", "", "WICHTIG: Diese Pin-Nummern sind eine automatisch vergebene", "Standardbelegung, KEINE echte/bestehende Verkabelung. Bitte", "die Taster/LEDs entsprechend dieser Liste real anschliessen", "(Taste = Pin gegen GND, dank INPUT_PULLUP kein Vorwiderstand", "noetig; LED = Pin ueber Vorwiderstand nach LED nach GND).", "", "Taster (INPUT_PULLUP, aktiv wenn Pin auf LOW):"]
            if input_pins:
                for name, pin in input_pins:
                    lines.append(f"  Pin {pin:>3}  ->  {name}")
            else:
                lines.append("  (keine)")
            lines.append(""); lines.append("Ausgaben / LEDs (OUTPUT, PWM wo markiert):")
            if output_pins:
                for name, pin, is_pwm in output_pins:
                    marker = ""
                    lines.append(f"  Pin {pin:>3}  ->  {name}{marker}")
            
            else:
                lines.append("  (keine)")
            
            if unassigned:
                lines.append("")
                lines.append("NICHT ZUGEWIESEN (kein freier Pin mehr im Standard-Pool!):")
                for item in unassigned:
                    lines.append(f"  - {item}")
                lines.append("Bitte groesseren Controller (z.B. Arduino Mega) waehlen")
                lines.append("oder Pin-Pool im Generator erweitern.")
            return "\n".join(lines) + "\n"
        def write_project_to_disk(result: "'FirmwareGenResult'", output_root: "'Path'") -> "'Path'":
            project_dir = output_root / (result.slug); src_dir = project_dir / "src"; src_dir.mkdir(parents=True, exist_ok=True); project_dir / "platformio.ini".write_text(result.platformio_ini, encoding="utf-8"); src_dir / "main.cpp".write_text(result.main_cpp, encoding="utf-8"); project_dir / "PINOUT.txt".write_text(result.pinout_text, encoding="utf-8"); result.project_dir = project_dir
            return project_dir
        def compile_project(project_dir: "'Path'", env_name: "'str'", *, timeout: "'int'") -> "'tuple[bool, str]'":
            command = [sys.executable,
                "-m", "platformio", "run", "-d", str(project_dir), "-e", env_name]
            try:
                proc = subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False)
                output = (proc.stdout or "") + "\n" + (proc.stderr or "").strip()
                return (proc.returncode == 0, output)
            except:
                pass
        def upload_project(project_dir: "'Path'", env_name: "'str'", port: "'str'", *, timeout: "'int'") -> "'tuple[bool, str]'":
            command = [sys.executable,
                "-m", "platformio", "run", "-d", str(project_dir), "-e", env_name, "-t", "upload", "--upload-port", port]
            try:
                proc = subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False)
                output = (proc.stdout or "") + "\n" + (proc.stderr or "").strip()
                return (proc.returncode == 0, output)
            except:
                pass
        def resolve_pico_uf2(project_dir: "'Path'", env_name: "'str'") -> "'Path | None'":
            candidate = project_dir / ".pio" / "build" / env_name / "firmware.uf2"
            if candidate.exists():
                return candidate
        @dataclass
        class ShiftRegisterScanSpec:
            clock_pin: "'int'"
            latch_pin: "'int'"
            data_pin: "'int'"; chip_count: "'int'" = 1
        @dataclass
        class ScannerGenResult:
            controller: "'str'"
            env_name: "'str'"
            platformio_ini: "'str'"
            main_cpp: "'str'"
            scanned_pins: "'list[int]'"
            shift_registers: "'list[ShiftRegisterScanSpec]'"; project_dir: "'Path | None'" = None
        def generate_pin_scanner(controller: "'str'", *, shift_registers: "'list[ShiftRegisterScanSpec] | None'") -> "'ScannerGenResult'":
            ctrl = (controller or "pro_micro").strip()
            if ctrl not in _PIN_POOLS:
                ctrl = "pro_micro"
            env_name = _ENV_NAMES[ctrl]
            if not shift_registers:
                shift_registers
            shifters = list([]); reserved = set()
            for sr in shifters:
                reserved.update({sr.clock_pin,
    sr.latch_pin,
    sr.data_pin})
            scanned_pins = [p for p in _PIN_POOLS[ctrl] if not p in reserved]; p = None; p = None; main_cpp = _render_scanner_main_cpp(scanned_pins, shifters)
            
            platformio_ini = _render_platformio_ini(ctrl, env_name)
            return ScannerGenResult(controller=ctrl, env_name=env_name, platformio_ini=platformio_ini, main_cpp=main_cpp, scanned_pins=scanned_pins, shift_registers=shifters)
            
            p = None
        def _render_scanner_main_cpp(scanned_pins: "'list[int]'", shift_registers: "'list[ShiftRegisterScanSpec]'") -> "'str'":
            pin_rows = ",\n".join((f"  {p}" for p in scanned_pins)) or "  // keine direkten Pins"; sr_struct_rows = ",\n".join((f"  {{{sr.clock_pin}, {sr.latch_pin}, {sr.data_pin}, {sr.chip_count}}}" for sr in shift_registers)) or "  // keine Schieberegister"
            return f"/*\n * Auto-generiert: Pin-Scanner (temporaere Diagnose-Firmware).\n * Liest alle sicheren GPIO-Pins per INPUT_PULLUP und optional konfigurierte\n * 74HC165-Schieberegisterketten aus. Meldet jede Zustandsaenderung sofort\n * ueber die serielle Schnittstelle, damit Host-Software (Integration Diag /\n * Pin-Scan-Dialog) beim Tastendruck sofort anzeigen kann, welcher Pin bzw.\n * welches Schieberegister-Bit betroffen ist.\n *\n * Ausgabe-Protokoll (Text, ein Ereignis pro Zeile):\n *   SCAN:READY:<direct_pin_count>:<shift_bit_count>\n *   SCAN:PIN:<pin>:<0|1>      (0 = LOW/gedrueckt, 1 = HIGH/los)\n *   SCAN:BIT:<index>:<0|1>    (Bit-Index in Schieberegisterkette, 0-basiert)\n *\n * ACHTUNG: Diese Firmware ist NUR zum Verkabeln/Zuordnen gedacht. Danach\n * die eigentliche Panel-Firmware aufspielen (Integration Diag -> Firmware\n * bauen), sonst spricht das Panel nicht das Fenix-JSON-Protokoll.\n */\n\n#include <Arduino.h>\n\nstatic const uint8_t DIRECT_PINS[] = {{\n{pin_rows}\n}};\nstatic const uint8_t DIRECT_PIN_COUNT = sizeof(DIRECT_PINS) / sizeof(DIRECT_PINS[0]);\n\nstruct ShiftRegDef {{\n  uint8_t clock_pin;\n  uint8_t latch_pin;\n  uint8_t data_pin;\n  uint8_t chip_count;\n}};\n\nstatic const ShiftRegDef SHIFT_REGS[] = {{\n{sr_struct_rows}\n}};\nstatic const uint8_t SHIFT_REG_COUNT = sizeof(SHIFT_REGS) / sizeof(SHIFT_REGS[0]);\nstatic const uint8_t MAX_SHIFT_BITS = 64;\n\nstatic bool direct_last_state[DIRECT_PIN_COUNT > 0 ? DIRECT_PIN_COUNT : 1] = {{}};\nstatic bool shift_last_state[MAX_SHIFT_BITS] = {{}};\nstatic uint8_t total_shift_bits = 0;\n\nstatic void readShiftRegisters(bool report) {{\n  uint8_t bit_offset = 0;\n  for (uint8_t r = 0; r < SHIFT_REG_COUNT; ++r) {{\n    const ShiftRegDef &sr = SHIFT_REGS[r];\n    digitalWrite(sr.latch_pin, LOW);\n    delayMicroseconds(5);\n    digitalWrite(sr.latch_pin, HIGH);\n    delayMicroseconds(5);\n    for (uint8_t byte_i = 0; byte_i < sr.chip_count; ++byte_i) {{\n      for (int8_t bit_i = 7; bit_i >= 0; --bit_i) {{\n        bool value = digitalRead(sr.data_pin) == HIGH;\n        uint8_t global_bit = bit_offset + (byte_i * 8) + (7 - bit_i);\n        if (global_bit < MAX_SHIFT_BITS) {{\n          if (report && value != shift_last_state[global_bit]) {{\n            Serial.print(F(\"SCAN:BIT:\"));\n            Serial.print(global_bit);\n            Serial.print(F(\":\"));\n            Serial.println(value ? 1 : 0);\n          }}\n          shift_last_state[global_bit] = value;\n        }}\n        digitalWrite(sr.clock_pin, HIGH);\n        delayMicroseconds(2);\n        digitalWrite(sr.clock_pin, LOW);\n      }}\n    }}\n    bit_offset += sr.chip_count * 8;\n  }}\n  total_shift_bits = bit_offset;\n}}\n\nvoid setup() {{\n  Serial.begin(115200);\n  delay(50);\n\n  for (uint8_t i = 0; i < DIRECT_PIN_COUNT; ++i) {{\n    pinMode(DIRECT_PINS[i], INPUT_PULLUP);\n    direct_last_state[i] = digitalRead(DIRECT_PINS[i]) == HIGH;\n  }}\n  for (uint8_t r = 0; r < SHIFT_REG_COUNT; ++r) {{\n    pinMode(SHIFT_REGS[r].clock_pin, OUTPUT);\n    pinMode(SHIFT_REGS[r].latch_pin, OUTPUT);\n    pinMode(SHIFT_REGS[r].data_pin, INPUT);\n    digitalWrite(SHIFT_REGS[r].clock_pin, LOW);\n    digitalWrite(SHIFT_REGS[r].latch_pin, HIGH);\n  }}\n  readShiftRegisters(false);\n\n  Serial.print(F(\"SCAN:READY:\"));\n  Serial.print(DIRECT_PIN_COUNT);\n  Serial.print(F(\":\"));\n  Serial.println(total_shift_bits);\n}}\n\nvoid loop() {{\n  for (uint8_t i = 0; i < DIRECT_PIN_COUNT; ++i) {{\n    bool value = digitalRead(DIRECT_PINS[i]) == HIGH;\n    if (value != direct_last_state[i]) {{\n      direct_last_state[i] = value;\n      Serial.print(F(\"SCAN:PIN:\"));\n      Serial.print(DIRECT_PINS[i]);\n      Serial.print(F(\":\"));\n      Serial.println(value ? 1 : 0);\n    }}\n  }}\n  if (SHIFT_REG_COUNT > 0) {{\n    readShiftRegisters(true);\n  }}\n  delay(15);\n}}\n"
        def write_scanner_to_disk(result: "'ScannerGenResult'", output_root: "'Path'") -> "'Path'":
            project_dir = output_root / "_PinScanner"; src_dir = project_dir / "src"; src_dir.mkdir(parents=True, exist_ok=True); project_dir / "platformio.ini".write_text(result.platformio_ini, encoding="utf-8"); src_dir / "main.cpp".write_text(result.main_cpp, encoding="utf-8"); result.project_dir = project_dir
            return project_dir
except:
    pass
