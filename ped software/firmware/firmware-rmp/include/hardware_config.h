#pragma once

#define PANEL_NAME "RMP"

// MAX7219 Frequency display (2 x 6 digits)
#define MAX_DIN_PIN 18
#define MAX_CLK_PIN 2
#define MAX_CS_PIN 15
#define MAX_MODULES 2
#define MAX_DIGITS_PER_MODULE 6
#define MAX_BRIGHTNESS 11

// Output shift register (LED annunciators)
#define OS_LATCH_PIN 4
#define OS_CLOCK_PIN 5
#define OS_DATA_PIN 6
#define OS_NUM_MODULES 2
#define OS_NUM_BITS (OS_NUM_MODULES * 8)

// Input shift register (keys)
#define IS_LATCH_PIN 21
#define IS_CLOCK_PIN 20
#define IS_DATA_PIN 19
#define IS_NUM_MODULES 2
#define IS_NUM_BITS (IS_NUM_MODULES * 8)

// Encoders (Mobiflight type 2 = half-step)
#define ENC_IN_A_PIN 7
#define ENC_IN_B_PIN 8
#define ENC_OUT_A_PIN 9
#define ENC_OUT_B_PIN 10

// Direct outputs
#define PIN_MLS_SEL 16
#define PIN_ILS_SEL 14
#define PIN_BACKLIGHT_BRT 3

// Timing wie RMP.ino (MAQ) — LOOP_INTERVAL=10, DEBOUNCE=12
#define PCB_IS_12 1
#define DEBOUNCE_MS 12
#define ENCODER_SEND_MIN_MS 20
#define KEY_SUPPRESS_AFTER_ENC_MS 30
#define LOOP_INTERVAL_MS 10
#define SPLASH_MS 800
static const char SPLASH_LEFT[] = "Suiss ";
static const char SPLASH_RIGHT[] = " A320 ";
static const char SPLASH_TEXT[] = "Suiss A320";
