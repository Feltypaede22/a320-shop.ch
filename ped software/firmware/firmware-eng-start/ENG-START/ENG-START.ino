// ENG-START Control Firmware — Panel Hub / Fenix LVars
// Board: SparkFun Pro Micro 5V/16MHz (ATmega32U4)
// Panel: Engine Start / Mode Switch + ENG1 / ENG2 Master
// Protokoll: Feltypaede v1.0 — 115200 baud, CRLF-terminierte Token
//
// Verdrahtung (aus ENG-START.mfmc):
//   Taster (INPUT_PULLUP, LOW = gedrückt):
//     Pin 2  ENG1_ON    → S_ENG_MASTER_1
//     Pin 3  ENG2_ON    → S_ENG_MASTER_2
//     Pin 4  MODE_CRK   → S_ENG_MODE = 0
//     Pin 5  MODE_NRM   → S_ENG_MODE = 1
//     Pin 6  MODE_IGN   → S_ENG_MODE = 2
//   Shift-Register Output (2 Module = 16 Bit):
//     Latch Pin 18 (A0), Clock Pin 19 (A1), Data Pin 20 (A2)
//     SR Bit 0 = ENG1_FIRE  (Outp 0)
//     SR Bit 1 = ENG1_FAULT (Outp 1)
//     SR Bit 2 = ENG2_FIRE  (Outp 2)
//     SR Bit 3 = ENG2_FAULT (Outp 3)
//     SR Bits 8-10 = Backlight_CTRL (immer an wenn BL > 0)
//   PWM:
//     Pin 9  ANNU_BRT     (Annunciator-Helligkeit)
//     Pin 10 BACKLIGHT_BRT (Backlight-Helligkeit)

#include <EEPROM.h>

// --- Pins ---
const int BTN_ENG1_ON   = 2;
const int BTN_ENG2_ON   = 3;
const int BTN_MODE_CRK  = 4;
const int BTN_MODE_NRM  = 5;
const int BTN_MODE_IGN  = 6;

const int srLatchPin    = 18;   // A0
const int srClockPin    = 19;   // A1
const int srDataPin     = 20;   // A2

const int annunPWM      = 9;
const int backlightPWM  = 10;

// --- Protokoll ---
const char* PANEL_IDENT = "PED-ENG-START, v1.0 Feltypaede";
bool identSentOnStart   = false;
unsigned long pauseUntil = 0;

// --- LED / PWM Zustände ---
uint8_t desiredLed1     = 0x00;  // SR Modul 1: Bit0=ENG1_FIRE…Bit3=ENG2_FAULT
uint8_t desiredLed2     = 0x00;  // SR Modul 2: Bits 0-2 = BL_CTRL
uint8_t desiredBlLevel  = 0;
uint8_t desiredAnLevel  = 0;

// PWM-Polarität: 0 = aktiv-HIGH (255 = max hell), 1 = aktiv-LOW (OE-Treiber)
// 1 = Pin LOW → Treiber aktiv (TLC5917 OE, Gate-P-MOSFET u.ä.)
#define AN_ACTIVE_LOW 1
// Hub sendet BL:255, Panel bleibt dunkel → aktiv-HIGH PWM (nicht OE-invertiert).
#define BL_ACTIVE_LOW 0
// SR Kanäle 8-10 immer einschalten wenn BL > 0 (Backlight_CTRL aus .mcc)
#define BL_SR_ALWAYS_ON 1

// --- Timing ---
const unsigned long LOOP_INTERVAL_MS     = 10;
const unsigned long SEND_MIN_INTERVAL_MS = 10;
const unsigned long DEBOUNCE_MS          = 15;

unsigned long lastLoopTs      = 0;
unsigned long lastSendTs      = 0;
bool          forceSendNext   = false;

// --- Taster-Zustand ---
// Konvention: bit = 1 wenn Taster GEDRÜCKT (aktiv-LOW invertiert)
// → Bridge empfängt pressed=True bei state=1 → action_on feuert
uint8_t inputState     = 0x00;
uint8_t lastInputState = 0xFF;   // erzwingt ersten Send

// --- Debounce pro Bit ---
unsigned long lastBitAt[8];

// --- Serieller Parser ---
const int SERIAL_BUF_SIZE = 128;
char  serialBuf[SERIAL_BUF_SIZE];
int   serialBufPos = 0;

// ============================================================================
// Hilfsfunktionen
// ============================================================================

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

int parseIntAfter(const char* buf, const char* key) {
  const char* p = strstr(buf, key);
  if (!p) return -1;
  p += strlen(key);
  while (*p == ' ') p++;
  return atoi(p);
}

// ============================================================================
// PWM — Pin 9 / 10 (atmega32u4: Timer4 / Timer1)
// ============================================================================

static void writePwmPin(uint8_t pin, uint8_t level, bool activeLow) {
  uint8_t v = activeLow ? (uint8_t)(255 - level) : level;
  pinMode(pin, OUTPUT);
  if (v == 0)        digitalWrite(pin, LOW);
  else if (v >= 254) digitalWrite(pin, HIGH);
  else               analogWrite(pin, v);
}

void applyPwmOutputs() {
  writePwmPin(annunPWM,     desiredAnLevel, AN_ACTIVE_LOW);
  writePwmPin(backlightPWM, desiredBlLevel, BL_ACTIVE_LOW);
}

// ============================================================================
// Shift-Register Ausgang (2 Module, Latch-Puls nach shiftOut)
// ============================================================================

static uint8_t effectiveLed2() {
#if BL_SR_ALWAYS_ON
  if (desiredBlLevel > 0) return desiredLed2 | 0x07;  // SR Bits 8-10 immer EIN
#endif
  return desiredLed2;
}

void shiftOutLEDs(uint8_t l1, uint8_t l2) {
  digitalWrite(srLatchPin, LOW);
  shiftOut(srDataPin, srClockPin, MSBFIRST, l2);   // Modul 2 (Bits 8-15)
  shiftOut(srDataPin, srClockPin, MSBFIRST, l1);   // Modul 1 (Bits 0-7)
  digitalWrite(srLatchPin, HIGH);
}

void applyLEDOutputs() {
  shiftOutLEDs(desiredLed1, effectiveLed2());
  delayMicroseconds(5);
  applyPwmOutputs();
}

void setLEDState(uint8_t l1, uint8_t l2, uint8_t bl, uint8_t an) {
  desiredLed1    = l1;
  desiredLed2    = l2;
  desiredBlLevel = bl;
  desiredAnLevel = an;
  applyLEDOutputs();
}

// ============================================================================
// Boot-Test (kurzes Aufleuchten aller LEDs + Backlight)
// ============================================================================

void bootTest() {
  setLEDState(0xFF, 0xFF, 255, 255);
  delay(1500);
  setLEDState(0x00, 0x00, 0, 0);
  delay(300);
  applyPwmOutputs();
}

// ============================================================================
// Taster einlesen (aktiv-LOW: Taster gedrückt → Pin LOW → Bit = 1)
// ============================================================================

uint8_t readButtons() {
  uint8_t s = 0;
  if (!digitalRead(BTN_MODE_IGN)) s |= (1 << 7);   // InputShifter:7
  if (!digitalRead(BTN_MODE_NRM)) s |= (1 << 6);   // InputShifter:6
  if (!digitalRead(BTN_MODE_CRK)) s |= (1 << 5);   // InputShifter:5
  if (!digitalRead(BTN_ENG2_ON))  s |= (1 << 4);   // InputShifter:4
  if (!digitalRead(BTN_ENG1_ON))  s |= (1 << 3);   // InputShifter:3
  return s;
}

// ============================================================================
// Serieller Ausgang
// ============================================================================

void sendStatus(uint8_t in1) {
  // PUSH;IN1:XXXXXXXX;IN2:00000000;
  // IN2 immer 0 (keine weiteren Taster)
  Serial.print("PUSH;IN1:");
  Serial.print(bin8(in1));
  Serial.print(";IN2:00000000;\r\n");
}

void sendIdent() {
  Serial.print("IDENT:");
  Serial.print(PANEL_IDENT);
  Serial.print(";\r\n");
}

// ============================================================================
// Serieller Eingang — Token-Parser
// ============================================================================

void handleLedToken(const char* token) {
  // LED1:XXXXXXXX oder LED2:XXXXXXXX
  if (strncmp(token, "LED1:", 5) == 0) desiredLed1 = parseBin8(token + 5);
  else if (strncmp(token, "LED2:", 5) == 0) desiredLed2 = parseBin8(token + 5);
  // LED3/LED4 ignorieren (ENG-START hat nur 2 SR-Module)
}

void handlePwmToken(const char* token) {
  // BL:NNN oder AN:NNN
  if (strncmp(token, "BL:", 3) == 0) desiredBlLevel = (uint8_t)constrain(atoi(token + 3), 0, 255);
  else if (strncmp(token, "AN:", 3) == 0) desiredAnLevel = (uint8_t)constrain(atoi(token + 3), 0, 255);
}

void processToken(char* token) {
  if (!token || token[0] == '\0') return;

  // IDENT / REQ / VER
  if (strcmp(token, "REQ") == 0 || strcmp(token, "VER") == 0) {
    sendIdent();
    return;
  }
  if (strcmp(token, "PWMTEST") == 0) {
    setLEDState(0xFF, 0xFF, 255, 255);
    Serial.print("PWMTEST:OK;\r\n");
    pauseUntil = millis() + 3000;
    return;
  }
  if (strcmp(token, "BOOTTEST") == 0) {
    bootTest();
    return;
  }

  if (strncmp(token, "LED", 3) == 0) { handleLedToken(token); applyLEDOutputs(); return; }
  if (strncmp(token, "BL:", 3) == 0 || strncmp(token, "AN:", 3) == 0) {
    handlePwmToken(token);
    applyPwmOutputs();
    return;
  }
}

void processLine(char* line) {
  char* p = line;
  char* start = p;
  while (*p) {
    if (*p == ';') {
      *p = '\0';
      processToken(start);
      start = p + 1;
    }
    p++;
  }
  if (start < p && *start) processToken(start);
}

void readSerial() {
  while (Serial.available()) {
    char c = (char)Serial.read();
    if (c == '\r') continue;
    if (c == '\n') {
      if (serialBufPos > 0) {
        serialBuf[serialBufPos] = '\0';
        processLine(serialBuf);
        serialBufPos = 0;
      }
      return;
    }
    if (serialBufPos < SERIAL_BUF_SIZE - 1) serialBuf[serialBufPos++] = c;
  }
}

// ============================================================================
// setup / loop
// ============================================================================

void setup() {
  Serial.begin(115200);
  delay(500);

  pinMode(BTN_ENG1_ON,  INPUT_PULLUP);
  pinMode(BTN_ENG2_ON,  INPUT_PULLUP);
  pinMode(BTN_MODE_CRK, INPUT_PULLUP);
  pinMode(BTN_MODE_NRM, INPUT_PULLUP);
  pinMode(BTN_MODE_IGN, INPUT_PULLUP);

  pinMode(srLatchPin, OUTPUT);
  pinMode(srClockPin, OUTPUT);
  pinMode(srDataPin,  OUTPUT);
  digitalWrite(srLatchPin, HIGH);

  writePwmPin(annunPWM,     0, AN_ACTIVE_LOW);
  writePwmPin(backlightPWM, 0, BL_ACTIVE_LOW);

  for (int i = 0; i < 8; i++) lastBitAt[i] = 0;

  bootTest();

  sendIdent();
  identSentOnStart = true;
  lastInputState   = 0xFF;
  forceSendNext    = true;
}

void loop() {
  unsigned long now = millis();
  if (now - lastLoopTs < LOOP_INTERVAL_MS) return;
  lastLoopTs = now;

  readSerial();

  if (pauseUntil > 0 && now < pauseUntil) return;
  pauseUntil = 0;

  uint8_t raw = readButtons();

  // Bit-debounce: ändere nur Bits, die länger als DEBOUNCE_MS stabil waren
  uint8_t debounced = inputState;
  uint8_t diff = raw ^ inputState;
  for (int bit = 0; bit < 8; bit++) {
    if (!((diff >> bit) & 1)) continue;
    uint8_t rawBit = (raw >> bit) & 1;
    if (rawBit != ((debounced >> bit) & 1)) {
      if (now - lastBitAt[bit] >= DEBOUNCE_MS) {
        if (rawBit) debounced |= (1 << bit);
        else        debounced &= ~(1 << bit);
        lastBitAt[bit] = now;
      }
    }
  }
  inputState = debounced;

  bool changed = (inputState != lastInputState);
  if ((changed || forceSendNext) && (now - lastSendTs >= SEND_MIN_INTERVAL_MS)) {
    sendStatus(inputState);
    lastInputState = inputState;
    lastSendTs     = now;
    forceSendNext  = false;
  }
}
