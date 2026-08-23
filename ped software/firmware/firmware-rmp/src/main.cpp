#include <Arduino.h>
#include <ArduinoJson.h>

#include "encoder.h"
#include "hardware_config.h"
#include "max7219_display.h"
#include "shift_register.h"

static Max7219Display display(MAX_DIN_PIN, MAX_CLK_PIN, MAX_CS_PIN, MAX_MODULES);
static OutputShiftRegister os_leds(OS_LATCH_PIN, OS_CLOCK_PIN, OS_DATA_PIN, OS_NUM_BITS);
static InputShiftRegister is_keys(IS_LATCH_PIN, IS_CLOCK_PIN, IS_DATA_PIN, IS_NUM_BITS);
static HalfStepEncoder enc_inner(ENC_IN_A_PIN, ENC_IN_B_PIN);
static HalfStepEncoder enc_outer(ENC_OUT_A_PIN, ENC_OUT_B_PIN);

static uint32_t desired_led_state = 0;
static bool desired_ils_led = false;
static bool desired_mls_led = false;
static uint8_t desired_brightness = 0;

static uint32_t is_last_state = 0;
static uint32_t is_debounce_state = 0;
static uint32_t is_changed_at_ms = 0;
static uint32_t is_reported_state = 0;
static bool splash_active = true;
static uint32_t splash_started_ms = 0;
static uint32_t last_encoder_event_ms = 0;
static uint32_t last_enc_send_inner_ms = 0;
static uint32_t last_enc_send_outer_ms = 0;

static char serial_line[160];
static uint8_t serial_len = 0;

// Portiert aus RMP.ino applyLEDOutputs() — Shift direkt, nur ILS/MLS auf PCB 1.2 invertiert
static void applyLedOutputs() {
    os_leds.write(desired_led_state);

    bool ils_out = desired_ils_led;
    bool mls_out = desired_mls_led;
#if PCB_IS_12
    ils_out = !ils_out;
    mls_out = !mls_out;
#endif
    digitalWrite(PIN_ILS_SEL, ils_out ? HIGH : LOW);
    digitalWrite(PIN_MLS_SEL, mls_out ? HIGH : LOW);
    analogWrite(PIN_BACKLIGHT_BRT, desired_brightness);
}

static void sendJsonKey(uint8_t bit, bool pressed) {
    Serial.print(F("{\"device\":\"IS-Keys:"));
    Serial.print(bit);
    Serial.print(F("\",\"state\":"));
    Serial.print(pressed ? 1 : 0);
    Serial.println(F("}"));
}

static void sendJsonEncoder(const char *name, int8_t direction) {
    Serial.print(F("{\"device\":\""));
    Serial.print(name);
    Serial.print(F("\",\"dir\":"));
    Serial.print(direction);
    Serial.println(F("}"));
}

static void sendReady() {
    Serial.print(F("{\"status\":\"ready\",\"panel\":\""));
    Serial.print(PANEL_NAME);
    Serial.print(F("\",\"inputs\":"));
    Serial.print(IS_NUM_BITS);
    Serial.println(F("}"));
}

static void clearSplash() {
    splash_active = false;
    display.clear();
}

static void scanKeys(uint32_t now_ms) {
    if (last_encoder_event_ms != 0 &&
        (now_ms - last_encoder_event_ms) < KEY_SUPPRESS_AFTER_ENC_MS) {
        return;
    }

    uint32_t raw = is_keys.read();
    if (raw != is_debounce_state) {
        is_debounce_state = raw;
        is_changed_at_ms = now_ms;
    }

    if ((now_ms - is_changed_at_ms) < DEBOUNCE_MS) {
        return;
    }

    if (is_debounce_state == is_last_state) {
        return;
    }

    uint32_t changed = is_last_state ^ is_debounce_state;
    for (uint8_t bit = 0; bit < IS_NUM_BITS; ++bit) {
        uint32_t mask = 1UL << bit;
        if (!(changed & mask)) {
            continue;
        }
        bool pressed = (is_debounce_state & mask) != 0;
        bool was_reported_pressed = (is_reported_state & mask) != 0;
        if (pressed && !was_reported_pressed) {
            sendJsonKey(bit, true);
            is_reported_state |= mask;
        } else if (!pressed && was_reported_pressed) {
            sendJsonKey(bit, false);
            is_reported_state &= ~mask;
        }
    }
    is_last_state = is_debounce_state;
}

static void handleSerialCommand(const char *line) {
    StaticJsonDocument<192> doc;
    DeserializationError err = deserializeJson(doc, line);
    if (err) {
        return;
    }

    if (doc.containsKey("splash")) {
        if (doc["splash"].as<int>() == 0) {
            clearSplash();
        }
        return;
    }

    if (doc.containsKey("sr")) {
        desired_led_state = doc["sr"].as<uint32_t>();
        applyLedOutputs();
        return;
    }

    if (doc.containsKey("disp")) {
        if (splash_active) {
            return;
        }
        uint8_t module = doc["disp"].as<uint8_t>();
        const char *text = doc["text"] | "";
        display.showText(module, text, false);
        return;
    }

    if (!doc.containsKey("device")) {
        return;
    }

    const char *device = doc["device"];
    int state = doc["state"] | 0;

    if (strcmp(device, "MLS_SEL") == 0) {
        desired_mls_led = state != 0;
        applyLedOutputs();
    } else if (strcmp(device, "ILS_SEL") == 0) {
        desired_ils_led = state != 0;
        applyLedOutputs();
    } else if (strcmp(device, "Backlight_BRT") == 0) {
        desired_brightness = constrain(state, 0, 255);
        applyLedOutputs();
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

    pinMode(PIN_MLS_SEL, OUTPUT);
    pinMode(PIN_ILS_SEL, OUTPUT);
    pinMode(PIN_BACKLIGHT_BRT, OUTPUT);

    display.begin(MAX_BRIGHTNESS);
    os_leds.begin();
    is_keys.begin();
    enc_inner.begin();
    enc_outer.begin();

    // Alle LEDs aus (wie RMP.ino setLEDState(0x0000, false, false, 0))
    desired_led_state = 0;
    desired_ils_led = false;
    desired_mls_led = false;
    desired_brightness = 0;
    applyLedOutputs();

    splash_active = true;
    splash_started_ms = millis();
    display.showSplashExplicit(SPLASH_LEFT, SPLASH_RIGHT);

    is_last_state = is_keys.read();
    is_debounce_state = is_last_state;
    is_reported_state = 0;

    sendReady();
}

void loop() {
    uint32_t now_ms = millis();
    static uint32_t last_loop_ms = 0;
    static uint32_t last_ready_ms = 0;

    pollSerial();

    if (now_ms - last_ready_ms >= 3000) {
        sendReady();
        last_ready_ms = now_ms;
    }

    if (splash_active && (now_ms - splash_started_ms) >= SPLASH_MS) {
        clearSplash();
    }

    int8_t direction = 0;
    if (enc_inner.poll(direction)) {
        if (last_enc_send_inner_ms == 0 ||
            (now_ms - last_enc_send_inner_ms) >= ENCODER_SEND_MIN_MS) {
            sendJsonEncoder("Freq_SEL", direction);
            last_enc_send_inner_ms = now_ms;
            last_encoder_event_ms = now_ms;
        }
    }
    direction = 0;
    if (enc_outer.poll(direction)) {
        if (last_enc_send_outer_ms == 0 ||
            (now_ms - last_enc_send_outer_ms) >= ENCODER_SEND_MIN_MS) {
            sendJsonEncoder("Freq_SEL-B", direction);
            last_enc_send_outer_ms = now_ms;
            last_encoder_event_ms = now_ms;
        }
    }

    if (now_ms - last_loop_ms < LOOP_INTERVAL_MS) {
        return;
    }
    last_loop_ms = now_ms;

    scanKeys(now_ms);
}
