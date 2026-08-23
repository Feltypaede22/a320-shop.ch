/*
 * Hyd Fuel Overhead — Panel Hub / MobiFlight-WASM (Fenix LVars)
 *
 * Board: Raspberry Pi Pico (RP2040)
 * Flash: BOOTSEL gedrückt halten → USB → UF2 auf RPI-RP2 kopieren
 *        oder Panel Hub / Pico UF2 flashen
 *
 * Protokoll (115200 USB-CDC):
 *   Host → {"probe":1} / REQ; / VER;
 *   Pico → IDENT:Hyd Fuel, v1.0, SN:...;
 *          {"status":"ready","panel":"Hyd Fuel","buttons":14}
 *   Host → {"sr":12345}  — 32-bit ShiftRegister (Annun LEDs)
 *   Host → {"device":"Backlight Brt","state":200}  — PWM
 *   Pico → {"device":"LTKPump1","state":1}  — Tastendruck
 *
 * Mapping: config/mappings/hyd_fuel.json (aus fenix hyd fuel.mcc)
 */
#include <Arduino.h>

#include "hardware_config.h"
#include "shift_register.h"
#include "usb_protocol.h"

#define DEBOUNCE_MS 8
#define SCAN_MS 1
#define HEARTBEAT_MS 5000

typedef struct {
    bool current;
    bool last_reported;
    uint32_t changed_at_ms;
} button_state_t;

static button_state_t button_states[BUTTON_COUNT];

static void buttons_init(void) {
    for (uint8_t i = 0; i < BUTTON_COUNT; i++) {
        pinMode(BUTTONS[i].pin, INPUT_PULLUP);
        bool pressed = !digitalRead(BUTTONS[i].pin);
        button_states[i].current = pressed;
        button_states[i].last_reported = pressed;
        button_states[i].changed_at_ms = 0;
    }
}

static void buttons_scan(uint32_t now_ms) {
    for (uint8_t i = 0; i < BUTTON_COUNT; i++) {
        bool pressed = !digitalRead(BUTTONS[i].pin);
        button_state_t *state = &button_states[i];

        if (pressed != state->current) {
            state->current = pressed;
            state->changed_at_ms = now_ms;
        }

        if (state->current && !state->last_reported &&
            (now_ms - state->changed_at_ms) >= DEBOUNCE_MS) {
            state->last_reported = true;
            protocol_send_button(BUTTONS[i].name, true);
        } else if (!state->current && state->last_reported &&
                   (now_ms - state->changed_at_ms) >= DEBOUNCE_MS) {
            state->last_reported = false;
            protocol_send_button(BUTTONS[i].name, false);
        }
    }
}

void setup() {
    pinMode(LED_BUILTIN, OUTPUT);
    Serial.begin(115200);

    unsigned long usb_wait = millis();
    while (!Serial && (millis() - usb_wait) < 3000) {
        digitalWrite(LED_BUILTIN, (millis() / 200) % 2);
        delay(10);
    }
    digitalWrite(LED_BUILTIN, LOW);

    buttons_init();
    shift_register_init();
    protocol_init();
    protocol_send_ident();
    protocol_send_ready();

    // Laufzeit-Watchdog (2026-07-12): bisher kein Watchdog gegen Firmware-
    // Haenger -- anders als die ATmega32u4-Panels (RMP/ACP/TCAS/WXR/CPT-DOOR,
    // dort avr/wdt.h) ist dies ein RP2040 (Raspberry Pi Pico), daher die
    // rp2040-eigene Watchdog-API des Arduino-Pico-Cores statt avr/wdt.h.
    // 8000ms als grosszuegiger, aber endlicher Reset-Zeitraum bei einem Haenger.
    rp2040.wdt_begin(8000);
}

void loop() {
    rp2040.wdt_reset();  // Laufzeit-Watchdog quittieren (siehe wdt_begin() in setup())
    uint32_t now = millis();
    static uint32_t last_scan = 0;
    static uint32_t last_heartbeat = 0;

    if (now - last_scan >= SCAN_MS) {
        buttons_scan(now);
        last_scan = now;
    }
    if (Serial && now - last_heartbeat >= HEARTBEAT_MS) {
        protocol_send_ready();
        last_heartbeat = now;
    }
    protocol_poll();
}
