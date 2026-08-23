// ECAM Control Script — Panel Hub / Fenix LVars
// Basiert auf BigMAQ ECAM.ino (M. Quatember 2026)
// Arduino IDE: Board SparkFun Pro Micro, 5V/16MHz, Serial 115200
// Pins & Parameter unten bearbeiten — dann Hochladen oder über Fenix flashen

#include <EEPROM.h>
#include "eeprom_sn_v3.h"
#include "hardware_config.h"

// Chrono-Build: -DENABLE_CHRONO_DISPLAY (platformio env promicro16_chrono)
// MAX7219 startet oft im Display-Test → physisches „8888“ bis Test-Register aus.
#if defined(ENABLE_CHRONO_DISPLAY)
#include <LedControl.h>
// Default = Chrono.mfmc (DinPin=19 ClkPin=20 ClsPin=21). Override via -DCHRONO_MAX_*
#ifndef CHRONO_MAX_DIN
#define CHRONO_MAX_DIN 19
#endif
#ifndef CHRONO_MAX_CLK
#define CHRONO_MAX_CLK 20
#endif
#ifndef CHRONO_MAX_CS
#define CHRONO_MAX_CS 21
#endif
#ifndef CHRONO_MAX_MODULES
#define CHRONO_MAX_MODULES 3
#endif
static LedControl chronoLc(
    CHRONO_MAX_DIN, CHRONO_MAX_CLK, CHRONO_MAX_CS, CHRONO_MAX_MODULES
);
static uint8_t chronoDispBrightness = 12;
static void chronoForceNoDisplayTest();
static void chronoShowText(uint8_t module, const char *text);
static void chronoInitDisplays();
static void chronoInitButtonsAndBlSr();
static void chronoReadButtons(uint8_t &in1, uint8_t &in2, uint8_t &in3, uint8_t &in4);
static void chronoApplyBacklightSr(bool on);
#endif

// --- Pins (Schaltplan Markus Cockpit / Pro Micro U1) ---
// LEDDRV: Latch 2, Clock 3, Data 4  →  U2→U3→U4→(Kabel)→U7(+optional U8) Daisy-Chain
// Pin 5 ANNUNCIATOR_BRT → aktiv-low OE von U2+U3 (Korry, TLC5917)
// Pin 6 BACKLIGHT_BRT   → direktes PWM (MobiFlight „Backlight-BRT“, aktiv-high)
const int ledLatchPin   = 2;   // LEDDRV_LATCH / BLTDRV_LATCH (gemeinsam)
const int ledClockPin   = 3;   // LEDDRV_CLK   / BLTDRV_CLK
const int ledDataPin    = 4;   // LEDDRV_DATA  → U2 SDI

const int annunPWM      = 5;   // ANNUNCIATOR_BRT
#if defined(ENABLE_CHRONO_DISPLAY)
// Chrono.mfmc: Backlight_Brt Pin=10 (nicht ECAM Pin 6)
#ifndef CHRONO_BL_PWM
#define CHRONO_BL_PWM 10
#endif
const int backlightPWM  = CHRONO_BL_PWM;
#else
const int backlightPWM  = 6;   // BACKLIGHT_BRT (ECAM)
#endif

const int inputClockPin = 15;
const int inputLatchPin = 14;
const int inputDataPin  = 16;

const int pot1Pin       = A9;
const int pot2Pin       = A10;

// --- Panel identification ---
#ifndef PANEL_NAME
#define PANEL_NAME "PED-ECAM-SW"
#endif
#ifndef FW_VERSION
#define FW_VERSION "1.5"
#endif
#ifndef PANEL_SN_PREFIX
#define PANEL_SN_PREFIX "ECAM-"
#endif
const char* PANEL_IDENT = PANEL_NAME ", v" FW_VERSION " Feltypaede";
static const char PANEL_SN_PREFIX_VALUE[] = PANEL_SN_PREFIX;
static char CFG_SERIAL_NUMBER[10] = "";
const int EEPROM_SN_BASE = 10;
bool identSentOnStart   = false;
unsigned long pauseUntil = 0;

// --- Hardware revision ---
const uint8_t HWREV_MIN = 1;
const uint8_t HWREV_MAX = 2;
const int EEPROM_ADDR_HWREV = 0;
const char* HWREV_PASSWORD = "ACP-HW-SET";
uint8_t hwRevision = 1;

// --- LED state ---
uint8_t desiredLed1 = 0x00;
uint8_t desiredLed2 = 0x00;
uint8_t desiredLed3 = 0x00;
uint8_t desiredLed4 = 0x00;
uint8_t desiredLed5 = 0x00;
uint8_t desiredBlLevel = 0;
uint8_t desiredAnLevel = 0;

// --- Universal Parameters ---
int SMO_THRESHOLD = 10;
int SMO_SAMPLES   = 4;
int SMO_DELAY_US  = 300;

int BL_LEVEL      = 0;
int AN_LEVEL      = 0;
// 1 = Pin schaltet bei LOW ein (aktiv-low Treiber)
#define AN_ACTIVE_LOW 1   // Pin 5: TLC5917 OE
#define BL_ACTIVE_LOW 0   // Pin 6: MobiFlight Backlight-BRT (analogWrite, aktiv-high)
// MobiFlight: SR-Kanaele U4/U7 immer einschalten wenn BL>0:
#define BL_SR_ALWAYS_ON 1
// Viele ECAM-Boards haben Backlight-OE faktisch ebenfalls auf Pin5.
// Dann muss Pin5 mindestens so hell wie BL gefahren werden.
#define BL_SHARED_OE_FALLBACK 1
// Einige ECAM-Varianten haben 5 statt 4 Schieberegister (z. B. zusaetzlicher BL-Block).
// Reihenfolge bleibt: LED1 nah am MCU ... LED5 am Kettenende.
#define ECAM_LED_SR_COUNT 5
// Backlight-Override per SR: laut Verdrahtung nur LED3 (ECAM) + LED4 (Switching).
// LED5 bleibt optional und wird standardmäßig NICHT automatisch auf BL gezogen.
#define BL_SR_DRIVE_LED5 0
// HW-Rev 2 (EEPROM): BL-OE nur Pin 5, Pin 6 unbenutzt (seltene Platinen)
#define BL_OE_ON_PIN5_REV2 1
int DISP_BL_LEVEL = 15;

int POT_DEADBAND  = 10;

// --- Timing ---
unsigned long lastLoopTs = 0;
unsigned long lastSendTs = 0;
unsigned long lastDebounceTs = 0;

const unsigned long LOOP_INTERVAL_MS = 10;
const unsigned long SEND_MIN_INTERVAL_MS = 10;
const unsigned long DEBOUNCE_MS = 12;

// --- Pots ---
int pot1Buffer[8];
int pot2Buffer[8];
int pot1Idx = 0;
int pot2Idx = 0;
int pot1Val = 0;
int pot2Val = 0;
int lastPot1Val = -9999;
int lastPot2Val = -9999;

// --- Inputs ---
uint8_t inputState1 = 0xFF;
uint8_t inputState2 = 0xFF;
uint8_t inputState3 = 0xFF;
uint8_t inputState4 = 0xFF;

uint8_t lastInputState1 = 0xFF;
uint8_t lastInputState2 = 0xFF;
uint8_t lastInputState3 = 0xFF;
uint8_t lastInputState4 = 0xFF;

// --- DIAG ---
unsigned long comboStartTime = 0;
int comboStage = 0;
bool forceSendNext = false;

// --- Serial Parser ---
const int SERIAL_BUF_SIZE = 128;
char serialBuf[SERIAL_BUF_SIZE];
int serialBufPos = 0;

// ============================================================================
// Helper Functions
// ============================================================================

String decPad4(int v) {
  char buf[8];
  v = constrain(v, 0, 1023);
  sprintf(buf, "%04d", v);
  return String(buf);
}

String bin8(byte b) {
  String s = "";
  for (int i = 7; i >= 0; i--) s += ((b & (1 << i)) ? '1' : '0');
  return s;
}

uint8_t parseBin8(const char* s) {
  uint8_t v = 0;
  for (int i = 0; s[i] != '\0'; i++) {
    char c = s[i];
    if (c == '0' || c == '1') v = (v << 1) | (c == '1' ? 1 : 0);
  }
  return v;
}

int addAndSmooth(int* buf, int& idx, int samples, int raw) {
  buf[idx] = raw;
  idx = (idx + 1) % samples;

  long sum = 0;
  for (int i = 0; i < samples; i++) {
    sum += buf[i];
  }
  return (int)(sum / samples);
}

// ============================================================================
// PWM — Pin 5 aktiv-low OE (Korry). Pin 6 aktiv-high PWM (Panel-Backlight).
// ============================================================================

static void writePwmPin(uint8_t pin, uint8_t level, bool activeLow) {
  level = constrain(level, 0, 255);
  pinMode(pin, OUTPUT);
  if (!activeLow) {
    if (level <= 0) digitalWrite(pin, LOW);
    else if (level >= 254) digitalWrite(pin, HIGH);
    else analogWrite(pin, level);
    return;
  }
  // aktiv-low OE: LOW = an, HIGH = aus
  if (level <= 0) {
    digitalWrite(pin, HIGH);
  } else if (level >= 254) {
    digitalWrite(pin, LOW);
  } else {
    analogWrite(pin, (uint8_t)(255 - level));
  }
}

static void syncBacklightSrFromBlLevel() {
#if BL_SR_ALWAYS_ON
  if (desiredBlLevel > 0) {
    desiredLed3 = 0xFF;
    desiredLed4 = 0x0F;
  }
#endif
}

void applyPwmOutputs() {
#if defined(ENABLE_CHRONO_DISPLAY)
  // Chrono: NUR Pin10 PWM + BL-SR (14/15/18).
  // Pins 2–5 sind Tasten (GPS/CHR/ET_RUN) — nie LED-SR oder AN-PWM!
  pinMode(backlightPWM, OUTPUT);
  if (desiredBlLevel <= 0) {
    digitalWrite(backlightPWM, LOW);
  } else if (desiredBlLevel >= 254) {
    digitalWrite(backlightPWM, HIGH);
  } else {
    analogWrite(backlightPWM, desiredBlLevel);
  }
  chronoApplyBacklightSr(desiredBlLevel > 0);
  return;
#else
  uint8_t pin5Level = desiredAnLevel;
#if BL_SHARED_OE_FALLBACK
  if (desiredBlLevel > pin5Level) pin5Level = desiredBlLevel;
#endif
#if BL_OE_ON_PIN5_REV2
  if (hwRevision >= 2) {
    writePwmPin(annunPWM, pin5Level, AN_ACTIVE_LOW);
    writePwmPin(backlightPWM, 0, BL_ACTIVE_LOW);
    return;
  }
#endif
  writePwmPin(annunPWM, pin5Level, AN_ACTIVE_LOW);
  // ECAM Pin6: aktiv-high PWM
  pinMode(backlightPWM, OUTPUT);
  if (desiredBlLevel <= 0) {
    digitalWrite(backlightPWM, LOW);
  } else if (desiredBlLevel >= 254) {
    digitalWrite(backlightPWM, HIGH);
  } else {
    analogWrite(backlightPWM, desiredBlLevel);
  }
#endif
}

static uint8_t effectiveLed3() {
#if BL_SR_ALWAYS_ON
  if (desiredBlLevel > 0) return 0xFF;   // U4: BACKLIGHT_1..8
#endif
  return desiredLed3;
}

static uint8_t effectiveLed4() {
#if BL_SR_ALWAYS_ON
  if (desiredBlLevel > 0) return 0x0F;   // U7: ECAMSW1..4 (Extra-Board)
#endif
  return desiredLed4;
}

static uint8_t effectiveLed5() {
#if BL_SR_ALWAYS_ON && BL_SR_DRIVE_LED5
  if (desiredBlLevel > 0) return 0xFF;   // U8: optionaler BL-Block
#endif
  return desiredLed5;
}

// LED1 U2: Korry oben | LED2 U3: Korry mitte | LED3 U4: Main-BL | LED4 U7: Switching | LED5 U8 optional
void shiftOutLEDs(uint8_t l1, uint8_t l2, uint8_t l3, uint8_t l4, uint8_t l5 = 0x00) {
  digitalWrite(ledLatchPin, LOW);
#if ECAM_LED_SR_COUNT >= 5
  shiftOut(ledDataPin, ledClockPin, MSBFIRST, l5);
#endif
  shiftOut(ledDataPin, ledClockPin, MSBFIRST, l4);
  shiftOut(ledDataPin, ledClockPin, MSBFIRST, l3);
  shiftOut(ledDataPin, ledClockPin, MSBFIRST, l2);
  shiftOut(ledDataPin, ledClockPin, MSBFIRST, l1);
  digitalWrite(ledLatchPin, HIGH);
}

void applyLEDOutputs() {
#if defined(ENABLE_CHRONO_DISPLAY)
  // Kein shiftOut auf Pins 2/3/4 — das sind Chrono-Tasten.
  applyPwmOutputs();
  return;
#else
  syncBacklightSrFromBlLevel();
  shiftOutLEDs(
    desiredLed1,
    desiredLed2,
    effectiveLed3(),
    effectiveLed4(),
    effectiveLed5()
  );
  delayMicroseconds(5);
  applyPwmOutputs();
#endif
}

void setLEDStateEx(uint8_t l1, uint8_t l2, uint8_t l3, uint8_t l4, uint8_t l5,
                   uint8_t bl, uint8_t an, bool allowDuringCombo = false)
{
  (void)allowDuringCombo;

  desiredLed1 = l1;
  desiredLed2 = l2;
  desiredLed3 = l3;
  desiredLed4 = l4;
  desiredLed5 = l5;
  desiredBlLevel = bl;
  desiredAnLevel = an;

  applyLEDOutputs();
}

void setLEDState(uint8_t l1, uint8_t l2, uint8_t l3, uint8_t l4,
                 uint8_t bl, uint8_t an, bool allowDuringCombo = false)
{
  setLEDStateEx(l1, l2, l3, l4, 0x00, bl, an, allowDuringCombo);
}

// ============================================================================
// EEPROM
// ============================================================================

bool isValidHwRevision(int rev) {
  return rev >= HWREV_MIN && rev <= HWREV_MAX;
}

void loadHwRevisionFromEEPROM() {
  uint8_t rev = EEPROM.read(EEPROM_ADDR_HWREV);
  if (isValidHwRevision(rev)) hwRevision = rev;
  else {
    hwRevision = 1;
    EEPROM.update(EEPROM_ADDR_HWREV, hwRevision);
  }
}

// ============================================================================
// Shift Register Input
// ============================================================================

#if defined(ENABLE_CHRONO_DISPLAY)
// Chrono.mfmc: Buttons auf GPIO 0–7 (INPUT_PULLUP, gedrückt=LOW → Bit=1).
// Pin0=DATE 1=ET_RST 2=GPS_INT 3=GPS_GPS 4=CHR_CHR 5=ET_RUN 6=ET_STP 7=CHR_RST
// Backlight-SR: Latch 18, Clock 15, Data 14 (Outputs 4–7).
static const uint8_t CHRONO_BTN_PINS[8] = {0, 1, 2, 3, 4, 5, 6, 7};
static const int chronoBlLatchPin = 18;
static const int chronoBlClockPin = 15;
static const int chronoBlDataPin = 14;

static void chronoInitButtonsAndBlSr() {
  for (uint8_t i = 0; i < 8; i++) {
    pinMode(CHRONO_BTN_PINS[i], INPUT_PULLUP);
  }
  pinMode(chronoBlLatchPin, OUTPUT);
  pinMode(chronoBlClockPin, OUTPUT);
  pinMode(chronoBlDataPin, OUTPUT);
  digitalWrite(chronoBlLatchPin, HIGH);
}

// Stabiles Debounce: nur übernehmen wenn 25 ms unverändert (sonst CHR-Bounce).
static uint8_t chronoStableBits = 0;
static uint8_t chronoPendingBits = 0;
static unsigned long chronoPendingSince = 0;

static void chronoReadButtons(uint8_t &in1, uint8_t &in2, uint8_t &in3, uint8_t &in4) {
  uint8_t bits = 0;
  for (uint8_t i = 0; i < 8; i++) {
    if (digitalRead(CHRONO_BTN_PINS[i]) == LOW) {
      bits |= (uint8_t)(1u << i);
    }
  }
  unsigned long now = millis();
  if (bits != chronoPendingBits) {
    chronoPendingBits = bits;
    chronoPendingSince = now;
  } else if (bits != chronoStableBits && (now - chronoPendingSince) >= 25) {
    chronoStableBits = bits;
  }
  in1 = chronoStableBits;
  in2 = 0;
  in3 = 0;
  in4 = 0;
}

static void chronoApplyBacklightSr(bool on) {
  // mfmc Outputs 4–7 → High-Nibble
  uint8_t v = on ? 0xF0 : 0x00;
  digitalWrite(chronoBlLatchPin, LOW);
  shiftOut(chronoBlDataPin, chronoBlClockPin, MSBFIRST, v);
  digitalWrite(chronoBlLatchPin, HIGH);
}
#endif

void readShiftRegisters(uint8_t &in1, uint8_t &in2, uint8_t &in3, uint8_t &in4) {
#if defined(ENABLE_CHRONO_DISPLAY)
  // Chrono hat kein ECAM-74HC165 — nur GPIO-Tasten.
  chronoReadButtons(in1, in2, in3, in4);
  return;
#else
  digitalWrite(inputLatchPin, LOW);
  delayMicroseconds(20);
  digitalWrite(inputLatchPin, HIGH);
  delayMicroseconds(20);

  in1 = ~shiftIn(inputDataPin, inputClockPin, MSBFIRST);
  in2 = ~shiftIn(inputDataPin, inputClockPin, MSBFIRST);
  in3 = ~shiftIn(inputDataPin, inputClockPin, MSBFIRST);
  in4 = ~shiftIn(inputDataPin, inputClockPin, MSBFIRST);

  digitalWrite(inputLatchPin, LOW);
  delayMicroseconds(20);
  digitalWrite(inputLatchPin, HIGH);
  delayMicroseconds(20);

  for (int i = 0; i < 32; i++) {
    digitalWrite(inputClockPin, LOW);
    delayMicroseconds(5);
    digitalWrite(inputClockPin, HIGH);
    delayMicroseconds(5);
  }
#endif
}

// ============================================================================
// Serial IDENT
// ============================================================================

void sendIdentAndState() {
  Serial.print("IDENT:"); Serial.print(PANEL_IDENT);
  eeprom_sn_append_ident(PANEL_SN_PREFIX_VALUE, CFG_SERIAL_NUMBER);
  Serial.print(";STATE:RUNNING;");
  Serial.print("HWREV:"); Serial.print(hwRevision); Serial.print(";");
  Serial.println();
}

// ============================================================================
// DIAG ROUTINE (Extended)
// ============================================================================

void runDiag() {
  Serial.println("DIAG START");

  // 1) LED WALK (28 genutzte Kanäle)
  for (int i = 0; i < 28; i++) {
    uint8_t b1 = (i < 8) ? (1 << i) : 0;
    uint8_t b2 = (i >= 8 && i < 16) ? (1 << (i - 8)) : 0;
    uint8_t b3 = (i >= 16 && i < 24) ? (1 << (i - 16)) : 0;
    uint8_t b4 = (i >= 24 && i < 28) ? (1 << (i - 24)) : 0;
    setLEDState(b1, b2, b3, b4, 200, 200, true);
    delay(50);
  }

  // 2) Korry + Backlights
  setLEDState(0xFF, 0x3F, 0xFF, 0x0F, 255, 255, true); delay(300);

  // 3) Nur Backlight-SR an (U4+U7), Korry aus
  setLEDState(0x00, 0x00, 0xFF, 0x0F, 255, 255, true);

  Serial.println("DIAG END");
  comboStage = 0;
}

void shiftOutLEDs3(uint8_t l1, uint8_t l2, uint8_t l3) {
  digitalWrite(ledLatchPin, LOW);
  shiftOut(ledDataPin, ledClockPin, MSBFIRST, l3);
  shiftOut(ledDataPin, ledClockPin, MSBFIRST, l2);
  shiftOut(ledDataPin, ledClockPin, MSBFIRST, l1);
  digitalWrite(ledLatchPin, HIGH);
}

static void forceBacklightPwmOff() {
  pinMode(backlightPWM, OUTPUT);
#if BL_ACTIVE_LOW
  digitalWrite(backlightPWM, HIGH);
#else
  digitalWrite(backlightPWM, LOW);
#endif
}

static void forceAnnunPwmOn() {
  pinMode(annunPWM, OUTPUT);
#if AN_ACTIVE_LOW
  digitalWrite(annunPWM, LOW);
#else
  digitalWrite(annunPWM, HIGH);
#endif
}


void runHwScan() {
  Serial.println("HWSCAN START — je Byte 5s, Pin5=Annu Pin6=Backlight");

  const char* names[] = {"LED1/U2", "LED2/U3", "LED3/U4", "LED4/U7", "LED5/U8"};
  uint8_t vals[] = {0xFF, 0xFF, 0xFF, 0x0F, 0xFF};
  for (int i = 0; i < ECAM_LED_SR_COUNT; i++) {
    Serial.print("BYTE "); Serial.println(names[i]);
    uint8_t l1 = (i == 0) ? vals[i] : 0;
    uint8_t l2 = (i == 1) ? vals[i] : 0;
    uint8_t l3 = (i == 2) ? vals[i] : 0;
    uint8_t l4 = (i == 3) ? vals[i] : 0;
    uint8_t l5 = (i == 4) ? vals[i] : 0;
    shiftOutLEDs(l1, l2, l3, l4, l5);
    if (i < 2) {
      forceAnnunPwmOn();
      forceBacklightPwmOff();
    } else {
      forceAnnunPwmOff();
      forceBacklightPwmOn();
    }
    delay(5000);
  }

  Serial.println("3-SHIFTER: nur l3,l2,l1 ohne U7");
  shiftOutLEDs3(0x00, 0x00, 0xFF);
  forceAnnunPwmOff();
  forceBacklightPwmOn();
  delay(5000);

  Serial.println("HWSCAN END");
}

static void forceBacklightPwmOn() {
  pinMode(backlightPWM, OUTPUT);
#if BL_ACTIVE_LOW
  digitalWrite(backlightPWM, LOW);
#else
  digitalWrite(backlightPWM, HIGH);
#endif
}

static void forceAnnunPwmOff() {
  pinMode(annunPWM, OUTPUT);
#if AN_ACTIVE_LOW
  digitalWrite(annunPWM, HIGH);
#else
  digitalWrite(annunPWM, LOW);
#endif
}

void runBlScan() {
  Serial.println("BLSCAN START");
  pinMode(annunPWM, OUTPUT);
  pinMode(backlightPWM, OUTPUT);

  Serial.println("T1 Pin6 HIGH aktiv-high PWM + LED3=FF");
  setLEDState(0x00, 0x00, 0xFF, 0x00, 255, 0, true);
  forceAnnunPwmOff();
  forceBacklightPwmOn();
  delay(6000);

  Serial.println("T2 Pin6 LOW (falls doch aktiv-low OE?)");
  shiftOutLEDs(0x00, 0x00, 0xFF, 0x00);
  forceAnnunPwmOff();
  digitalWrite(backlightPWM, LOW);
  delay(6000);

  Serial.println("T3 Pin5 LOW + LED3=FF (U4-OE an Pin5?)");
  shiftOutLEDs(0x00, 0x00, 0xFF, 0x00, 0x00);
  digitalWrite(annunPWM, LOW);
  digitalWrite(backlightPWM, HIGH);
  delay(6000);
  Serial.println("T4 LED3 Bits 16-23 einzeln");
  for (int i = 0; i < 8; i++) {
    Serial.print("  bit "); Serial.println(16 + i);
    setLEDState(0x00, 0x00, static_cast<uint8_t>(1 << i), 0x00, 255, 0, true);
    forceAnnunPwmOff();
    forceBacklightPwmOn();
    delay(2000);
  }

  Serial.println("T5 LED4=0F Switching-BL");
  setLEDState(0x00, 0x00, 0x00, 0x0F, 255, 0, true);
  forceAnnunPwmOff();
  forceBacklightPwmOn();
  delay(6000);

#if ECAM_LED_SR_COUNT >= 5
  Serial.println("T5b LED5=FF Zusatz-Backlight");
  setLEDStateEx(0x00, 0x00, 0x00, 0x00, 0xFF, 255, 0, true);
  forceAnnunPwmOff();
  forceBacklightPwmOn();
  delay(6000);
#endif

  Serial.println("T6 0xFF in LED2 (nur 2 Shifter?)");
  setLEDState(0x00, 0xFF, 0x00, 0x00, 255, 0, true);
  forceAnnunPwmOff();
  forceBacklightPwmOn();
  delay(6000);

  applyPwmOutputs();
  Serial.println("BLSCAN END");
}

static void blTestLoadSr() {
  shiftOutLEDs(0x00, 0x00, 0xFF, 0x0F, 0xFF);
}

static void blTestPhase(const char* label, uint8_t pin5Level, uint8_t pin6Level, uint16_t ms) {
  Serial.println(label);
  blTestLoadSr();
  pinMode(annunPWM, OUTPUT);
  pinMode(backlightPWM, OUTPUT);
  if (pin5Level <= 1) digitalWrite(annunPWM, pin5Level ? HIGH : LOW);
  else analogWrite(annunPWM, pin5Level);
  if (pin6Level <= 1) digitalWrite(backlightPWM, pin6Level ? HIGH : LOW);
  else analogWrite(backlightPWM, pin6Level);
  delay(ms);
}

void runBlTest() {
  Serial.println("BLTEST START — Panel-Backlight unten beobachten!");
  blTestPhase("P1 Pin6 HIGH + SR (Standard MobiFlight)", 1, 1, 8000);
  blTestPhase("P2 Pin6 LOW aktiv-low OE? + SR", 1, 0, 8000);
  blTestPhase("P3 Pin5 LOW + SR (shared OE?)", 0, 1, 8000);
  blTestPhase("P4 nur BL:255 ohne SR", 1, 255, 8000);
  Serial.println("P5 LED2=FF statt LED3 (3-Shifter?)");
  setLEDState(0x00, 0xFF, 0x00, 0x00, 255, 0, true);
  forceAnnunPwmOff();
  forceBacklightPwmOn();
  delay(8000);
  applyPwmOutputs();
  Serial.println("BLTEST END");
}

void runPwmTest() {
  Serial.println("PWMTEST START");
  Serial.println("AN:5 aktiv-low OE / BL:6 aktiv-high PWM");

  Serial.println("Nur Backlight SR + BL an");
  setLEDState(0x00, 0x00, 0xFF, 0x0F, 255, 0, true);
  delay(4000);

  Serial.println("Nur Annu SR + AN an");
  setLEDState(0xFF, 0x3F, 0x00, 0x00, 0, 255, true);
  delay(4000);

  Serial.println("Alles an");
  setLEDState(0xFF, 0x3F, 0xFF, 0x0F, 255, 255, true);
  delay(4000);

  Serial.println("PWMTEST END");
}

// ============================================================================
// Serial Command Parser
// ============================================================================

#if defined(ENABLE_CHRONO_DISPLAY)
// Roh-SPI: Display-Test-Register (0x0F) AUS — sonst bleibt 8888 stehen.
static void chronoForceNoDisplayTest() {
  for (uint8_t m = 0; m < CHRONO_MAX_MODULES; m++) {
    chronoLc.setScanLimit(m, 7);
    chronoLc.shutdown(m, false);
    // LedControl hat kein setDisplayTest — Register 0x0F direkt.
  }
  // Direktes MAX7219 Display-Test Register löschen
  auto xfer = [](uint8_t reg, uint8_t data) {
    digitalWrite(CHRONO_MAX_CS, LOW);
    for (int8_t i = CHRONO_MAX_MODULES - 1; i >= 0; i--) {
      shiftOut(CHRONO_MAX_DIN, CHRONO_MAX_CLK, MSBFIRST, reg);
      shiftOut(CHRONO_MAX_DIN, CHRONO_MAX_CLK, MSBFIRST, data);
    }
    digitalWrite(CHRONO_MAX_CS, HIGH);
  };
  xfer(0x0F, 0x00);  // display test off
  xfer(0x0C, 0x01);  // shutdown off (normal op)
  xfer(0x09, 0x00);  // decode mode none
  xfer(0x0B, 0x07);  // scan limit 8 digits
}

static byte chronoCharTo7Seg(char c) {
  c = (char)toupper((unsigned char)c);
  switch (c) {
    case '0': return 0b01111110;
    case '1': return 0b00110000;
    case '2': return 0b01101101;
    case '3': return 0b01111001;
    case '4': return 0b00110011;
    case '5': return 0b01011011;
    case '6': return 0b01011111;
    case '7': return 0b01110000;
    case '8': return 0b01111111;
    case '9': return 0b01111011;
    case '-': return 0b00000001;
    case ' ': return 0b00000000;
    default:  return 0b00000000;
  }
}

static void chronoShowText(uint8_t module, const char *text) {
  if (module >= CHRONO_MAX_MODULES || text == nullptr) return;
  // Kein setIntensity/ForceTest bei jedem Tick — das flackert die Digits.
  chronoLc.shutdown(module, false);
  // Bis 6 Ziffern; '.' setzt DP am vorherigen Digit (UTC HH.MM.SS).
  byte segs[6];
  for (uint8_t i = 0; i < 6; i++) segs[i] = 0;
  uint8_t di = 0;
  for (const char *p = text; *p && di < 6; p++) {
    if (*p == '.') {
      if (di > 0) segs[di - 1] |= 0b10000000;  // DP
      continue;
    }
    if (*p == ' ') {
      segs[di++] = 0;
      continue;
    }
    segs[di++] = chronoCharTo7Seg(*p);
  }
  // LedControl digit 0 = rechts. Rechtsbündig = CHR/ET 4 Ziffern im Fenster.
  for (uint8_t i = 0; i < 8; i++) {
    chronoLc.setRow(module, i, 0);
  }
  for (uint8_t i = 0; i < di; i++) {
    chronoLc.setRow(module, di - 1 - i, segs[i]);
  }
}

static void chronoInitDisplays() {
  pinMode(CHRONO_MAX_DIN, OUTPUT);
  pinMode(CHRONO_MAX_CLK, OUTPUT);
  pinMode(CHRONO_MAX_CS, OUTPUT);
  digitalWrite(CHRONO_MAX_CS, HIGH);
  chronoLc.shutdown(0, false);
  for (uint8_t m = 0; m < CHRONO_MAX_MODULES; m++) {
    chronoLc.shutdown(m, false);
    chronoLc.setIntensity(m, chronoDispBrightness);
    chronoLc.clearDisplay(m);
  }
  chronoForceNoDisplayTest();
  // Boot: 8888 löschen
  for (uint8_t m = 0; m < CHRONO_MAX_MODULES; m++) {
    chronoShowText(m, "      ");
  }
  Serial.println("CHRONO-DISP ready (MAX7219 test-off)");
}

static void chronoHandleJsonOrDisp(const char *token) {
  // {"disp":0,"text":"170021"} oder DISP0:170021
  if (strncmp(token, "DISP", 4) == 0 && token[4] >= '0' && token[4] <= '9') {
    uint8_t mod = (uint8_t)(token[4] - '0');
    const char *colon = strchr(token, ':');
    if (colon) chronoShowText(mod, colon + 1);
    return;
  }
  const char *dispKey = strstr(token, "\"disp\"");
  const char *textKey = strstr(token, "\"text\"");
  if (!dispKey || !textKey) return;
  const char *colon = strchr(dispKey, ':');
  if (!colon) return;
  int mod = atoi(colon + 1);
  const char *q1 = strchr(textKey, ':');
  if (!q1) return;
  q1 = strchr(q1, '"');
  if (!q1) return;
  q1++;
  const char *q2 = strchr(q1, '"');
  if (!q2 || q2 <= q1) return;
  char buf[12];
  int n = (int)(q2 - q1);
  if (n > 10) n = 10;
  memcpy(buf, q1, n);
  buf[n] = '\0';
  if (mod < 0) mod = 0;
  chronoShowText((uint8_t)mod, buf);
}
#endif

void handleKeyValueToken(const char* key, const char* val) {
#if defined(ENABLE_CHRONO_DISPLAY)
  if (strcasecmp(key, "DISP_BL") == 0 || strcasecmp(key, "DISPBL") == 0) {
    chronoDispBrightness = constrain(atoi(val), 0, 15);
    for (uint8_t m = 0; m < CHRONO_MAX_MODULES; m++) {
      chronoLc.setIntensity(m, chronoDispBrightness);
    }
    chronoForceNoDisplayTest();
    return;
  }
  if (strncasecmp(key, "DISP", 4) == 0 && key[4] >= '0' && key[4] <= '2') {
    chronoShowText((uint8_t)(key[4] - '0'), val);
    return;
  }
#endif
  if (strcasecmp(key, "LED1") == 0) {
#if defined(ENABLE_CHRONO_DISPLAY)
    return;  // Pins 2/3/4 = Tasten
#else
    desiredLed1 = parseBin8(val);
    applyLEDOutputs();
#endif
  }
  else if (strcasecmp(key, "LED2") == 0) {
#if defined(ENABLE_CHRONO_DISPLAY)
    return;
#else
    desiredLed2 = parseBin8(val);
    applyLEDOutputs();
#endif
  }
  else if (strcasecmp(key, "LED3") == 0) {
#if defined(ENABLE_CHRONO_DISPLAY)
    return;
#else
    if (desiredBlLevel <= 0) {
      desiredLed3 = parseBin8(val);
    }
    applyLEDOutputs();
#endif
  }
  else if (strcasecmp(key, "LED4") == 0) {
#if defined(ENABLE_CHRONO_DISPLAY)
    return;
#else
    if (desiredBlLevel <= 0) {
      desiredLed4 = parseBin8(val);
    }
    applyLEDOutputs();
#endif
  }
  else if (strcasecmp(key, "LED5") == 0) {
#if defined(ENABLE_CHRONO_DISPLAY)
    return;
#else
    if (desiredBlLevel <= 0) {
      desiredLed5 = parseBin8(val);
    }
    applyLEDOutputs();
#endif
  }

  else if (strcasecmp(key, "BL") == 0) {
    BL_LEVEL = constrain(atoi(val), 0, 255);
    desiredBlLevel = BL_LEVEL;
#if defined(ENABLE_CHRONO_DISPLAY)
    applyPwmOutputs();  // nur Pin10 + Chrono-BL-SR
#else
    syncBacklightSrFromBlLevel();
    applyLEDOutputs();
#endif
  }
  else if (strcasecmp(key, "AN") == 0) {
#if defined(ENABLE_CHRONO_DISPLAY)
    // Pin 5 = ET_RUN — AN ignorieren
    return;
#else
    AN_LEVEL = constrain(atoi(val), 0, 255);
    desiredAnLevel = AN_LEVEL;
    applyPwmOutputs();
#endif
  }

  else if (strcasecmp(key, "SMO_THR") == 0) SMO_THRESHOLD = constrain(atoi(val), 1, 100);
  else if (strcasecmp(key, "SMO_SAM") == 0) SMO_SAMPLES = constrain(atoi(val), 1, 8);
  else if (strcasecmp(key, "SMO_DLY") == 0) SMO_DELAY_US = constrain(atoi(val), 50, 1000);
  else if (strcasecmp(key, "POT_DB") == 0) POT_DEADBAND = constrain(atoi(val), 0, 200);

  else if (strcasecmp(key, "DIAG") == 0) runDiag();
}

// ============================================================================
// PINSCAN: Testet jeden freien Output-Pin als moeglichen BL-OE
// Shift-Register bekommt 0xFF (Backlight-Kanaele), dann wird jeder Pin
// nacheinander fuer 3s auf LOW gesetzt. Einer davon sollte Backlight zeigen.
// ============================================================================
void runPinScan() {
  Serial.println("PINSCAN START");
  Serial.println("LED3+LED4(+LED5) laden (Backlight SR Daten)");

  // Backlight-Daten in SR laden (ohne PWM-OE zu beruehren)
  digitalWrite(ledLatchPin, LOW);
#if ECAM_LED_SR_COUNT >= 5
  shiftOut(ledDataPin, ledClockPin, MSBFIRST, 0xFF);  // U8
#endif
  shiftOut(ledDataPin, ledClockPin, MSBFIRST, 0x0F);  // U7
  shiftOut(ledDataPin, ledClockPin, MSBFIRST, 0xFF);  // U4
  shiftOut(ledDataPin, ledClockPin, MSBFIRST, 0x00);  // U3 (Annu aus)
  shiftOut(ledDataPin, ledClockPin, MSBFIRST, 0x00);  // U2 (Annu aus)
  digitalWrite(ledLatchPin, HIGH);

  // Alle freien Pins (skip: 2=Latch, 3=Clk, 4=Data, 5=AN, 14=InLatch, 15=InClk, 16=InData)
  const int SCAN_PINS[] = {6, 7, 8, 9, 10, 18, 19, 20, 21};
  const int NUM_PINS = 9;

  for (int i = 0; i < NUM_PINS; i++) {
    int pin = SCAN_PINS[i];
    Serial.print("PIN:"); Serial.print(pin);
    Serial.println(" LOW (3s) -> schau ob Backlight leuchtet!");
    pinMode(pin, OUTPUT);
    digitalWrite(pin, LOW);   // OE aktiv-low: LOW = LEDs an
    delay(3000);
    digitalWrite(pin, HIGH);  // Wieder aus
    delay(300);
  }

  // Pin 6 wiederherstellen (normaler BL-Pin)
  pinMode(backlightPWM, OUTPUT);
  applyPwmOutputs();
  Serial.println("PINSCAN END");
}

void handleSingleWordToken(const char* token) {
  if (strcasecmp(token, "VER") == 0 || strcasecmp(token, "VERSION") == 0) sendIdentAndState();
  else if (strcasecmp(token, "REQ") == 0) forceSendNext = true;
  else if (strcasecmp(token, "DIAG") == 0) runDiag();
  else if (strcasecmp(token, "PWMTEST") == 0) runPwmTest();
  else if (strcasecmp(token, "BLSCAN") == 0) runBlScan();
  else if (strcasecmp(token, "BLTEST") == 0) runBlTest();
  else if (strcasecmp(token, "HWSCAN") == 0) runHwScan();
  else if (strcasecmp(token, "PINSCAN") == 0) runPinScan();
}

void processSerialToken(char* token) {
  while (*token == ' ' || *token == '\t') token++;
  int len = strlen(token);
  while (len > 0 && (token[len - 1] == ' ' || token[len - 1] == '\t')) token[--len] = '\0';
  if (len == 0) return;

#if defined(ENABLE_CHRONO_DISPLAY)
  if (token[0] == '{' || strncmp(token, "DISP", 4) == 0) {
    chronoHandleJsonOrDisp(token);
    if (token[0] == '{') return;
    // DISP0:… fällt unten auch über key:val
  }
#endif

  char* colon = strchr(token, ':');
  if (!colon) { handleSingleWordToken(token); return; }

  *colon = '\0';
  char* key = token;
  char* val = colon + 1;

  handleKeyValueToken(key, val);
}

void processSerialInput() {
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\r') continue;
    if (c == '\n') c = ';';

    if (serialBufPos < SERIAL_BUF_SIZE - 1) {
      serialBuf[serialBufPos++] = c;
      serialBuf[serialBufPos] = '\0';
    }

    char* semicolon;
    while ((semicolon = strchr(serialBuf, ';')) != NULL) {
      *semicolon = '\0';
      char token[SERIAL_BUF_SIZE];
      strncpy(token, serialBuf, sizeof(token) - 1);
      token[sizeof(token) - 1] = '\0';

      int remaining = serialBufPos - (semicolon - serialBuf) - 1;
      memmove(serialBuf, semicolon + 1, remaining);
      serialBuf[remaining] = '\0';
      serialBufPos = remaining;

      if (strlen(token) > 0) processSerialToken(token);
    }
  }
}

// ============================================================================
// Status
// ============================================================================

void sendStatus() {
  unsigned long now = millis();
  if (!forceSendNext && (now - lastSendTs) < SEND_MIN_INTERVAL_MS) return;

  Serial.print("POT1:"); Serial.print(decPad4(pot1Val)); Serial.print(";");
  Serial.print("POT2:"); Serial.print(decPad4(pot2Val)); Serial.print(";");

  Serial.print("IN1:"); Serial.print(bin8(inputState1)); Serial.print(";");
  Serial.print("IN2:"); Serial.print(bin8(inputState2)); Serial.print(";");
  Serial.print("IN3:"); Serial.print(bin8(inputState3)); Serial.print(";");
  Serial.print("IN4:"); Serial.println(bin8(inputState4));

  lastSendTs = now;
  forceSendNext = false;
}

// ============================================================================
// Setup
// ============================================================================

void setup() {
  Serial.begin(115200);
  loadHwRevisionFromEEPROM();
  eeprom_sn_load(
    EEPROM_SN_BASE,
    PANEL_SN_PREFIX_VALUE,
    CFG_SERIAL_NUMBER,
    sizeof(CFG_SERIAL_NUMBER)
  );

  pinMode(ledLatchPin, OUTPUT);
  pinMode(ledClockPin, OUTPUT);
  pinMode(ledDataPin, OUTPUT);

  pinMode(backlightPWM, OUTPUT);
  pinMode(annunPWM, OUTPUT);

#if defined(ENABLE_CHRONO_DISPLAY)
  chronoInitButtonsAndBlSr();
#else
  pinMode(inputDataPin, INPUT);
  pinMode(inputClockPin, OUTPUT);
  pinMode(inputLatchPin, OUTPUT);
#endif

  for (int i = 0; i < 8; i++) {
    pot1Buffer[i] = 0;
    pot2Buffer[i] = 0;
  }

#if defined(ENABLE_CHRONO_DISPLAY)
  chronoInitDisplays();
  // Chrono: kurzer BL-Pulse statt 10s Boot (sonst verzögert Display-Sync)
  Serial.println("BOOT-BL START");
  desiredBlLevel = 255;
  applyPwmOutputs();
  delay(800);
  desiredBlLevel = 0;
  applyPwmOutputs();
  Serial.println("BOOT-BL END");
#else
  // Boot-Test: 10s Backlight — Pin 6 HIGH (aktiv-high), Korry aus
  Serial.println("BOOT-BL START");
  setLEDState(0x00, 0x00, 0xFF, 0x0F, 255, 0, true);
  forceAnnunPwmOff();
  delay(10000);
  setLEDState(0x00, 0x00, 0x00, 0x00, 0, 0, true);
  Serial.println("BOOT-BL END");
#endif

  sendIdentAndState();
  identSentOnStart = true;
  forceSendNext = true;

  serialBufPos = 0;
  serialBuf[0] = '\0';
}

// ============================================================================
// Main Loop
// ============================================================================

void loop() {
  unsigned long now = millis();
  if (now < pauseUntil) return;

  processSerialInput();

  if (now - lastLoopTs < LOOP_INTERVAL_MS) return;
  lastLoopTs = now;

  // Pots
  pot1Val = addAndSmooth(pot1Buffer, pot1Idx, SMO_SAMPLES, analogRead(pot1Pin));
  pot2Val = addAndSmooth(pot2Buffer, pot2Idx, SMO_SAMPLES, analogRead(pot2Pin));

  // Inputs
  readShiftRegisters(inputState1, inputState2, inputState3, inputState4);

  bool changedInputs =
    (inputState1 != lastInputState1) ||
    (inputState2 != lastInputState2) ||
    (inputState3 != lastInputState3) ||
    (inputState4 != lastInputState4);

  if (changedInputs && (now - lastDebounceTs >= DEBOUNCE_MS)) {
    lastDebounceTs = now;
    lastInputState1 = inputState1;
    lastInputState2 = inputState2;
    lastInputState3 = inputState3;
    lastInputState4 = inputState4;
    sendStatus();
  }

  // Pot change detection
  bool potChanged = false;
  int diff1 = abs(pot1Val - lastPot1Val);
  int diff2 = abs(pot2Val - lastPot2Val);

  if (diff1 >= POT_DEADBAND && diff1 >= SMO_THRESHOLD) {
    lastPot1Val = pot1Val;
    potChanged = true;
  }

  if (diff2 >= POT_DEADBAND && diff2 >= SMO_THRESHOLD) {
    lastPot2Val = pot2Val;
    potChanged = true;
  }

  if (potChanged) {
    sendStatus();
  }

  if (forceSendNext) {
    sendStatus();
  }

  // DIAG-Kombi deaktiviert — hat PWM/LED-Befehle blockiert (comboStage).
}
