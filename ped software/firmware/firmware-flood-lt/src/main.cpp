#include <Arduino.h>
#include <avr/wdt.h>
#include <avr/io.h>

#include <ArduinoJson.h>

// Caterina Bootloader aktiviert WDT (15ms) vor dem Sprung zur App.
// USBDevice.attach() in main() dauert laenger -> WDT feuert -> Bootloop.
// Fix: WDT in .init3 deaktivieren (laeuft vor main() und USBDevice.attach()).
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

static uint8_t desired_led_state = 0;       // Backlight-Enable (Shift-Register)
static uint8_t desired_brightness = 0;      // Backlight PWM (0..255 logisch)

static int last_analog_raw[ANALOG_INPUT_COUNT] = {};
static uint32_t last_analog_poll_ms = 0;
static uint32_t last_analog_send_ms[ANALOG_INPUT_COUNT] = {};

static char serial_line[256];
static uint8_t serial_len = 0;

static void applyOutputs() {
    os_leds.write(desired_led_state);
    uint8_t duty;
    if (BACKLIGHT_ACTIVE_LOW) {
        // active-low: hohe Helligkeit = niedriges Duty.
        duty = (desired_brightness == 0) ? 255 : (uint8_t)(255 - desired_brightness);
    } else {
        // active-high: hohe Helligkeit = hohes Duty.
        duty = desired_brightness;
    }
    analogWrite(PIN_BACKLIGHT_BRT, duty);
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
    Serial.print(ANALOG_INPUT_COUNT);
    Serial.println(F("}"));
}

static void reportInitialAnalogState() {
    for (uint8_t index = 0; index < ANALOG_INPUT_COUNT; ++index) {
        int raw = analogRead(ANALOG_INPUTS[index].pin);
        last_analog_raw[index] = raw;
        sendJsonAnalog(ANALOG_INPUTS[index].name, raw);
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

#ifdef FLOOD_LT_DISCOVERY
// ---- Pin-Discovery -----------------------------------------------------------
// Streamt alle analogfaehigen Pro-Micro-Pins. Knopf drehen -> Pin mit grosser
// Aenderung ist der gesuchte Poti-Pin. Mapping danach in hardware_config.h.
static const uint8_t DISCOVERY_PINS[] = {18, 19, 20, 21, 4, 6, 8, 9, 10};  // A0..A3, A6..A10
static const uint8_t DISCOVERY_PIN_COUNT =
    sizeof(DISCOVERY_PINS) / sizeof(DISCOVERY_PINS[0]);
static int discovery_base[DISCOVERY_PIN_COUNT] = {};

void setup() {
    Serial.begin(115200);
    uint32_t usb_wait = millis();
    while (!Serial && (millis() - usb_wait) < 2000) {}
    delay(50);
    for (uint8_t i = 0; i < DISCOVERY_PIN_COUNT; ++i) {
        discovery_base[i] = analogRead(DISCOVERY_PINS[i]);
    }
    Serial.println(F("{\"status\":\"discovery\",\"panel\":\"FLOOD-LT\"}"));
}

void loop() {
    for (uint8_t i = 0; i < DISCOVERY_PIN_COUNT; ++i) {
        int raw = analogRead(DISCOVERY_PINS[i]);
        if (abs(raw - discovery_base[i]) > 30) {
            discovery_base[i] = raw;
            Serial.print(F("PIN A"));
            Serial.print(i);          // logischer Analog-Index (A0..)
            Serial.print(F(" (D"));
            Serial.print(DISCOVERY_PINS[i]);  // digitaler Pin-Name
            Serial.print(F(") = "));
            Serial.println(raw);
        }
    }
    delay(40);
}
#else

void setup() {
    Serial.begin(115200);
    // Warte max 2s auf USB-Host-Verbindung (Pro Micro USB CDC stabilisieren)
    uint32_t usb_wait = millis();
    while (!Serial && (millis() - usb_wait) < 2000) {}
    delay(50);

    pinMode(PIN_BACKLIGHT_BRT, OUTPUT);
    os_leds.begin();

    desired_led_state = 0;
    desired_brightness = DEFAULT_BACKLIGHT_PWM;
    applyOutputs();

    for (uint8_t index = 0; index < ANALOG_INPUT_COUNT; ++index) {
        last_analog_raw[index] = analogRead(ANALOG_INPUTS[index].pin);
    }

    delay(20);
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

    scanAnalogInputs(now_ms);
}
#endif  // FLOOD_LT_DISCOVERY
