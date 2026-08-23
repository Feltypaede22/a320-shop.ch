/*
 * OHP AIR COND — Fenix Control Panel Hub Firmware
 *
 * Projekt:  C:\Users\skytycoon\Desktop\ped software
 * Pfad:     firmware\firmware-air-cond\AIR_COND\
 * Mapping:  config\mappings\ohp_air_cond.json
 * Board:    Raspberry Pi Pico (RP2040) — Arduino-Pico Core
 *
 * Flash: BOOTSEL → UF2 auf RPI-RP2  oder Panel Hub Pico-Flash
 *
 * Protokoll USB-CDC 115200 (wie Hyd Fuel):
 *   Pico → IDENT:OHP-AIR-COND, v0.2.0, SN:...;
 *          {"device":"PACK1","state":1,"lvar":"S_OH_PNEUMATIC_PACK_1"}
 *          {"device":"PACK_FLOW","value":1,"label":"NORM"}
 *          {"device":"XBLEED","value":1,"label":"AUTO"}
 *          {"device":"TEMP_CKPT","value":512,"norm":0.500}
 *   Host → {"sr":4294967295}  AN:200;  BL:180;  LED1:/LED2:/LED3:/LED4:
 */

#include <Arduino.h>
#include "hardware_config.h"

#define DEBOUNCE_MS 12
#define SCAN_MS 2
#define POT_REPORT_MS 40
#define POT_DELTA_MIN 8
#define HEARTBEAT_MS 5000
#define LINE_BUF 192

// ---------------------------------------------------------------------------
static uint8_t sr_buf[8];
static bool sr_dirty = false;
static uint8_t an_level = 0;
static uint8_t bl_level = 0;

static bool pin_ok(uint8_t pin) {
    return pin != PIN_NC && pin <= 28;
}

static void sr_init() {
    if (!pin_ok(SHIFT_REGISTER.latch_pin)) {
        return;
    }
    pinMode(SHIFT_REGISTER.latch_pin, OUTPUT);
    pinMode(SHIFT_REGISTER.clock_pin, OUTPUT);
    pinMode(SHIFT_REGISTER.data_pin, OUTPUT);
    digitalWrite(SHIFT_REGISTER.latch_pin, LOW);
    digitalWrite(SHIFT_REGISTER.clock_pin, LOW);
    digitalWrite(SHIFT_REGISTER.data_pin, LOW);
    for (uint8_t i = 0; i < 8; i++) {
        sr_buf[i] = 0;
    }
    sr_dirty = true;
}

static void sr_flush() {
    if (!sr_dirty || !pin_ok(SHIFT_REGISTER.latch_pin)) {
        return;
    }
    digitalWrite(SHIFT_REGISTER.latch_pin, LOW);
    for (int i = (int)SHIFT_REGISTER.num_modules - 1; i >= 0; i--) {
        shiftOut(SHIFT_REGISTER.data_pin, SHIFT_REGISTER.clock_pin, MSBFIRST, sr_buf[i]);
    }
    digitalWrite(SHIFT_REGISTER.latch_pin, HIGH);
    sr_dirty = false;
}

static void sr_apply_mask(uint32_t mask) {
    for (uint8_t i = 0; i < SHIFT_REGISTER.num_modules; i++) {
        sr_buf[i] = 0;
    }
    for (uint8_t bit = 0; bit < SHIFT_REGISTER_BITS; bit++) {
        if ((mask >> bit) & 1u) {
            sr_buf[bit / 8] |= (uint8_t)(1u << (bit % 8));
        }
    }
    sr_dirty = true;
    sr_flush();
}

static void sr_set_byte(uint8_t idx, uint8_t value) {
    if (idx >= SHIFT_REGISTER.num_modules) {
        return;
    }
    sr_buf[idx] = value;
    sr_dirty = true;
}

static void write_pwm(uint8_t pin, uint8_t level, bool active_low) {
    if (!pin_ok(pin)) {
        return;
    }
    uint8_t v = active_low ? (uint8_t)(255 - level) : level;
    pinMode(pin, OUTPUT);
    if (v == 0) {
        digitalWrite(pin, LOW);
    } else if (v >= 254) {
        digitalWrite(pin, HIGH);
    } else {
        analogWrite(pin, v);
    }
}

static void apply_pwm() {
    for (uint8_t i = 0; i < PWM_OUTPUT_COUNT; i++) {
        if (strcmp(PWM_OUTPUTS[i].name, "Annunciator Brt") == 0) {
            write_pwm(PWM_OUTPUTS[i].pin, an_level, AN_ACTIVE_LOW);
        } else if (strcmp(PWM_OUTPUTS[i].name, "Backlight Brt") == 0) {
            write_pwm(PWM_OUTPUTS[i].pin, bl_level, BL_ACTIVE_LOW);
        }
    }
}

static void set_pwm_by_name(const char *name, uint8_t value) {
    if (strcmp(name, "Annunciator Brt") == 0 || strcmp(name, "AN") == 0) {
        an_level = value;
        apply_pwm();
        return;
    }
    if (strcmp(name, "Backlight Brt") == 0 || strcmp(name, "BL") == 0) {
        bl_level = value;
        apply_pwm();
    }
}

// ---------------------------------------------------------------------------
// Buttons (main + extra)
// ---------------------------------------------------------------------------
#define TOTAL_BUTTONS (BUTTON_COUNT + BUTTON_EXTRA_COUNT)

typedef struct {
    bool current;
    bool last_reported;
    uint32_t changed_at;
    bool wired;
} btn_state_t;

static btn_state_t btn_st[TOTAL_BUTTONS];

static const button_def_t *btn_def(uint8_t i) {
    if (i < BUTTON_COUNT) {
        return &BUTTONS[i];
    }
    return &BUTTONS_EXTRA[i - BUTTON_COUNT];
}

static void buttons_init() {
    for (uint8_t i = 0; i < TOTAL_BUTTONS; i++) {
        const button_def_t *b = btn_def(i);
        btn_st[i].wired = pin_ok(b->pin);
        if (!btn_st[i].wired) {
            btn_st[i].current = false;
            btn_st[i].last_reported = false;
            continue;
        }
        pinMode(b->pin, INPUT_PULLUP);
        bool pressed = !digitalRead(b->pin);
        btn_st[i].current = pressed;
        btn_st[i].last_reported = pressed;
        btn_st[i].changed_at = 0;
    }
}

static void send_button(const button_def_t *b, bool pressed) {
    Serial.printf(
        "{\"device\":\"%s\",\"state\":%d,\"lvar\":\"%s\"}\n",
        b->name,
        pressed ? 1 : 0,
        b->lvar
    );
}

static void buttons_scan(uint32_t now) {
    for (uint8_t i = 0; i < TOTAL_BUTTONS; i++) {
        if (!btn_st[i].wired) {
            continue;
        }
        const button_def_t *b = btn_def(i);
        bool pressed = !digitalRead(b->pin);
        btn_state_t *s = &btn_st[i];
        if (pressed != s->current) {
            s->current = pressed;
            s->changed_at = now;
        }
        if (s->current && !s->last_reported && (now - s->changed_at) >= DEBOUNCE_MS) {
            s->last_reported = true;
            send_button(b, true);
        } else if (!s->current && s->last_reported &&
                   (now - s->changed_at) >= DEBOUNCE_MS) {
            s->last_reported = false;
            send_button(b, false);
        }
    }
}

// ---------------------------------------------------------------------------
// Generic 3-pos rotary
// ---------------------------------------------------------------------------
typedef struct {
    const rotary_pos_def_t *positions;
    uint8_t count;
    const char *device;
    const char *lvar;
    int8_t last;
    int8_t pending;
    uint32_t changed_at;
} rotary_t;

static const char *flow_label(int8_t v) {
    if (v == 0) return "LO";
    if (v == 2) return "HI";
    if (v == 1) return "NORM";
    return "—";
}

static const char *xbleed_label(int8_t v) {
    if (v == 0) return "SHUT";
    if (v == 2) return "OPEN";
    if (v == 1) return "AUTO";
    return "—";
}

static void rotary_init(rotary_t *r) {
    r->last = -1;
    r->pending = -1;
    r->changed_at = 0;
    for (uint8_t i = 0; i < r->count; i++) {
        if (pin_ok(r->positions[i].pin)) {
            pinMode(r->positions[i].pin, INPUT_PULLUP);
        }
    }
}

static int8_t rotary_read(rotary_t *r) {
    for (uint8_t i = 0; i < r->count; i++) {
        if (!pin_ok(r->positions[i].pin)) {
            continue;
        }
        if (!digitalRead(r->positions[i].pin)) {
            return (int8_t)r->positions[i].value;
        }
    }
    return -1;
}

static void rotary_scan(rotary_t *r, uint32_t now, const char *(*label_fn)(int8_t)) {
    int8_t raw = rotary_read(r);
    if (raw != r->pending) {
        r->pending = raw;
        r->changed_at = now;
    }
    if (raw < 0) {
        return;
    }
    if (raw != r->last && (now - r->changed_at) >= DEBOUNCE_MS) {
        r->last = raw;
        Serial.printf(
            "{\"device\":\"%s\",\"value\":%d,\"label\":\"%s\",\"lvar\":\"%s\"}\n",
            r->device,
            (int)raw,
            label_fn(raw),
            r->lvar
        );
    }
}

static rotary_t rot_flow;
static rotary_t rot_xbleed;

// ---------------------------------------------------------------------------
// Pots
// ---------------------------------------------------------------------------
static int pot_last[POT_COUNT];
static bool pot_wired[POT_COUNT];

static void pots_init() {
    for (uint8_t i = 0; i < POT_COUNT; i++) {
        pot_wired[i] = pin_ok(POTS[i].pin);
        pot_last[i] = -9999;
        if (pot_wired[i]) {
            pinMode(POTS[i].pin, INPUT);
        }
    }
}

static int pot_read_scaled(uint8_t pin) {
    int v = analogRead(pin);
#if defined(ARDUINO_ARCH_RP2040)
    if (v > 1023) {
        v = v >> 2;
    }
#endif
    return constrain(v, 0, 1023);
}

static void pots_scan(uint32_t now) {
    static uint32_t last = 0;
    if (now - last < POT_REPORT_MS) {
        return;
    }
    last = now;
    for (uint8_t i = 0; i < POT_COUNT; i++) {
        if (!pot_wired[i]) {
            continue;
        }
        int v = pot_read_scaled(POTS[i].pin);
        if (abs(v - pot_last[i]) >= POT_DELTA_MIN) {
            pot_last[i] = v;
            float norm = (float)v / 1023.0f;
            Serial.printf(
                "{\"device\":\"%s\",\"value\":%d,\"norm\":%.3f,\"lvar\":\"%s\"}\n",
                POTS[i].name,
                v,
                (double)norm,
                POTS[i].lvar
            );
        }
    }
}

// ---------------------------------------------------------------------------
// Serial
// ---------------------------------------------------------------------------
static char line_buf[LINE_BUF];
static uint8_t line_len = 0;

static void send_ident() {
    Serial.printf(
        "IDENT:%s, v%s, SN:%s;\n",
        AIRCOND_PANEL_NAME,
        AIRCOND_FIRMWARE_VERSION,
        AIRCOND_BOARD_SERIAL
    );
}

static void send_ready() {
    Serial.printf(
        "{\"status\":\"ready\",\"panel\":\"%s\",\"fw\":\"%s\","
        "\"buttons\":%d,\"flow\":true,\"xbleed\":true,\"pots\":%d,"
        "\"annun_bits\":%d}\n",
        AIRCOND_PANEL_NAME,
        AIRCOND_FIRMWARE_VERSION,
        TOTAL_BUTTONS,
        POT_COUNT,
        SHIFT_REGISTER_BITS
    );
}

static uint8_t parse_bin8(const char *s) {
    uint8_t v = 0;
    for (int i = 0; s[i] == '0' || s[i] == '1'; i++) {
        v = (uint8_t)((v << 1) | (s[i] == '1' ? 1 : 0));
    }
    return v;
}

static void handle_json_device(const char *line) {
    const char *device_key = strstr(line, "\"device\"");
    const char *state_key = strstr(line, "\"state\"");
    if (!device_key || !state_key) {
        return;
    }
    const char *ns = strchr(device_key, ':');
    if (!ns) return;
    ns = strchr(ns, '"');
    if (!ns) return;
    ns++;
    const char *ne = strchr(ns, '"');
    if (!ne) return;
    char name[48];
    size_t nlen = (size_t)(ne - ns);
    if (nlen >= sizeof(name)) return;
    memcpy(name, ns, nlen);
    name[nlen] = '\0';
    int state = atoi(strchr(state_key, ':') + 1);
    if (state > 1) {
        set_pwm_by_name(name, (uint8_t)constrain(state, 0, 255));
    } else {
        set_pwm_by_name(name, state ? 255 : 0);
    }
}

static void handle_line(const char *line) {
    if (strstr(line, "\"probe\"") || strstr(line, "REQ") || strstr(line, "VER")) {
        send_ident();
        send_ready();
        return;
    }
    const char *sr = strstr(line, "\"sr\"");
    if (sr) {
        const char *num = strchr(sr, ':');
        if (num) {
            sr_apply_mask((uint32_t)strtoul(num + 1, NULL, 10));
        }
        return;
    }
    if (strncmp(line, "LED1:", 5) == 0) {
        sr_set_byte(0, parse_bin8(line + 5));
        sr_flush();
        return;
    }
    if (strncmp(line, "LED2:", 5) == 0) {
        sr_set_byte(1, parse_bin8(line + 5));
        sr_flush();
        return;
    }
    if (strncmp(line, "LED3:", 5) == 0) {
        sr_set_byte(2, parse_bin8(line + 5));
        sr_flush();
        return;
    }
    if (strncmp(line, "LED4:", 5) == 0) {
        sr_set_byte(3, parse_bin8(line + 5));
        sr_flush();
        return;
    }
    if (strncmp(line, "AN:", 3) == 0) {
        an_level = (uint8_t)constrain(atoi(line + 3), 0, 255);
        apply_pwm();
        return;
    }
    if (strncmp(line, "BL:", 3) == 0) {
        bl_level = (uint8_t)constrain(atoi(line + 3), 0, 255);
        apply_pwm();
        return;
    }
    if (strstr(line, "\"device\"")) {
        handle_json_device(line);
    }
}

static void protocol_poll() {
    while (Serial.available() > 0) {
        char c = (char)Serial.read();
        if (c == '\n' || c == '\r' || c == ';') {
            if (line_len > 0) {
                line_buf[line_len] = '\0';
                handle_line(line_buf);
                line_len = 0;
            }
            continue;
        }
        if (line_len < LINE_BUF - 1) {
            line_buf[line_len++] = c;
        } else {
            line_len = 0;
        }
    }
}

static void boot_test() {
    sr_apply_mask(0xFFFFFFFFu);
    an_level = 255;
    bl_level = 200;
    apply_pwm();
    delay(350);
    sr_apply_mask(0);
    an_level = 0;
    bl_level = 0;
    apply_pwm();
}

void setup() {
    pinMode(LED_BUILTIN, OUTPUT);
    Serial.begin(115200);
    unsigned long t0 = millis();
    while (!Serial && (millis() - t0) < 3000) {
        digitalWrite(LED_BUILTIN, (millis() / 200) % 2);
        delay(10);
    }
    digitalWrite(LED_BUILTIN, LOW);

    buttons_init();

    rot_flow.positions = FLOW_POSITIONS;
    rot_flow.count = FLOW_POS_COUNT;
    rot_flow.device = "PACK_FLOW";
    rot_flow.lvar = "S_OH_PNEUMATIC_PACK_FLOW";
    rotary_init(&rot_flow);

    rot_xbleed.positions = XBLEED_POSITIONS;
    rot_xbleed.count = XBLEED_POS_COUNT;
    rot_xbleed.device = "XBLEED";
    rot_xbleed.lvar = "S_OH_PNEUMATIC_XBLEED_SELECTOR";
    rotary_init(&rot_xbleed);

    pots_init();
    sr_init();
    apply_pwm();
    boot_test();
    send_ident();
    send_ready();

#if defined(ARDUINO_ARCH_RP2040)
    rp2040.wdt_begin(8000);
#endif
}

void loop() {
#if defined(ARDUINO_ARCH_RP2040)
    rp2040.wdt_reset();
#endif
    uint32_t now = millis();
    static uint32_t last_scan = 0;
    static uint32_t last_hb = 0;

    if (now - last_scan >= SCAN_MS) {
        buttons_scan(now);
        rotary_scan(&rot_flow, now, flow_label);
        rotary_scan(&rot_xbleed, now, xbleed_label);
        pots_scan(now);
        sr_flush();
        last_scan = now;
    }
    if (Serial && (now - last_hb) >= HEARTBEAT_MS) {
        send_ready();
        last_hb = now;
    }
    protocol_poll();
}
