#pragma once
/*
 * OHP AIR COND / BLEED / PRESS — Fenix Control (ped software)
 *
 * Projekt: C:\Users\skytycoon\Desktop\ped software
 * Board:   Raspberry Pi Pico (RP2040)
 * Mapping: config/mappings/ohp_air_cond.json
 *
 * Alle L:S_OH_PNEUMATIC_* / L:I_OH_PNEUMATIC_* / L:A_OH_PNEUMATIC_*
 * aus fnx-aircraft-320.
 *
 * PIN_NC (255) = noch nicht verdrahtet — Firmware skippt den Pin.
 * Nach Messung: echte GP-Nummer eintragen.
 */

#include <stdint.h>

#ifndef AIRCOND_PANEL_NAME
#define AIRCOND_PANEL_NAME "OHP-AIR-COND"
#endif
#ifndef AIRCOND_FIRMWARE_VERSION
#define AIRCOND_FIRMWARE_VERSION "0.2.0"
#endif
#ifndef AIRCOND_BOARD_SERIAL
#define AIRCOND_BOARD_SERIAL "PICO-AIRCOND-0001"
#endif

#define PIN_NC 255

typedef struct {
    const char *name;       // JSON device name
    const char *lvar;       // Fenix L-Var (ohne L: Prefix in Kommentar)
    uint8_t pin;
} button_def_t;

typedef struct {
    const char *name;
    uint8_t pin;
    uint8_t value;
} rotary_pos_def_t;

typedef struct {
    const char *name;
    const char *lvar;
    uint8_t pin;
} pot_def_t;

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
// Buttons / Korry (S_OH) — Toggle in MSFS via Hub
// =============================================================================
#define BUTTON_COUNT 16
static const button_def_t BUTTONS[BUTTON_COUNT] = {
    // AIR COND Kern
    { "PACK1",              "S_OH_PNEUMATIC_PACK_1",              2 },
    { "PACK2",              "S_OH_PNEUMATIC_PACK_2",              3 },
    { "HOT_AIR",            "S_OH_PNEUMATIC_HOT_AIR",             4 },
    { "ENG1_BLEED",         "S_OH_PNEUMATIC_ENG1_BLEED",          5 },
    { "ENG2_BLEED",         "S_OH_PNEUMATIC_ENG2_BLEED",          6 },
    { "APU_BLEED",          "S_OH_PNEUMATIC_APU_BLEED",           7 },
    { "RAM_AIR",            "S_OH_PNEUMATIC_RAM_AIR",             8 },
    // Ventilation / Cargo
    { "CAB_FANS",           "S_OH_PNEUMATIC_CAB_FANS",            12 },
    { "BLOWER",             "S_OH_PNEUMATIC_BLOWER",              13 },
    { "EXTRACT",            "S_OH_PNEUMATIC_EXTRACT",             20 },
    { "HOT_AIR_AFT_CARGO",  "S_OH_PNEUMATIC_HOT_AIR_AFT_CARGO",   21 },
    { "CARGO_AFT_ISOL",     "S_OH_PNEUMATIC_CARGO_AFT_ISOL_VALVE", 22 },
    // CAB PRESS
    { "PRESS_MODE",         "S_OH_PNEUMATIC_PRESS_MODE",          PIN_NC },
    { "PRESS_MAN",          "S_OH_PNEUMATIC_PRESS_MAN",           PIN_NC },
    { "DITCHING",           "S_OH_PNEUMATIC_DITCHING",            PIN_NC },
    // Anti-Ice (oft benachbartes Panel — mitverdrahten wenn am gleichen Pico)
    { "WING_ANTI_ICE",      "S_OH_PNEUMATIC_WING_ANTI_ICE",       PIN_NC },
};

// ENG Anti-Ice als Extra (falls getrennt verdrahtet)
#define BUTTON_EXTRA_COUNT 2
static const button_def_t BUTTONS_EXTRA[BUTTON_EXTRA_COUNT] = {
    { "ENG1_ANTI_ICE", "S_OH_PNEUMATIC_ENG1_ANTI_ICE", PIN_NC },
    { "ENG2_ANTI_ICE", "S_OH_PNEUMATIC_ENG2_ANTI_ICE", PIN_NC },
};

// =============================================================================
// Pack Flow — LO / NORM / HI  (S_OH_PNEUMATIC_PACK_FLOW: 0/1/2)
// =============================================================================
#define FLOW_POS_COUNT 3
static const rotary_pos_def_t FLOW_POSITIONS[FLOW_POS_COUNT] = {
    { "LO", 9, 0 },
    { "NORM", 10, 1 },
    { "HI", 11, 2 },
};

// =============================================================================
// X-Bleed — SHUT / AUTO / OPEN  (S_OH_PNEUMATIC_XBLEED_SELECTOR: 0/1/2)
// =============================================================================
#define XBLEED_POS_COUNT 3
static const rotary_pos_def_t XBLEED_POSITIONS[XBLEED_POS_COUNT] = {
    { "SHUT", PIN_NC, 0 },
    { "AUTO", PIN_NC, 1 },
    { "OPEN", PIN_NC, 2 },
};

// =============================================================================
// Analog Drehregler (A_OH)
// Pico ADC: GP26/27/28 = A0/A1/A2
// =============================================================================
#define POT_COUNT 5
static const pot_def_t POTS[POT_COUNT] = {
    { "TEMP_CKPT",       "A_OH_PNEUMATIC_COCKPIT_TEMP",    26 },
    { "TEMP_FWD",        "A_OH_PNEUMATIC_FWD_TEMP",        27 },
    { "TEMP_AFT",        "A_OH_PNEUMATIC_AFT_TEMP",        28 },
    { "TEMP_CARGO_AFT",  "A_OH_PNEUMATIC_CARGO_AFT_TEMP",  PIN_NC },
    { "LDG_ELEV",        "A_OH_PNEUMATIC_LDG_ELEV",        PIN_NC },
};

// =============================================================================
// PWM
// =============================================================================
#define PWM_OUTPUT_COUNT 2
static const pwm_output_def_t PWM_OUTPUTS[PWM_OUTPUT_COUNT] = {
    { "Annunciator Brt", 14 },
    { "Backlight Brt", 15 },
};

#ifndef AN_ACTIVE_LOW
#define AN_ACTIVE_LOW 1
#endif
#ifndef BL_ACTIVE_LOW
#define BL_ACTIVE_LOW 0
#endif

// =============================================================================
// Annunciator Shift-Register — 4x 74HC595 = 32 Bit (I_OH)
// =============================================================================
static const shift_register_def_t SHIFT_REGISTER = {
    18, 17, 16, 4
};
#define SHIFT_REGISTER_BITS 32

/*
 * Bit-Map ↔ Fenix Indicator L-Vars (_L = lower/OFF, _U = upper/FAULT)
 * Host baut Maske aus I_OH und sendet {"sr":mask}
 *
 *  0 PACK1_FAULT          I_OH_PNEUMATIC_PACK_1_U
 *  1 PACK1_OFF            I_OH_PNEUMATIC_PACK_1_L
 *  2 PACK2_FAULT          I_OH_PNEUMATIC_PACK_2_U
 *  3 PACK2_OFF            I_OH_PNEUMATIC_PACK_2_L
 *  4 HOT_AIR_FAULT        I_OH_PNEUMATIC_HOT_AIR_U
 *  5 HOT_AIR_OFF          I_OH_PNEUMATIC_HOT_AIR_L
 *  6 ENG1_BLEED_FAULT     I_OH_PNEUMATIC_ENG1_BLEED_U
 *  7 ENG1_BLEED_OFF       I_OH_PNEUMATIC_ENG1_BLEED_L
 *  8 ENG2_BLEED_FAULT     I_OH_PNEUMATIC_ENG2_BLEED_U
 *  9 ENG2_BLEED_OFF       I_OH_PNEUMATIC_ENG2_BLEED_L
 * 10 APU_BLEED_ON         I_OH_PNEUMATIC_APU_BLEED_U  (AVAIL/ON je nach Panel)
 * 11 APU_BLEED_OFF        I_OH_PNEUMATIC_APU_BLEED_L
 * 12 RAM_AIR_ON           I_OH_PNEUMATIC_RAM_AIR_L
 * 13 CAB_FANS_FAULT       I_OH_PNEUMATIC_CAB_FANS_U
 * 14 CAB_FANS_OFF         I_OH_PNEUMATIC_CAB_FANS_L
 * 15 BLOWER_FAULT         I_OH_PNEUMATIC_BLOWER_U
 * 16 BLOWER_OFF           I_OH_PNEUMATIC_BLOWER_L
 * 17 EXTRACT_FAULT        I_OH_PNEUMATIC_EXTRACT_U
 * 18 EXTRACT_OFF          I_OH_PNEUMATIC_EXTRACT_L
 * 19 HOT_AIR_CARGO_FAULT  I_OH_PNEUMATIC_HOT_AIR_AFT_CARGO_U
 * 20 HOT_AIR_CARGO_OFF    I_OH_PNEUMATIC_HOT_AIR_AFT_CARGO_L
 * 21 CARGO_ISOL_FAULT     I_OH_PNEUMATIC_CARGO_AFT_ISOL_VALVE_U
 * 22 CARGO_ISOL_OFF       I_OH_PNEUMATIC_CARGO_AFT_ISOL_VALVE_L
 * 23 PRESS_MODE_FAULT     I_OH_PNEUMATIC_PRESS_MODE_U
 * 24 PRESS_MODE_OFF       I_OH_PNEUMATIC_PRESS_MODE_L
 * 25 DITCHING_ON          I_OH_PNEUMATIC_DITCHING_L
 * 26 WING_AI_FAULT        I_OH_PNEUMATIC_WING_ANTI_ICE_U
 * 27 WING_AI_ON           I_OH_PNEUMATIC_WING_ANTI_ICE_L
 * 28 ENG1_AI_FAULT        I_OH_PNEUMATIC_ENG1_ANTI_ICE_U
 * 29 ENG1_AI_ON           I_OH_PNEUMATIC_ENG1_ANTI_ICE_L
 * 30 ENG2_AI_FAULT        I_OH_PNEUMATIC_ENG2_ANTI_ICE_U
 * 31 ENG2_AI_ON           I_OH_PNEUMATIC_ENG2_ANTI_ICE_L
 */
enum AnnunBit : uint8_t {
    LED_PACK1_FAULT = 0,
    LED_PACK1_OFF = 1,
    LED_PACK2_FAULT = 2,
    LED_PACK2_OFF = 3,
    LED_HOT_AIR_FAULT = 4,
    LED_HOT_AIR_OFF = 5,
    LED_ENG1_BLEED_FAULT = 6,
    LED_ENG1_BLEED_OFF = 7,
    LED_ENG2_BLEED_FAULT = 8,
    LED_ENG2_BLEED_OFF = 9,
    LED_APU_BLEED_ON = 10,
    LED_APU_BLEED_OFF = 11,
    LED_RAM_AIR_ON = 12,
    LED_CAB_FANS_FAULT = 13,
    LED_CAB_FANS_OFF = 14,
    LED_BLOWER_FAULT = 15,
    LED_BLOWER_OFF = 16,
    LED_EXTRACT_FAULT = 17,
    LED_EXTRACT_OFF = 18,
    LED_HOT_AIR_CARGO_FAULT = 19,
    LED_HOT_AIR_CARGO_OFF = 20,
    LED_CARGO_ISOL_FAULT = 21,
    LED_CARGO_ISOL_OFF = 22,
    LED_PRESS_MODE_FAULT = 23,
    LED_PRESS_MODE_OFF = 24,
    LED_DITCHING_ON = 25,
    LED_WING_AI_FAULT = 26,
    LED_WING_AI_ON = 27,
    LED_ENG1_AI_FAULT = 28,
    LED_ENG1_AI_ON = 29,
    LED_ENG2_AI_FAULT = 30,
    LED_ENG2_AI_ON = 31,
};
