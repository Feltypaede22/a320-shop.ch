#pragma once

// !!! ACHTUNG: NICHT AKTIV GENUTZT !!!
// Keine Datei in firmware-acp/src (main.cpp, shift_register.cpp,
// input_multiplexer.cpp) includet dieses Header aktuell -- PANEL_NAME,
// PILOT_SEAT, SEAT_LABEL und FW_VERSION hier haben KEINE Auswirkung auf die
// reale Firmware. Die tatsaechliche Captain/FO-Trennung + Versionsnummer
// laufen komplett ueber PANEL_IDENT/FW_VERSION in main.cpp (dort per
// ACP_ROLE_FO-Flag ausgewaehlt). Absichtlich nicht geloescht, falls
// PILOT_SEAT/SEAT_LABEL spaeter tatsaechlich per Serial gesendet werden
// sollen -- der FW_VERSION-Wert hier ("1.2") ist bewusst NICHT an main.cpp's
// FW_VERSION ("2.1") angepasst worden, um keine falsche Aktualitaet
// vorzutaeuschen.
#define PANEL_NAME "ACP"
// Rolle ueber das schlichte Flag ACP_ROLE_FO (platformio.ini:
// [env:promicro16_fo]) auswaehlen -- NICHT per "-DPILOT_SEAT=\"...\""
// o.ae., siehe ausfuehrliche Begruendung in platformio.ini/main.cpp
// (Komma-Werte in command-line -D-Strings brechen PlatformIOs
// build_flags-Parser). PILOT_SEAT/SEAT_LABEL werden aktuell von main.cpp
// nicht gesendet, sind hier aber fuer zukuenftige Nutzung schon korrekt
// pro Rolle vorbereitet.
#if defined(ACP_ROLE_FO)
#define PILOT_SEAT "FO"
#define SEAT_LABEL "First Officer - Pedestal ACP2 (rechts)"
#else
#define PILOT_SEAT "CPT"
#define SEAT_LABEL "Captain - Pedestal ACP1 (links)"
#endif
#define FW_VERSION "1.2"

#define OS_LATCH_PIN 2
#define OS_CLOCK_PIN 5
#define OS_DATA_PIN 7
#define OS_NUM_MODULES 2
#define OS_NUM_BITS (OS_NUM_MODULES * 8)

#define IS_LATCH_PIN 15
#define IS_CLOCK_PIN 14
#define IS_DATA_PIN 16
#define IS_NUM_MODULES 2
#define IS_NUM_BITS (IS_NUM_MODULES * 8)

#define MUX_DATA_PIN 4
#define MUX2_DATA_PIN 8
#define MUX_S0_PIN 18
#define MUX_S1_PIN 19
#define MUX_S2_PIN 20
#define MUX_S3_PIN 21
#define MUX_NUM_CHANNELS 16
#define MUX2_NUM_CHANNELS 16
#define NUM_VOLUME_ENCODERS 15
#define MUX2_SWITCH_CHANNELS 8
#define VOLUME_MAX_STEP 225
#define VOLUME_VALUE_MAX 1000

#define PIN_ANNU_BRT 6
#define PIN_BLT_BRT 3

#define DEBOUNCE_MS 12
#define LOOP_INTERVAL_MS 4
#define INPUT_WARMUP_MS 2000
#define VOLUME_STABLE_MS 50
#define VOLUME_SCAN_PER_LOOP 5
#define VOLUME_VALUE_DELTA_MIN 3
#define MUX_SWITCH_THRESHOLD 40
#define MUX_SWITCH_STABLE_MS 150
#define MUX_SWITCH_SCAN_MS 40
