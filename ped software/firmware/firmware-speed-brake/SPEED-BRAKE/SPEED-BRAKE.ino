// Speed Brake — Panel Hub / Fenix LVars (eigenständig, kein Crosstalk)
// Board: SparkFun Pro Micro 5V/16MHz
// speed.mfmc: Button Pin 5, Analog Pin 20 (A2) — Hall ohne mechanischen Anschlag
// Encoder: Pin 0 / Pin 1 (Host ignoriert Encoder — nur Hall/Poti)
// Backlight Pin 10, Annunciator Pin 9
// Fenix HubHop: L:A_FC_SPEEDBRAKE 0=RETRACT … 3=FULL

#include <ArduinoJson.h>
#include <EEPROM.h>
#include <avr/wdt.h>
#include "eeprom_sn_v3.h"

const int BTN_PIN = 5;
const int POT_PIN = A2; // Pin 20
const int ENC_A = 0;
const int ENC_B = 1;
const int ANNU_PWM = 9;
const int BL_PWM = 10;

const char* PANEL_IDENT = "SPEED-BRAKE, v1.4 Feltypaede";
static const char PANEL_SN_PREFIX[] = "SPD-";
static char CFG_SERIAL_NUMBER[10] = "";
const int EEPROM_SN_BASE = 0;

uint8_t desiredBl = 0;
uint8_t desiredAn = 0;
bool btnLast = false;
int potLast = -1;
int potFiltered = -1;
uint8_t encLast = 0;
int8_t encAccum = 0;
unsigned long lastLoop = 0;
unsigned long lastPotSend = 0;
unsigned long lastEncSend = 0;
unsigned long lastBtnChange = 0;
bool identSent = false;

static const int POT_AVG_SAMPLES = 8;
static const int POT_SEND_MIN_DELTA = 5;
static const int POT_SEND_MIN_MS = 25;
static const int POT_STABLE_BAND = 18;
static const int POT_STABLE_READS = 4;

static int potStableBuf[POT_STABLE_READS];
static int potStableCount = 0;

static void writePwm(uint8_t pin, uint8_t level) {
  if (level == 0) digitalWrite(pin, LOW);
  else if (level >= 254) digitalWrite(pin, HIGH);
  else analogWrite(pin, level);
}

static void applyPwm() {
  writePwm(ANNU_PWM, desiredAn);
  writePwm(BL_PWM, desiredBl);
}

static void sendReady() {
  StaticJsonDocument<96> doc;
  doc["status"] = "ready";
  doc["panel"] = "SPEED-BRAKE";
  doc["fw"] = "1.4";
  serializeJson(doc, Serial);
  Serial.print("\r\n");
}

static void sendIdent() {
  Serial.print("IDENT:");
  Serial.print(PANEL_IDENT);
  eeprom_sn_append_ident(PANEL_SN_PREFIX, CFG_SERIAL_NUMBER);
  Serial.print(";\r\n");
}

static void sendButton(bool pressed) {
  StaticJsonDocument<64> doc;
  doc["device"] = "Button";
  doc["state"] = pressed ? 1 : 0;
  serializeJson(doc, Serial);
  Serial.print("\r\n");
}

static void sendPot(int value) {
  StaticJsonDocument<64> doc;
  doc["device"] = "Analog Input";
  doc["value"] = value;
  serializeJson(doc, Serial);
  Serial.print("\r\n");
}

static void sendEnc(int dir) {
  if (dir == 0) return;
  StaticJsonDocument<48> doc;
  doc["device"] = "ENC1";
  doc["dir"] = dir;
  serializeJson(doc, Serial);
  Serial.print("\r\n");
}

static int readEncDir() {
  uint8_t state = (digitalRead(ENC_A) ? 1 : 0) | (digitalRead(ENC_B) ? 2 : 0);
  static const int8_t trans[16] = {
    0, -1,  1, 0,
    1,  0,  0, -1,
   -1,  0,  0, 1,
    0,  1, -1, 0
  };
  uint8_t idx = (encLast << 2) | state;
  encAccum += trans[idx];
  encLast = state;
  if (encAccum >= 2) {
    encAccum = 0;
    return 1;
  }
  if (encAccum <= -2) {
    encAccum = 0;
    return -1;
  }
  return 0;
}

static int readPotFiltered() {
  long sum = 0;
  for (int i = 0; i < POT_AVG_SAMPLES; i++) {
    sum += analogRead(POT_PIN);
    delayMicroseconds(180);
  }
  return (int)(sum / POT_AVG_SAMPLES);
}

static void handleHostLine(const String& line) {
  if (line == "REQ" || line.startsWith("REQ;") ||
      line == "VER" || line.startsWith("VER;") ||
      line.indexOf("\"probe\"") >= 0) {
    sendIdent();
    sendReady();
    return;
  }
  if (line.startsWith("BL:")) {
    desiredBl = (uint8_t)constrain(line.substring(3).toInt(), 0, 255);
    applyPwm();
    return;
  }
  if (line.startsWith("AN:")) {
    desiredAn = (uint8_t)constrain(line.substring(3).toInt(), 0, 255);
    applyPwm();
    return;
  }
}

void setup() {
  wdt_disable();
  pinMode(BTN_PIN, INPUT_PULLUP);
  pinMode(ENC_A, INPUT_PULLUP);
  pinMode(ENC_B, INPUT_PULLUP);
  pinMode(ANNU_PWM, OUTPUT);
  pinMode(BL_PWM, OUTPUT);
  encLast = (digitalRead(ENC_A) ? 1 : 0) | (digitalRead(ENC_B) ? 2 : 0);
  potFiltered = readPotFiltered();
  potLast = potFiltered;
  Serial.begin(115200);
  delay(400);
  eeprom_sn_load(EEPROM_SN_BASE, PANEL_SN_PREFIX, CFG_SERIAL_NUMBER, sizeof(CFG_SERIAL_NUMBER));
  sendIdent();
  sendReady();
  identSent = true;
  wdt_enable(WDTO_8S);
}

void loop() {
  wdt_reset();
  unsigned long now = millis();
  if (now - lastLoop < 8) return;
  lastLoop = now;

  while (Serial.available()) {
    String line = Serial.readStringUntil('\n');
    line.trim();
    if (line.length()) handleHostLine(line);
  }

  bool btn = !digitalRead(BTN_PIN);
  if (btn != btnLast && now - lastBtnChange >= 20) {
    lastBtnChange = now;
    btnLast = btn;
    sendButton(btn);
  }

  int pot = readPotFiltered();
  if (potFiltered < 0) {
    potFiltered = pot;
    potLast = pot;
  } else {
    potFiltered = (potFiltered * 5 + pot) / 6;
  }

  potStableBuf[potStableCount % POT_STABLE_READS] = potFiltered;
  potStableCount++;
  if (potStableCount >= POT_STABLE_READS) {
    int lo = potStableBuf[0], hi = potStableBuf[0];
    for (int i = 1; i < POT_STABLE_READS; i++) {
      if (potStableBuf[i] < lo) lo = potStableBuf[i];
      if (potStableBuf[i] > hi) hi = potStableBuf[i];
    }
    if ((hi - lo) <= POT_STABLE_BAND && abs(potFiltered - potLast) >= POT_SEND_MIN_DELTA) {
      potLast = potFiltered;
      if (now - lastPotSend >= POT_SEND_MIN_MS) {
        lastPotSend = now;
        sendPot(potFiltered);
      }
    }
  }

  int dir = readEncDir();
  if (dir != 0 && now - lastEncSend >= 15) {
    lastEncSend = now;
    sendEnc(dir);
  }
}
