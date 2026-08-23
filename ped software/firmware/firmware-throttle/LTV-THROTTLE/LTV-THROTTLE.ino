/*
 * LTV SIM A320 THROTTLE v1.4 — Arduino UNO R3 + EasyDriver A3967
 *
 * Verdrahtung (PDF Kap. 7 — Arduino → EasyDriver → Motor):
 *   Arduino D2  → EasyDriver STEP
 *   Arduino D3  → EasyDriver DIR
 *   Arduino D4  → EasyDriver ENABLE (LOW = Motor an, HIGH = aus)
 *   Arduino GND ↔ EasyDriver GND (Pflicht!)
 *   EasyDriver MS1/MS2 → GND (Ganzschritt, optional)
 *   EasyDriver A/B → Trim-Stepper (4 Leitungen)
 *   EasyDriver VMOT/GND → 12V 3A Netzteil
 *   D5/D6 AT Disengage · D7/D8 Trim Encoder · A0/A1 Throttle Pots
 */

#include <Arduino.h>
#include <string.h>

#define FW_VERSION "1.2"
#define PANEL_NAME "LTV-THROTTLE"

// Arduino → EasyDriver (Steuersignale)
static const uint8_t PIN_STEP = 2;
static const uint8_t PIN_DIR = 3;
static const uint8_t PIN_ENABLE = 4;
// EasyDriver Microstepping (optional — beide GND = Full Step)
static const int8_t PIN_MS1 = -1;
static const int8_t PIN_MS2 = -1;

static const uint8_t PIN_AT_DISC_L = 5;
static const uint8_t PIN_AT_DISC_R = 6;
static const uint8_t PIN_ENC_CLK = 7;
static const uint8_t PIN_ENC_DT = 8;
static const uint8_t PIN_POT_LEFT = A0;
static const uint8_t PIN_POT_RIGHT = A1;

static const long TRIM_MIN = -4000L;
static const long TRIM_MAX = 13500L;
// Display-Einheiten → EasyDriver-Schritte (Kalibrieren: voller Hub ≈ 2000 Schritte)
static const int MOTOR_STEPS_PER_DISPLAY = 8;
static const int TRIM_SYNC_MAX_STEPS = 600;
static const unsigned int STEP_PULSE_US = 1200;

struct DetentRow {
  int phys_min;
  int phys_max;
  int interp_val;
  uint8_t virtual_detent;
};

// PDF S.32–35 Beispielwerte — eigen kalibrieren!
static const DetentRow DETENTS_L[] = {
  {272, 279, 550, 0},
  {346, 363, 650, 1},
  {408, 415, 700, 2},
  {625, 639, 900, 3},
  {987, 1012, 950, 4},
  {1017, 1020, 1020, 5},
};
static const DetentRow DETENTS_R[] = {
  {272, 279, 550, 0},
  {346, 363, 650, 1},
  {408, 415, 700, 2},
  {625, 639, 900, 3},
  {987, 1012, 950, 4},
  {1017, 1020, 1020, 5},
};
static const uint8_t NUM_DETENTS = 6;

static bool motor_enabled = true;
static bool autotrim_motor_disable_led = false;
static bool autotrim_active = false;
static long trim_position = 0L;
static int last_enc_clk = HIGH;
static bool btn_l_last = true;
static bool btn_r_last = true;
static int last_pot_l = -1;
static int last_pot_r = -1;
static int last_input_l = -1;
static int last_input_r = -1;

static char serial_line[256];
static uint8_t serial_len = 0;

static void sendStatus();

static void sendIdent() {
  Serial.print(F("IDENT:"));
  Serial.print(PANEL_NAME);
  Serial.print(F(", v"));
  Serial.print(FW_VERSION);
  Serial.println(F(";"));
}

static void applyMotorEnablePin() {
  digitalWrite(PIN_ENABLE, motor_enabled ? LOW : HIGH);
}

static void setMotorEnabledDirect(bool on) {
  motor_enabled = on;
  autotrim_motor_disable_led = !on;
  applyMotorEnablePin();
}

static void setAutotrimMotorDisableLed(bool led_on) {
  autotrim_motor_disable_led = led_on;
  motor_enabled = !led_on;
  applyMotorEnablePin();
}

static void setAutotrimActive(bool on) {
  autotrim_active = on;
}

static int resolvePotInput(int raw, const DetentRow *table) {
  for (uint8_t i = 0; i < NUM_DETENTS; ++i) {
    if (raw >= table[i].phys_min && raw <= table[i].phys_max) {
      return table[i].interp_val;
    }
  }
  for (uint8_t i = 0; i < NUM_DETENTS - 1; ++i) {
    const int lo_max = table[i].phys_max;
    const int hi_min = table[i + 1].phys_min;
    if (raw > lo_max && raw < hi_min) {
      const int lo_val = table[i].interp_val;
      const int hi_val = table[i + 1].interp_val;
      const int span = hi_min - lo_max;
      if (span <= 0) {
        return lo_val;
      }
      const long delta = (long)(raw - lo_max) * (long)(hi_val - lo_val);
      return lo_val + (int)(delta / span);
    }
  }
  if (raw < table[0].phys_min) {
    return table[0].interp_val;
  }
  return table[NUM_DETENTS - 1].interp_val;
}

static int resolveVirtualDetent(int raw, const DetentRow *table) {
  for (uint8_t i = 0; i < NUM_DETENTS; ++i) {
    if (raw >= table[i].phys_min && raw <= table[i].phys_max) {
      return (int)table[i].virtual_detent;
    }
  }
  for (uint8_t i = 0; i < NUM_DETENTS - 1; ++i) {
    const int mid = (table[i].phys_max + table[i + 1].phys_min) / 2;
    if (raw <= mid) {
      return (int)table[i].virtual_detent;
    }
  }
  return (int)table[NUM_DETENTS - 1].virtual_detent;
}

static void stepMotorRaw(int steps, bool clockwise) {
  if (!motor_enabled || steps <= 0) {
    return;
  }
  digitalWrite(PIN_DIR, clockwise ? HIGH : LOW);
  delayMicroseconds(50);
  for (int i = 0; i < steps; ++i) {
    digitalWrite(PIN_STEP, HIGH);
    delayMicroseconds(STEP_PULSE_US);
    digitalWrite(PIN_STEP, LOW);
    delayMicroseconds(STEP_PULSE_US);
  }
}

static void stepMotor(int steps, bool clockwise) {
  stepMotorRaw(steps, clockwise);
  trim_position += clockwise ? steps : -steps;
  if (trim_position < TRIM_MIN) {
    trim_position = TRIM_MIN;
  }
  if (trim_position > TRIM_MAX) {
    trim_position = TRIM_MAX;
  }
}

static void syncTrimToTarget(long target, bool move_motor) {
  if (target < TRIM_MIN) {
    target = TRIM_MIN;
  }
  if (target > TRIM_MAX) {
    target = TRIM_MAX;
  }
  const long diff = target - trim_position;
  if (move_motor && motor_enabled && diff != 0) {
    long motor_steps = (labs(diff) * MOTOR_STEPS_PER_DISPLAY) / 100L;
    if (motor_steps < 1) {
      motor_steps = 1;
    }
    if (motor_steps > TRIM_SYNC_MAX_STEPS) {
      motor_steps = TRIM_SYNC_MAX_STEPS;
    }
    stepMotorRaw((int)motor_steps, diff > 0);
    if (labs(diff) <= 100) {
      trim_position = target;
    } else {
      trim_position += (diff > 0) ? (motor_steps * 100L / MOTOR_STEPS_PER_DISPLAY)
                                  : -(motor_steps * 100L / MOTOR_STEPS_PER_DISPLAY);
      if ((diff > 0 && trim_position > target) || (diff < 0 && trim_position < target)) {
        trim_position = target;
      }
    }
  } else {
    trim_position = target;
  }
}

static int readPot(uint8_t pin) {
  long sum = 0;
  for (uint8_t n = 0; n < 4; ++n) {
    sum += analogRead(pin);
    delay(1);
  }
  return (int)(sum / 4);
}

static void pollEncoder() {
  if (autotrim_active) {
    return;
  }
  if (motor_enabled) {
    return;
  }
  int clk = digitalRead(PIN_ENC_CLK);
  if (clk != last_enc_clk && clk == LOW) {
    bool dt = digitalRead(PIN_ENC_DT);
    bool cw = (dt != clk);
    stepMotor(2, cw);
    sendStatus();
  }
  last_enc_clk = clk;
}

static void sendStatus() {
  const int pot_l = readPot(PIN_POT_LEFT);
  const int pot_r = readPot(PIN_POT_RIGHT);
  const int input_l = resolvePotInput(pot_l, DETENTS_L);
  const int input_r = resolvePotInput(pot_r, DETENTS_R);
  const int detent_l = resolveVirtualDetent(pot_l, DETENTS_L);
  const int detent_r = resolveVirtualDetent(pot_r, DETENTS_R);
  const bool disc_l = digitalRead(PIN_AT_DISC_L) == LOW;
  const bool disc_r = digitalRead(PIN_AT_DISC_R) == LOW;

  Serial.print(F("{\"status\":\"ok\""));
  Serial.print(F(",\"pot_l\":"));
  Serial.print(pot_l);
  Serial.print(F(",\"pot_r\":"));
  Serial.print(pot_r);
  Serial.print(F(",\"thr_left_pot_raw\":"));
  Serial.print(pot_l);
  Serial.print(F(",\"thr_right_pot_raw\":"));
  Serial.print(pot_r);
  Serial.print(F(",\"input_l\":"));
  Serial.print(input_l);
  Serial.print(F(",\"input_r\":"));
  Serial.print(input_r);
  Serial.print(F(",\"detent_l\":"));
  Serial.print(detent_l);
  Serial.print(F(",\"detent_r\":"));
  Serial.print(detent_r);
  Serial.print(F(",\"disc_l\":"));
  Serial.print(disc_l ? 1 : 0);
  Serial.print(F(",\"disc_r\":"));
  Serial.print(disc_r ? 1 : 0);
  Serial.print(F(",\"trim\":"));
  Serial.print(trim_position);
  Serial.print(F(",\"trim_display\":"));
  Serial.print(trim_position);
  Serial.print(F(",\"trim_min\":"));
  Serial.print(TRIM_MIN);
  Serial.print(F(",\"trim_max\":"));
  Serial.print(TRIM_MAX);
  Serial.print(F(",\"motor_en\":"));
  Serial.print(motor_enabled ? 1 : 0);
  Serial.print(F(",\"stepper_enable_led\":"));
  Serial.print(autotrim_motor_disable_led ? 1 : 0);
  Serial.print(F(",\"autotrim\":"));
  Serial.print(autotrim_active ? 1 : 0);
  Serial.print(F(",\"encoder_allowed\":"));
  Serial.print((!autotrim_active && !motor_enabled) ? 1 : 0);
  Serial.println(F("}"));
}

static void maybeEmitPotEvents(int pot_l, int pot_r, int input_l, int input_r) {
  if (pot_l != last_pot_l) {
    last_pot_l = pot_l;
    Serial.print(F("{\"device\":\"ThrottlePotLeft\",\"value\":"));
    Serial.print(pot_l);
    Serial.println(F("}"));
  }
  if (pot_r != last_pot_r) {
    last_pot_r = pot_r;
    Serial.print(F("{\"device\":\"ThrottlePotRight\",\"value\":"));
    Serial.print(pot_r);
    Serial.println(F("}"));
  }
  if (input_l != last_input_l) {
    last_input_l = input_l;
    Serial.print(F("{\"device\":\"L:A_FC_THROTTLE_LEFT_INPUT\",\"value\":"));
    Serial.print(input_l);
    Serial.println(F("}"));
  }
  if (input_r != last_input_r) {
    last_input_r = input_r;
    Serial.print(F("{\"device\":\"L:A_FC_THROTTLE_RIGHT_INPUT\",\"value\":"));
    Serial.print(input_r);
    Serial.println(F("}"));
  }
}

static void handleLine(const char *line) {
  if (strncmp(line, "REQ", 3) == 0 || strncmp(line, "VER", 3) == 0) {
    sendIdent();
    sendStatus();
    return;
  }
  if (strstr(line, "\"probe\"") != nullptr) {
    sendIdent();
    return;
  }
  if (strstr(line, "\"read\"") != nullptr || strstr(line, "\"cmd\":\"read\"") != nullptr) {
    sendStatus();
    return;
  }
  if (strstr(line, "\"cmd\":\"step\"") != nullptr) {
    int dir = 1;
    int steps = 10;
    const char *dp = strstr(line, "\"dir\":");
    if (dp) {
      dir = atoi(dp + 6);
    }
    const char *sp = strstr(line, "\"steps\":");
    if (sp) {
      steps = atoi(sp + 8);
    }
    stepMotor(steps, dir >= 0);
    sendStatus();
    return;
  }
  if (strstr(line, "\"device\":\"STEPPER_ENABLE\"") != nullptr ||
      strstr(line, "\"device\":\"AUTOTRIM_MOTOR_DISABLE\"") != nullptr) {
    const char *st = strstr(line, "\"state\":");
    const int led_on = st ? (atoi(st + 8) != 0) : 0;
    setAutotrimMotorDisableLed(led_on != 0);
    Serial.print(F("{\"device\":\"STEPPER_ENABLE\",\"state\":"));
    Serial.print(autotrim_motor_disable_led ? 1 : 0);
    Serial.println(F("}"));
    sendStatus();
    return;
  }
  if (strstr(line, "\"device\":\"AUTOTRIM\"") != nullptr) {
    const char *st = strstr(line, "\"state\":");
    const int on = st ? (atoi(st + 8) != 0) : 0;
    setAutotrimActive(on != 0);
    sendStatus();
    return;
  }
  if (strstr(line, "\"cmd\":\"enable\"") != nullptr) {
    const char *op = strstr(line, "\"on\":");
    int on = 1;
    if (op) {
      on = atoi(op + 5);
    }
    setMotorEnabledDirect(on != 0);
    sendStatus();
    return;
  }
  if (strstr(line, "\"cmd\":\"trim_set\"") != nullptr || strstr(line, "\"cmd\":\"trim_sync\"") != nullptr) {
    const char *tp = strstr(line, "\"pos\":");
    const char *tt = strstr(line, "\"target\":");
    long target = trim_position;
    if (tp) {
      target = atol(tp + 6);
    } else if (tt) {
      target = atol(tt + 9);
    }
    const bool move = strstr(line, "\"move\":0") == nullptr;
    syncTrimToTarget(target, move);
    sendStatus();
    return;
  }
}

static void pollSerial() {
  while (Serial.available() > 0) {
    char c = (char)Serial.read();
    if (c == '\n' || c == '\r') {
      if (serial_len > 0) {
        serial_line[serial_len] = '\0';
        handleLine(serial_line);
        serial_len = 0;
      }
      continue;
    }
    if (serial_len < sizeof(serial_line) - 1) {
      serial_line[serial_len++] = c;
    }
  }
}

void setup() {
  pinMode(PIN_STEP, OUTPUT);
  pinMode(PIN_DIR, OUTPUT);
  pinMode(PIN_ENABLE, OUTPUT);
  if (PIN_MS1 >= 0) {
    pinMode((uint8_t)PIN_MS1, OUTPUT);
    digitalWrite((uint8_t)PIN_MS1, LOW);
  }
  if (PIN_MS2 >= 0) {
    pinMode((uint8_t)PIN_MS2, OUTPUT);
    digitalWrite((uint8_t)PIN_MS2, LOW);
  }
  pinMode(PIN_AT_DISC_L, INPUT_PULLUP);
  pinMode(PIN_AT_DISC_R, INPUT_PULLUP);
  pinMode(PIN_ENC_CLK, INPUT_PULLUP);
  pinMode(PIN_ENC_DT, INPUT_PULLUP);
  digitalWrite(PIN_STEP, LOW);
  digitalWrite(PIN_DIR, LOW);
  setMotorEnabledDirect(true);
  Serial.begin(115200);
  delay(400);
  sendIdent();
  sendStatus();
}

void loop() {
  pollSerial();
  pollEncoder();

  const int pot_l = readPot(PIN_POT_LEFT);
  const int pot_r = readPot(PIN_POT_RIGHT);
  const int input_l = resolvePotInput(pot_l, DETENTS_L);
  const int input_r = resolvePotInput(pot_r, DETENTS_R);
  maybeEmitPotEvents(pot_l, pot_r, input_l, input_r);

  bool disc_l = digitalRead(PIN_AT_DISC_L) == LOW;
  bool disc_r = digitalRead(PIN_AT_DISC_R) == LOW;
  if (disc_l != btn_l_last || disc_r != btn_r_last) {
    btn_l_last = disc_l;
    btn_r_last = disc_r;
    Serial.print(F("{\"device\":\"AT_DISC_L\",\"state\":"));
    Serial.print(disc_l ? 1 : 0);
    Serial.println(F("}"));
    Serial.print(F("{\"device\":\"AT_DISC_R\",\"state\":"));
    Serial.print(disc_r ? 1 : 0);
    Serial.println(F("}"));
  }
  delay(2);
}
