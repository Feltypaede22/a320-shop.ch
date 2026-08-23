#pragma once

// =============================================================================
// Fenix PED WXR — Arduino Pro Micro (CTRL-WXR.mfmc / PED-Fenix_WXR.mfproj)
// =============================================================================

#define PANEL_NAME "PED-WXR"
#define FW_VERSION "1.9"

#define OS_LATCH_PIN 4
#define OS_CLOCK_PIN 5
#define OS_DATA_PIN 6
#define OS_NUM_BITS 8

#define PIN_BACKLIGHT_BRT 3
#define DEFAULT_BACKLIGHT_PWM 0

// PCB: Gain/Tilt physisch getauscht (Pin 9=Gain, 8=Tilt)
#define PIN_ANALOG_GAIN 9
#define PIN_ANALOG_TILT 8
#define ANALOG_SENSITIVITY 5
#define ANALOG_MIN_INTERVAL_MS 40

#define DEBOUNCE_MS 25
#define LOOP_INTERVAL_MS 8
#define ANALOG_POLL_MS 20
#define SELECTOR_SNAPSHOT_MS 300

// active_low: true = Stellung aktiv bei GND (INPUT_PULLUP) — Standard MobiFlight
struct DirectButton {
    uint8_t pin;
    const char *name;
    bool active_low;
    bool is_selector;
};

static const DirectButton DIRECT_BUTTONS[] = {
    {2, "MultiScan-MAN", true, true},
    {7, "MultiScan-AUTO", true, true},
    {10, "MAP", true, false},
    {14, "WX+T", true, false},
    {15, "WX", true, false},
    {16, "TURB", true, false},
    {19, "SYS-1", true, true},
    {18, "SYS-2", true, true},
    {20, "PWS-Auto", true, false},
    {21, "GCS-Auto", true, true},
};

static const uint8_t DIRECT_BUTTON_COUNT =
    sizeof(DIRECT_BUTTONS) / sizeof(DIRECT_BUTTONS[0]);

struct AnalogInput {
    uint8_t pin;
    const char *name;
};

static const AnalogInput ANALOG_INPUTS[] = {
    {PIN_ANALOG_GAIN, "Gain"},
    {PIN_ANALOG_TILT, "Tilt"},
};

static const uint8_t ANALOG_INPUT_COUNT =
    sizeof(ANALOG_INPUTS) / sizeof(ANALOG_INPUTS[0]);
