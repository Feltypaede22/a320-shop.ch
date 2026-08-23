/**
 * Overhead Light Panel – Firmware-Skelett (nicht produktionsreif).
 *
 * Trennung:
 *  - InputScanner: zeitbasiertes Polling / Debounce (kein delay)
 *  - EventQueue: Edge-Events → Serial JSON
 *  - Serial RX: LED/PWM Desired-State vom Hub
 *
 * Angelehnt an firmware-flood-lt (millis-Polling, JSON, kein Blocking).
 */

#include <Arduino.h>
#include <avr/wdt.h>

// Caterina-Bootloader WDT (wie Flood-LT)
uint8_t mcusr_mirror __attribute__((section(".noinit")));
void early_wdt_disable(void) __attribute__((naked, used, section(".init3")));
void early_wdt_disable(void) {
    mcusr_mirror = MCUSR;
    MCUSR = 0;
    wdt_disable();
}

#ifndef PANEL_NAME
#define PANEL_NAME "OHP_EXT_LT"
#endif
#ifndef FW_VERSION
#define FW_VERSION "0.1.0-template"
#endif

static const uint8_t MAX_INPUTS = 16;
static const uint16_t INPUT_POLL_MS = 5;
static const uint16_t DEBOUNCE_MS = 25;

struct DigitalInput {
    uint8_t pin;
    const char *name;
    bool active_low;
    bool stable;
    bool raw;
    uint32_t last_change_ms;
};

// --- Beispiel-Pins (an Hardware anpassen) ---
static DigitalInput g_inputs[] = {
    {2, "BEACON", true, false, false, 0},
    {3, "SEATBELTS", true, false, false, 0},
    // weitere Schalter…
};
static const uint8_t g_input_count =
    sizeof(g_inputs) / sizeof(g_inputs[0]);

static uint32_t g_last_poll_ms = 0;
static char g_line[192];
static uint8_t g_line_len = 0;

static void sendReady() {
    Serial.print(F("{\"status\":\"ready\",\"panel\":\""));
    Serial.print(PANEL_NAME);
    Serial.print(F("\",\"fw\":\""));
    Serial.print(FW_VERSION);
    Serial.println(F("\"}"));
}

static void emitEdge(const char *name, bool on) {
    Serial.print(F("{\"device\":\""));
    Serial.print(name);
    Serial.print(F("\",\"value\":"));
    Serial.print(on ? 1 : 0);
    Serial.println(F("}"));
}

/** Nicht-blockierendes Debounce-Polling. */
static void pollInputs(uint32_t now_ms) {
    if ((now_ms - g_last_poll_ms) < INPUT_POLL_MS) {
        return;
    }
    g_last_poll_ms = now_ms;

    for (uint8_t i = 0; i < g_input_count; ++i) {
        DigitalInput &in = g_inputs[i];
        bool level = digitalRead(in.pin) == HIGH;
        bool pressed = in.active_low ? !level : level;

        if (pressed != in.raw) {
            in.raw = pressed;
            in.last_change_ms = now_ms;
            continue;
        }
        if (pressed == in.stable) {
            continue;
        }
        if ((now_ms - in.last_change_ms) < DEBOUNCE_MS) {
            continue;
        }
        in.stable = pressed;
        emitEdge(in.name, in.stable);
    }
}

/** RX vom Hub: LED-Befehle – kurz parsen, Desired-State setzen. */
static void handleLine(const char *line) {
    if (strncmp(line, "REQ", 3) == 0 || strncmp(line, "VER", 3) == 0) {
        sendReady();
        return;
    }
    // Minimal: {"brightness":180} – volle JSON-Lib optional wie Flood-LT
    (void)line;
}

static void pollSerial() {
    while (Serial.available() > 0) {
        char c = (char)Serial.read();
        if (c == '\n' || c == '\r') {
            if (g_line_len > 0) {
                g_line[g_line_len] = 0;
                handleLine(g_line);
                g_line_len = 0;
            }
            continue;
        }
        if (g_line_len + 1 < sizeof(g_line)) {
            g_line[g_line_len++] = c;
        } else {
            g_line_len = 0;
        }
    }
}

void setup() {
    Serial.begin(115200);
    for (uint8_t i = 0; i < g_input_count; ++i) {
        pinMode(g_inputs[i].pin, INPUT_PULLUP);
        bool level = digitalRead(g_inputs[i].pin) == HIGH;
        bool pressed = g_inputs[i].active_low ? !level : level;
        g_inputs[i].raw = pressed;
        g_inputs[i].stable = pressed;
    }
    delay(50);  // nur einmalig beim Boot – nicht im loop
    sendReady();
    for (uint8_t i = 0; i < g_input_count; ++i) {
        emitEdge(g_inputs[i].name, g_inputs[i].stable);
    }
}

void loop() {
    const uint32_t now = millis();
    pollInputs(now);
    pollSerial();
    // optional: applyOutputs() wenn Desired-State geändert
}
