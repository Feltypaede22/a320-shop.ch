#pragma once
/*
 * OHP LIGHT — Pin-Map aus:
 *   Overhead Lights.mfmc  (GPIO / SR Pins)
 *   ovdh ligths fenix.mcc (ExtPin / LVar-Aktionen)  ← User 2025
 *
 * Device-Namen = MobiFlight Button-Namen / InputShifter:N
 */

#include <stdint.h>

#ifndef OHPLIGHT_PANEL_NAME
#define OHPLIGHT_PANEL_NAME "OHP-LIGHT"
#endif
#ifndef OHPLIGHT_FIRMWARE_VERSION
#define OHPLIGHT_FIRMWARE_VERSION "0.3.31"
#endif
#ifndef OHPLIGHT_BOARD_SERIAL
#define OHPLIGHT_BOARD_SERIAL "E4629076D3172C2A"
#endif

#define PIN_NC 255
#define ISR_NC 255

typedef struct {
    const char *name;   // Hub hardware_name
    uint8_t pin;        // Direkt-GPIO oder PIN_NC
    uint8_t isr_bit;    // 74HC165-Bit oder ISR_NC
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

// =============================================================================
// Alle Kontakte als Buttons (wie MobiFlight) — inkl. 2-Pos-Endlagen
// =============================================================================
#define BUTTON_COUNT 33
static const button_def_t BUTTONS[BUTTON_COUNT] = {
    // GPIO — Ext LT / Anti-Ice / Land (mfmc)
    { "Eng2 Anti Ice", 0, ISR_NC },
    { "Eng1 Anti Ice", 1, ISR_NC },
    { "Wing Anti Ice", 2, ISR_NC },
    { "Strobe Off", 3, ISR_NC },
    { "Strobe On", 4, ISR_NC },
    { "Beacon On", 6, ISR_NC },
    { "Wing On", 7, ISR_NC },
    { "Runway TO", 9, ISR_NC },
    { "L Land On", 10, ISR_NC },
    { "Nav Logo On", 11, ISR_NC },
    { "R Land On", 13, ISR_NC },
    { "Nose Off", 14, ISR_NC },
    { "Nose On", 15, ISR_NC },
    { "L Land Retract", 24, ISR_NC },
    { "R Land Retract", 23, ISR_NC },
    // Stby nur ISR — GP21 feuerte bei Pot-Drehung (Crosstalk)
    { "Stby Compass", PIN_NC, 2 },
    { "Mode Sel", 22, ISR_NC },
    { "Probe Window", PIN_NC, ISR_NC },
    // ManVS Up=ISR10 (neben Emer-Arm Bit9 → Crosstalk!). Dn nicht auf GP27 —
    // GP27 = Integ-Pot (Schema Mega A4 → Pico ADC1).
    { "Man VS Ctl Up", PIN_NC, 10 },
    { "Man VS Ctl Dn", PIN_NC, ISR_NC },

    // InputShifter — empirisch Log 10:20/10:21
    { "APU Master", PIN_NC, 0 },
    { "Ditching", PIN_NC, 3 },
    { "Seatbelt", PIN_NC, 4 },
    { "No Smoking Off", PIN_NC, 5 },
    { "No Smoking On", PIN_NC, 6 },
    { "Emer Exit On", PIN_NC, 8 },
    { "Emer Exit Arm", PIN_NC, 9 },
    { "Dome Brt", PIN_NC, 11 },
    { "Dome Off", PIN_NC, 12 },
    { "Ann Lt", PIN_NC, 13 },
    { "Ann Lt Test", PIN_NC, 14 },
    { "APU Start", PIN_NC, 15 },
};

// Ldg Elev bestätigt auf GP26. Integ: Hunt GP27/GP28 (Pico hat nur ADC 26-28;
// Mega-Schema A4 ist auf diesem Pico-Board ggf. anders verdrahtet).
#define PIN_POT_LDG_ELEV 26
/* Kandidat nach Jumper; Hunt emittiert Integ erst nach integ_bind. */
#define PIN_POT_INTEG_LT 27
#define PIN_POT_INTEG_ALT 28

#define PWM_OUTPUT_COUNT 2
static const pwm_output_def_t PWM_OUTPUTS[PWM_OUTPUT_COUNT] = {
    { "Annunciator Brt", 8 },
    { "Backlight Brt", 5 },
};

#ifndef AN_ACTIVE_LOW
#define AN_ACTIVE_LOW 1
#endif
#ifndef BL_ACTIVE_LOW
#define BL_ACTIVE_LOW 0
#endif

// LED Driver 74HC595
static const shift_register_def_t SHIFT_REGISTER = { 12, 17, 16, 2 };
#define SHIFT_REGISTER_BITS 16

// InputShifter 74HC165
static const shift_register_def_t INPUT_SHIFT_REGISTER = { 19, 18, 20, 2 };
#define INPUT_SHIFT_REGISTER_BITS 16
