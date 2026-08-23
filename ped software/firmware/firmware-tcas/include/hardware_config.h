#pragma once

#define PANEL_NAME "ATC-TCAS"
#define FW_VERSION "2.26"

// MAX7219 transponder display (4 digits) — MobiFlight LedDisplay: Din=1 Clk=2 CS=0
// Hinweis: kein Shift-Register; DIN=Data, CLK=Clock, CS=Chip-Select (nicht „Latch“)
#define MAX_DIN_PIN 1
#define MAX_CLK_PIN 2
#define MAX_CS_PIN 0
#define MAX_MODULES 1
#define MAX_DIGITS_PER_MODULE 4
#define MAX_BRIGHTNESS 15

// Output shift register (backlight labels)
#define OS_LATCH_PIN 4
#define OS_CLOCK_PIN 5
#define OS_DATA_PIN 6
#define OS_NUM_MODULES 1
#define OS_NUM_BITS (OS_NUM_MODULES * 8)

// Input shift register (TCAS / keypad)
#define IS_LATCH_PIN 21
#define IS_CLOCK_PIN 20
#define IS_DATA_PIN 19
#define IS_NUM_MODULES 2
#define IS_NUM_BITS (IS_NUM_MODULES * 8)

#define PIN_BACKLIGHT_BRT 3
#define PIN_LED_ATC_FAIL 7

#define DEBOUNCE_MS 55
#define LOOP_INTERVAL_MS 8
#define BOOT_SIGNATURE_MS 1200
#define HOST_DISPLAY_REFRESH_MS 100
#define DEFAULT_BACKLIGHT_PWM 200
#define DEFAULT_DISPLAY_BRIGHTNESS 12

// Lokales Setup-Menü (nur ohne MSFS): 4× Taste „0“ schnell = 00+00
#define SETTINGS_ZERO_PRESS_COUNT 4
#define SETTINGS_ZERO_GAP_MS 600
#define SETTINGS_ZERO_WINDOW_MS 2500
#define SETTINGS_LED_TEST_MS 300
#define HOST_LINK_TIMEOUT_MS 15000

#define BIT_KEYPAD_0 8
#define BIT_KEYPAD_1 9
#define BIT_KEYPAD_2 10

#define EEPROM_ADDR_MAGIC 0
#define EEPROM_ADDR_DISP_BRT 1
#define EEPROM_MAGIC 0xA7

static const char BOOT_SIGNATURE_TEXT[] = "ONLI";

struct DirectButton {
    uint8_t pin;
    const char *name;
};

static const DirectButton DIRECT_BUTTONS[] = {
    {8, "ALT_RPTG_OFF"},
    {9, "ALT_RPTG_ON"},
    {10, "XPDR_1"},
    {14, "IDENT"},
    {15, "MS_AUTO"},
    {16, "CLR"},
    {18, "MS_STBY"},
};

static const uint8_t DIRECT_BUTTON_COUNT =
    sizeof(DIRECT_BUTTONS) / sizeof(DIRECT_BUTTONS[0]);
