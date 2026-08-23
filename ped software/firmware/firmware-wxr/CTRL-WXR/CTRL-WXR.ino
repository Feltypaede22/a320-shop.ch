/*
 * Fenix PED WXR — Arduino Pro Micro
 * Board: SparkFun Pro Micro 5V/16MHz (Arduino Leonardo kompatibel)
 *
 * Quelle: CTRL-WXR.mfmc + PED-Fenix_WXR.mfproj
 * Serial: 115200 Baud, JSON-Zeilen (kompatibel mit Panel Hub)
 */

#include <ArduinoJson.h>
#include <EEPROM.h>
#include <avr/wdt.h>
#include "eeprom_sn_v3.h"

// =============================================================================
// KONFIGURATION
// =============================================================================

#define PANEL_NAME "PED-WXR"
#define FW_VERSION "1.3"
static const char PANEL_SN_PREFIX[] = "WXR-";
static char CFG_SERIAL_NUMBER[10] = "";
const int EEPROM_SN_BASE = 10;

// Shift-Register Ausgang (LEDs / Backlight-Kanaele)
#define OS_LATCH_PIN 4
#define OS_CLOCK_PIN 5
#define OS_DATA_PIN  6
#define OS_NUM_BITS  8

// Backlight PWM-Pin  (1-254 = an, 0 und 255 = aus)
#define PIN_BACKLIGHT_BRT 3
#define DEFAULT_BACKLIGHT_PWM 180  // Startup-Helligkeit

// Analoge Encoder  — gemaess hardware_config.h: Gain=Pin9, Tilt=Pin8
#define PIN_ANALOG_GAIN 9
#define PIN_ANALOG_TILT 8
#define ANALOG_SENSITIVITY 5

#define DEBOUNCE_MS      25
#define LOOP_INTERVAL_MS  8
#define ANALOG_POLL_MS   20

struct DirectButton {
  uint8_t    pin;
  const char *name;
};

static const DirectButton DIRECT_BUTTONS[] = {
  {2,  "MultiScan-MAN"},
  {7,  "MultiScan-AUTO"},
  {10, "MAP"},
  {14, "WX+T"},
  {15, "WX"},
  {16, "TURB"},
  {18, "SYS-2"},
  {19, "SYS-1"},
  {20, "PWS-Auto"},
  {21, "GCS-Auto"},
};

static const uint8_t DIRECT_BUTTON_COUNT =
  sizeof(DIRECT_BUTTONS) / sizeof(DIRECT_BUTTONS[0]);

struct AnalogInput {
  uint8_t    pin;
  const char *name;
};

static const AnalogInput ANALOG_INPUTS[] = {
  {PIN_ANALOG_GAIN, "Gain"},
  {PIN_ANALOG_TILT, "Tilt"},
};

static const uint8_t ANALOG_INPUT_COUNT =
  sizeof(ANALOG_INPUTS) / sizeof(ANALOG_INPUTS[0]);

// =============================================================================
// Shift-Register Ausgang
// =============================================================================

class OutputShiftRegister {
 public:
  OutputShiftRegister(uint8_t latch, uint8_t clock, uint8_t data, uint8_t bits)
      : latch_pin_(latch), clock_pin_(clock), data_pin_(data), num_bits_(bits) {}

  void begin() {
    pinMode(latch_pin_, OUTPUT);
    pinMode(clock_pin_, OUTPUT);
    pinMode(data_pin_, OUTPUT);
    digitalWrite(latch_pin_, LOW);
    digitalWrite(clock_pin_, LOW);
    digitalWrite(data_pin_, LOW);
    write(0);
  }

  void write(uint32_t value) {
    digitalWrite(latch_pin_, LOW);
    shiftOut(data_pin_, clock_pin_, MSBFIRST, static_cast<uint8_t>(value & 0xFF));
    digitalWrite(latch_pin_, HIGH);
  }

 private:
  uint8_t latch_pin_;
  uint8_t clock_pin_;
  uint8_t data_pin_;
  uint8_t num_bits_;
};

// =============================================================================
// Laufzeit
// =============================================================================

static OutputShiftRegister os_leds(OS_LATCH_PIN, OS_CLOCK_PIN, OS_DATA_PIN, OS_NUM_BITS);

// Beim Start alle 8 Kanaele an (Backlight-Chip: 0xFF = alle Kanaele aktiv)
static uint8_t desired_led_state  = 0xFF;
static uint8_t desired_brightness = 0;

static bool     direct_last_state[DIRECT_BUTTON_COUNT]     = {};
static bool     direct_debounce_state[DIRECT_BUTTON_COUNT] = {};
static uint32_t direct_changed_at_ms[DIRECT_BUTTON_COUNT]  = {};
static bool     direct_reported_state[DIRECT_BUTTON_COUNT] = {};

static int      last_analog_raw[ANALOG_INPUT_COUNT] = {};
static uint32_t last_analog_poll_ms                 = 0;

static char    serial_line[256];
static uint8_t serial_len = 0;

static void applyOutputs() {
  os_leds.write(desired_led_state);
  // Backlight: state 1–254 direkt als PWM (hoher Wert = hell). 0 = aus.
  // Nicht wie TCAS invertieren — WXR-Treiber / README-Beispiel state=180.
  if (desired_brightness == 0) {
    analogWrite(PIN_BACKLIGHT_BRT, 0);
  } else {
    analogWrite(PIN_BACKLIGHT_BRT, desired_brightness);
  }
}

static void sendJsonButton(const char *name, bool pressed) {
  Serial.print(F("{\"device\":\""));
  Serial.print(name);
  Serial.print(F("\",\"state\":"));
  Serial.print(pressed ? 1 : 0);
  Serial.println(F("}"));
}

static void sendJsonAnalog(const char *name, int value) {
  Serial.print(F("{\"device\":\""));
  Serial.print(name);
  Serial.print(F("\",\"value\":"));
  Serial.print(value);
  Serial.println(F("}"));
}

static void sendIdentLine() {
  Serial.print(F("IDENT:"));
  Serial.print(PANEL_NAME);
  Serial.print(F(", v"));
  Serial.print(FW_VERSION);
  eeprom_sn_append_ident(PANEL_SN_PREFIX, CFG_SERIAL_NUMBER);
  Serial.println(F(";"));
}

static void sendReady() {
  Serial.print(F("{\"status\":\"ready\",\"panel\":\""));
  Serial.print(PANEL_NAME);
  Serial.print(F("\",\"fw\":\""));
  Serial.print(FW_VERSION);
  Serial.print(F("\",\"inputs\":"));
  Serial.print(DIRECT_BUTTON_COUNT + ANALOG_INPUT_COUNT);
  Serial.println(F("}"));
}

static void reportInitialButtonState() {
  for (uint8_t i = 0; i < DIRECT_BUTTON_COUNT; ++i) {
    bool pressed = digitalRead(DIRECT_BUTTONS[i].pin) == LOW;
    direct_last_state[i]     = pressed;
    direct_debounce_state[i] = pressed;
    direct_reported_state[i] = false;
    if (pressed) {
      sendJsonButton(DIRECT_BUTTONS[i].name, true);
      direct_reported_state[i] = true;
    }
  }
}

static void scanDirectButtons(uint32_t now_ms) {
  for (uint8_t i = 0; i < DIRECT_BUTTON_COUNT; ++i) {
    bool pressed = digitalRead(DIRECT_BUTTONS[i].pin) == LOW;
    if (pressed != direct_debounce_state[i]) {
      direct_debounce_state[i] = pressed;
      direct_changed_at_ms[i]  = now_ms;
    }
    if ((now_ms - direct_changed_at_ms[i]) < DEBOUNCE_MS) continue;
    if (direct_debounce_state[i] == direct_last_state[i]) continue;

    if (direct_debounce_state[i] && !direct_reported_state[i]) {
      sendJsonButton(DIRECT_BUTTONS[i].name, true);
      direct_reported_state[i] = true;
    } else if (!direct_debounce_state[i] && direct_reported_state[i]) {
      sendJsonButton(DIRECT_BUTTONS[i].name, false);
      direct_reported_state[i] = false;
    }
    direct_last_state[i] = direct_debounce_state[i];
  }
}

static void scanAnalogInputs(uint32_t now_ms) {
  if ((now_ms - last_analog_poll_ms) < ANALOG_POLL_MS) return;
  last_analog_poll_ms = now_ms;

  for (uint8_t i = 0; i < ANALOG_INPUT_COUNT; ++i) {
    int raw = analogRead(ANALOG_INPUTS[i].pin);
    if (abs(raw - last_analog_raw[i]) < ANALOG_SENSITIVITY) continue;
    last_analog_raw[i] = raw;
    sendJsonAnalog(ANALOG_INPUTS[i].name, raw);
  }
}

static void sendProbeResponse() {
  sendIdentLine();
  sendReady();
}

static void handleSerialCommand(const char *line) {
  if (strncmp(line, "REQ", 3) == 0 || strncmp(line, "VER", 3) == 0) {
    sendProbeResponse();
    return;
  }

  StaticJsonDocument<192> doc;
  if (deserializeJson(doc, line)) return;

  if (doc["probe"].is<int>()) {
    sendProbeResponse();
    return;
  }

  // SR-Befehl: {"sr": N}  — 0 = alle aus, >0 = alle 8 Kanaele an
  if (doc["sr"].is<int>()) {
    int srVal = doc["sr"].as<int>();
    desired_led_state = (srVal > 0) ? 0xFF : 0x00;
    applyOutputs();
    return;
  }

  if (!doc["device"].is<const char *>()) return;

  const char *device = doc["device"];
  int         state  = doc["state"] | 0;

  // Backlight PWM: 1-254 = an, 0 oder 255 = aus
  if (strcmp(device, "Backlight_Brt") == 0 || strcmp(device, "Backlight_BRT") == 0) {
    int clamped       = constrain(state, 0, 254);
    desired_brightness = (uint8_t)clamped;
    // SR immer 0xFF wenn hell, 0x00 wenn aus
    desired_led_state = (desired_brightness > 0) ? 0xFF : 0x00;
    applyOutputs();
  }
}

static void pollSerial() {
  while (Serial.available() > 0) {
    char c = static_cast<char>(Serial.read());
    if (c == '\n' || c == '\r') {
      if (serial_len > 0) {
        serial_line[serial_len] = '\0';
        handleSerialCommand(serial_line);
        serial_len = 0;
      }
      continue;
    }
    if (serial_len < sizeof(serial_line) - 1) {
      serial_line[serial_len++] = c;
    }
  }
}

void setup() {
  wdt_disable();  // Sicherheitsnetz gegen Boot-Loop nach einem WDT-Reset
  Serial.begin(115200);
  delay(50);
  eeprom_sn_load(EEPROM_SN_BASE, PANEL_SN_PREFIX, CFG_SERIAL_NUMBER, sizeof(CFG_SERIAL_NUMBER));

  pinMode(PIN_BACKLIGHT_BRT, OUTPUT);
  for (uint8_t i = 0; i < DIRECT_BUTTON_COUNT; ++i) {
    pinMode(DIRECT_BUTTONS[i].pin, INPUT_PULLUP);
  }

  os_leds.begin();

  // Startup: alle Kanaele an, Default-Helligkeit
  desired_led_state  = 0xFF;
  desired_brightness = DEFAULT_BACKLIGHT_PWM;
  applyOutputs();

  for (uint8_t i = 0; i < ANALOG_INPUT_COUNT; ++i) {
    last_analog_raw[i] = analogRead(ANALOG_INPUTS[i].pin);
  }

  delay(DEBOUNCE_MS * 2);
  reportInitialButtonState();
  sendProbeResponse();

  // Laufzeit-Watchdog (2026-07-12): WXR hatte bisher KEINEN Watchdog gegen
  // Firmware-Haenger (siehe identisches Problem + Fix in firmware-rmp/
  // RMP.ino). 8s = WDTO_8S (Maximum der AVR-Hardware); loop() hat keine
  // Blockierschleifen >8s, daher ist der volle Wert sicher.
  wdt_enable(WDTO_8S);
}

void loop() {
  wdt_reset();  // Laufzeit-Watchdog quittieren (siehe wdt_enable() in setup())
  uint32_t         now_ms      = millis();
  static uint32_t last_loop_ms = 0;
  static uint32_t last_ready_ms = 0;

  pollSerial();

  if (now_ms - last_ready_ms >= 10000) {
    sendReady();
    last_ready_ms = now_ms;
  }

  if (now_ms - last_loop_ms < LOOP_INTERVAL_MS) return;
  last_loop_ms = now_ms;

  scanDirectButtons(now_ms);
  scanAnalogInputs(now_ms);
}
