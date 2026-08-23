#include <Arduino.h>
#include <avr/wdt.h>
#include <avr/io.h>

#include <ArduinoJson.h>

// Caterina Bootloader aktiviert WDT (15ms) vor dem Sprung zur App.
// USBDevice.attach() in main() dauert länger → WDT feuert → Bootloop.
// Fix: WDT in .init3 deaktivieren — läuft vor main() und vor USBDevice.attach().
uint8_t mcusr_mirror __attribute__((section(".noinit")));
void early_wdt_disable(void) __attribute__((naked, used, section(".init3")));
void early_wdt_disable(void) {
    mcusr_mirror = MCUSR;
    MCUSR = 0;
    wdt_disable();
}

#include "hardware_config.h"
#include "shift_register.h"

static OutputShiftRegister os_leds(OS_LATCH_PIN, OS_CLOCK_PIN, OS_DATA_PIN, OS_NUM_BITS);

static uint8_t desired_led_state = 0;
static uint8_t desired_brightness = 0;

static bool direct_last_state[DIRECT_BUTTON_COUNT] = {};
static bool direct_debounce_state[DIRECT_BUTTON_COUNT] = {};
static uint32_t direct_changed_at_ms[DIRECT_BUTTON_COUNT] = {};
static bool direct_reported_state[DIRECT_BUTTON_COUNT] = {};
static bool selector_snapshot_valid = false;
static bool selector_snapshot_last[5] = {};

static int last_analog_raw[ANALOG_INPUT_COUNT] = {};
static uint32_t last_analog_poll_ms = 0;
static uint32_t last_analog_send_ms[ANALOG_INPUT_COUNT] = {};
static uint32_t last_selector_snapshot_ms = 0;

static char serial_line[256];
static uint8_t serial_len = 0;

static void applyOutputs() {
    os_leds.write(desired_led_state);
    // Backlight ist active-low (wie ATC-TCAS): hohe Helligkeit = niedriges Duty.
    uint8_t duty = (desired_brightness == 0)
                       ? 255
                       : (uint8_t)(255 - desired_brightness);
    analogWrite(PIN_BACKLIGHT_BRT, duty);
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

static void sendReady() {
    Serial.print(F("{\"status\":\"ready\",\"panel\":\""));
    Serial.print(PANEL_NAME);
    Serial.print(F("\",\"fw\":\""));
    Serial.print(FW_VERSION);
    Serial.print(F("\",\"inputs\":"));
    Serial.print(DIRECT_BUTTON_COUNT + ANALOG_INPUT_COUNT);
    Serial.println(F("}"));
}

static bool readButtonPressed(uint8_t index) {
    const DirectButton &button = DIRECT_BUTTONS[index];
    bool level_high = digitalRead(button.pin) == HIGH;
    return button.active_low ? !level_high : level_high;
}

static void collectSelectorStates(bool states[5]) {
    states[0] = readButtonPressed(0);  // MultiScan-MAN  (Pin 2)
    states[1] = readButtonPressed(1);  // MultiScan-AUTO (Pin 7)
    states[2] = readButtonPressed(9);  // GCS-Auto       (Pin 21)
    states[3] = readButtonPressed(6);  // SYS-1          (Pin 19)
    states[4] = readButtonPressed(7);  // SYS-2          (Pin 18)
}

static void sendSelectorSnapshot(const bool states[5], bool force = false) {
    if (!force) {
        bool changed = !selector_snapshot_valid;
        for (uint8_t i = 0; i < 5; ++i) {
            if (states[i] != selector_snapshot_last[i]) {
                changed = true;
                break;
            }
        }
        if (!changed) {
            return;
        }
    }

    for (uint8_t i = 0; i < 5; ++i) {
        selector_snapshot_last[i] = states[i];
    }
    selector_snapshot_valid = true;

    Serial.print(F("{\"wxr_sel\":{\"msc_man\":"));
    Serial.print(states[0] ? 1 : 0);
    Serial.print(F(",\"msc_auto\":"));
    Serial.print(states[1] ? 1 : 0);
    Serial.print(F(",\"gcs\":"));
    Serial.print(states[2] ? 1 : 0);
    Serial.print(F(",\"sys1\":"));
    Serial.print(states[3] ? 1 : 0);
    Serial.print(F(",\"sys2\":"));
    Serial.print(states[4] ? 1 : 0);
    Serial.println(F("}}"));
}

static void reportInitialAnalogState() {
    for (uint8_t index = 0; index < ANALOG_INPUT_COUNT; ++index) {
        int raw = analogRead(ANALOG_INPUTS[index].pin);
        last_analog_raw[index] = raw;
        sendJsonAnalog(ANALOG_INPUTS[index].name, raw);
    }
}

static void reportInitialButtonState() {
    for (uint8_t index = 0; index < DIRECT_BUTTON_COUNT; ++index) {
        bool pressed = readButtonPressed(index);
        direct_last_state[index] = pressed;
        direct_debounce_state[index] = pressed;
        direct_changed_at_ms[index] = millis();
        direct_reported_state[index] = pressed;
        if (DIRECT_BUTTONS[index].is_selector) {
            sendJsonButton(DIRECT_BUTTONS[index].name, pressed);
        } else if (pressed) {
            sendJsonButton(DIRECT_BUTTONS[index].name, true);
            direct_reported_state[index] = true;
        }
    }

    bool selector_states[5] = {};
    collectSelectorStates(selector_states);
    sendSelectorSnapshot(selector_states, true);
}

static void scanDirectButtons(uint32_t now_ms) {
    bool selector_changed = false;

    for (uint8_t index = 0; index < DIRECT_BUTTON_COUNT; ++index) {
        bool pressed = readButtonPressed(index);
        if (pressed != direct_debounce_state[index]) {
            direct_debounce_state[index] = pressed;
            direct_changed_at_ms[index] = now_ms;
        }

        if ((now_ms - direct_changed_at_ms[index]) < DEBOUNCE_MS) {
            continue;
        }

        if (direct_debounce_state[index] == direct_last_state[index]) {
            continue;
        }

        const bool is_selector = DIRECT_BUTTONS[index].is_selector;
        if (direct_debounce_state[index] && !direct_reported_state[index]) {
            sendJsonButton(DIRECT_BUTTONS[index].name, true);
            direct_reported_state[index] = true;
            if (is_selector) {
                selector_changed = true;
            }
        } else if (!direct_debounce_state[index] && direct_reported_state[index]) {
            sendJsonButton(DIRECT_BUTTONS[index].name, false);
            direct_reported_state[index] = false;
            if (is_selector) {
                selector_changed = true;
            }
        }
        direct_last_state[index] = direct_debounce_state[index];
    }

    bool selector_states[5] = {};
    collectSelectorStates(selector_states);
    if (selector_changed || (now_ms - last_selector_snapshot_ms) >= SELECTOR_SNAPSHOT_MS) {
        sendSelectorSnapshot(selector_states);
        last_selector_snapshot_ms = now_ms;
    }
}

static void scanAnalogInputs(uint32_t now_ms) {
    if ((now_ms - last_analog_poll_ms) < ANALOG_POLL_MS) {
        return;
    }
    last_analog_poll_ms = now_ms;

    for (uint8_t index = 0; index < ANALOG_INPUT_COUNT; ++index) {
        int raw = analogRead(ANALOG_INPUTS[index].pin);
        if (abs(raw - last_analog_raw[index]) < ANALOG_SENSITIVITY) {
            continue;
        }
        if ((now_ms - last_analog_send_ms[index]) < ANALOG_MIN_INTERVAL_MS) {
            continue;
        }
        last_analog_raw[index] = raw;
        last_analog_send_ms[index] = now_ms;
        sendJsonAnalog(ANALOG_INPUTS[index].name, raw);
    }
}

static void handleSerialCommand(const char *line) {
    // Feltypaede-style probe: REQ; oder VER;
    if (strncmp(line, "REQ", 3) == 0 || strncmp(line, "VER", 3) == 0) {
        sendReady();
        return;
    }

    StaticJsonDocument<192> doc;
    if (deserializeJson(doc, line)) {
        return;
    }

    // JSON probe: {"probe":1}
    if (doc["probe"].is<int>() || doc.containsKey("probe")) {
        sendReady();
        return;
    }

    if (doc["sr"].is<int>()) {
        desired_led_state = doc["sr"].as<uint8_t>();
        applyOutputs();
        return;
    }

    if (!doc["device"].is<const char *>()) {
        return;
    }

    const char *device = doc["device"];
    int state = doc["state"] | 0;

    if (strcmp(device, "Backlight_Brt") == 0 || strcmp(device, "Backlight_BRT") == 0) {
        desired_brightness = constrain(state, 0, 255);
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
    Serial.begin(115200);
    // Warte max 2s auf USB-Host-Verbindung (Pro Micro USB CDC stabilisieren)
    uint32_t usb_wait = millis();
    while (!Serial && (millis() - usb_wait) < 2000) {}
    delay(50);

    pinMode(PIN_BACKLIGHT_BRT, OUTPUT);

    for (uint8_t index = 0; index < DIRECT_BUTTON_COUNT; ++index) {
        pinMode(DIRECT_BUTTONS[index].pin, INPUT_PULLUP);
    }

    os_leds.begin();

    desired_led_state = 0;
    desired_brightness = DEFAULT_BACKLIGHT_PWM;
    applyOutputs();

    for (uint8_t index = 0; index < ANALOG_INPUT_COUNT; ++index) {
        last_analog_raw[index] = analogRead(ANALOG_INPUTS[index].pin);
    }

    delay(DEBOUNCE_MS * 2);
    reportInitialButtonState();
    reportInitialAnalogState();
    sendReady();
}

void loop() {
    uint32_t now_ms = millis();
    static uint32_t last_loop_ms = 0;
    static uint32_t last_ready_ms = 0;

    pollSerial();

    if (now_ms - last_ready_ms >= 30000) {
        sendReady();
        last_ready_ms = now_ms;
    }

    if (now_ms - last_loop_ms < LOOP_INTERVAL_MS) {
        return;
    }
    last_loop_ms = now_ms;

    scanDirectButtons(now_ms);
    scanAnalogInputs(now_ms);
}
