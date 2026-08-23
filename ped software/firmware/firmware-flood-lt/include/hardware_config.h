#pragma once

// =============================================================================
// Fenix FLOOD/INTEG Lighting Panel — Arduino Pro Micro
// Controls: FLOOD LT (Capt), INTEG LT, FLOOD LT (First Officer)
//
// Pinout EXAKT nach Referenz CPT_DOOR.ino (M. Quatember) — gleiche PCB-Familie:
//   74HC595/5916 LED-Treiber : LATCH=14, CLOCK=15, DATA=16
//   Backlight PWM            : Pin 9  (active-HIGH, hoher Duty = hell)
//   Potis                    : A0/A1/A2
// =============================================================================

#define PANEL_NAME "FLOOD-LT"
#define FW_VERSION "1.2"

// ---- Output Shift-Register / LED-Treiber (Backlight-Enable) -----------------
// Referenz: PIN_LED_LATCH=14, PIN_LED_CLOCK=15, PIN_LED_DATA=16
#define OS_LATCH_PIN 14
#define OS_CLOCK_PIN 15
#define OS_DATA_PIN 16
#define OS_NUM_BITS 8

// ---- PWM-Backlight (Integral-Beleuchtung des Panels) ------------------------
// Referenz: PIN_BACKLIGHT_PWM=9, analogWrite(level) -> hoher Wert = hell.
#define PIN_BACKLIGHT_BRT 9
#define DEFAULT_BACKLIGHT_PWM 0
// true  = active-low  (hohe Helligkeit = niedriges Duty)
// false = active-high (hohe Helligkeit = hohes Duty) -> Referenz CPT_DOOR
#define BACKLIGHT_ACTIVE_LOW false

// ---- Analog-Potis -----------------------------------------------------------
// Pro Micro Analog-faehige Pins: A0=18, A1=19, A2=20, A3=21
#define PIN_ANALOG_FLOOD_CPT 18  // A0  — FLOOD LT Captain
#define PIN_ANALOG_INTEG 19      // A1  — INTEG LT
#define PIN_ANALOG_FLOOD_FO 20   // A2  — FLOOD LT First Officer

#define ANALOG_SENSITIVITY 5
#define ANALOG_MIN_INTERVAL_MS 40

#define LOOP_INTERVAL_MS 8
#define ANALOG_POLL_MS 20

struct AnalogInput {
    uint8_t pin;
    const char *name;
};

// Die "name"-Strings muessen exakt den Mapping-Eintraegen
// (config/mappings/flood_lt.json -> inputs[].device) entsprechen.
static const AnalogInput ANALOG_INPUTS[] = {
    {PIN_ANALOG_FLOOD_CPT, "FLOOD-CPT"},
    {PIN_ANALOG_INTEG, "INTEG"},
    {PIN_ANALOG_FLOOD_FO, "FLOOD-FO"},
};

static const uint8_t ANALOG_INPUT_COUNT =
    sizeof(ANALOG_INPUTS) / sizeof(ANALOG_INPUTS[0]);
