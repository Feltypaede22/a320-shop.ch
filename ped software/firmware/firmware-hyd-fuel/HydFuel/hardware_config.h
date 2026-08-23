#pragma once
#include <stdint.h>

#ifndef HYDFUEL_PANEL_NAME
#define HYDFUEL_PANEL_NAME "Hyd Fuel"
#endif
#ifndef HYDFUEL_FIRMWARE_VERSION
#define HYDFUEL_FIRMWARE_VERSION "1.0"
#endif
#ifndef HYDFUEL_BOARD_SERIAL
#define HYDFUEL_BOARD_SERIAL "E462C0A053436023"
#endif

#ifndef HYDFUEL_FIRMWARE_VERSION
#define HYDFUEL_FIRMWARE_VERSION "1.0"
#endif

typedef struct {
    const char *name;
    uint8_t pin;
} button_def_t;

typedef struct {
    const char *name;
    uint8_t pin;
} pwm_output_def_t;

typedef struct {
    uint8_t latch_pin;
    uint8_t clock_pin;
    uint8_t data_pin;
    uint8_t num_modules;
} shift_register_def_t;

#define BUTTON_COUNT 14
static const button_def_t BUTTONS[BUTTON_COUNT] = {
    { "ENG1 Pump", 0 },
    { "LTKPump1", 1 },
    { "LTKPump2", 2 },
    { "RTKPump2", 10 },
    { "RTKPump1", 11 },
    { "CTRTKPump2", 12 },
    { "Mode Sel", 13 },
    { "CTRTKPump1", 14 },
    { "XFeed", 20 },
    { "ELEC2Pump", 21 },
    { "ENG2Pump", 22 },
    { "ELECPump", 26 },
    { "PTU", 27 },
    { "Rat Man", 28 },
};

#define PWM_OUTPUT_COUNT 2
static const pwm_output_def_t PWM_OUTPUTS[PWM_OUTPUT_COUNT] = {
    { "Backlight Brt", 15 },
    { "Annunciator Brt", 19 },
};

static const shift_register_def_t SHIFT_REGISTER = {
    18, 17, 16, 4
};
#define SHIFT_REGISTER_BITS (32)
