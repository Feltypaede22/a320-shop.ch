/*
 * OHP LIGHT — Fenix Control Panel Hub Firmware v0.3.31
 *
 * Protokoll 115200:
 *   IDENT:OHP-LIGHT, v0.3.31, SN:...;
 *
 * v0.3.31: Feinere Pot-Delta (Integ reagiert früher auf GP26-Hub ~0..210).
 */

#include <Arduino.h>
#include "hardware_config.h"

static uint16_t isr_read();

#define DEBOUNCE_MS 12
#define SEATBELT_DEBOUNCE_MS 60
#define MODESEL_DEBOUNCE_MS 80
#define MANVS_DN_DEBOUNCE_MS 50
#define TRIAD_STABLE_MS 40
#define MANVS_HOLD_MS 700
#define POT_GUARD_MS 250
#define SCAN_MS 2
#define HEARTBEAT_MS 5000
#define LINE_BUF 192

static uint32_t manvs_hold_until = 0;
static uint32_t pot_guard_until = 0;

typedef struct {
    bool current;
    bool last_reported;
    uint32_t changed_at;
    bool wired;
} btn_state_t;

static uint8_t sr_buf[8];
static bool sr_dirty = false;
static uint8_t an_level = 0;
static uint8_t bl_level = 0;
static uint16_t isr_raw = 0;
static btn_state_t btn_st[BUTTON_COUNT];
static char line_buf[LINE_BUF];
static uint8_t line_len = 0;

/* Land 3-Pos: 2=ON, 1=OFF, 0=RETRACT, -1=unbekannt */
typedef struct {
    int8_t last;
    int8_t pending;
    uint32_t stable_since;
} land_tri_t;

static land_tri_t land_l = {-1, -1, 0};
static land_tri_t land_r = {-1, -1, 0};

static bool is_land_device(const char *name) {
    return strcmp(name, "L Land On") == 0 || strcmp(name, "L Land Retract") == 0 ||
           strcmp(name, "R Land On") == 0 || strcmp(name, "R Land Retract") == 0;
}

static bool is_triad_managed(const char *name) {
    return is_land_device(name) ||
           strcmp(name, "Emer Exit On") == 0 || strcmp(name, "Emer Exit Arm") == 0 ||
           strcmp(name, "No Smoking On") == 0 || strcmp(name, "No Smoking Off") == 0 ||
           strcmp(name, "Dome Brt") == 0 || strcmp(name, "Dome Off") == 0;
}

static bool contact_by_name(const char *name) {
    for (uint8_t i = 0; i < BUTTON_COUNT; i++) {
        if (strcmp(BUTTONS[i].name, name) != 0) continue;
        if (!btn_st[i].wired) return false;
        return btn_st[i].current;
    }
    return false;
}

static void land_emit_transition(
    const char *on_dev, const char *ret_dev, int8_t from, int8_t to
) {
    if (from == 2) Serial.printf("{\"device\":\"%s\",\"state\":0}\n", on_dev);
    if (from == 0) Serial.printf("{\"device\":\"%s\",\"state\":0}\n", ret_dev);
    if (to == 2) Serial.printf("{\"device\":\"%s\",\"state\":1}\n", on_dev);
    if (to == 0) Serial.printf("{\"device\":\"%s\",\"state\":1}\n", ret_dev);
    /* OFF: nur Releases → Bridge action_off schreibt 1 */
}

static void land_update(
    land_tri_t *st,
    const char *on_dev,
    const char *ret_dev,
    bool on_contact,
    bool ret_contact,
    uint32_t now,
    bool force
) {
    int8_t raw = on_contact ? 2 : (ret_contact ? 0 : 1);
    if (raw != st->pending) {
        st->pending = raw;
        st->stable_since = now;
    }
    if (!force && (now - st->stable_since) < TRIAD_STABLE_MS) return;
    if (!force && st->last == st->pending) return;
    if (st->last < 0 || force) {
        /* Erstkontakt / Snapshot — Endlage ODER Mitte (DIM/ARM) melden */
        if (st->pending == 2) {
            Serial.printf("{\"device\":\"%s\",\"state\":1}\n", on_dev);
        } else if (st->pending == 0) {
            Serial.printf("{\"device\":\"%s\",\"state\":1}\n", ret_dev);
        } else {
            /* Mitte: action_off am ON-Kontakt → DIM/ARM (=1) */
            Serial.printf("{\"device\":\"%s\",\"state\":0}\n", on_dev);
        }
        st->last = st->pending;
        return;
    }
    land_emit_transition(on_dev, ret_dev, st->last, st->pending);
    st->last = st->pending;
}

static void land_scan(uint32_t now, bool force) {
    land_update(
        &land_l, "L Land On", "L Land Retract",
        contact_by_name("L Land On"), contact_by_name("L Land Retract"), now, force
    );
    land_update(
        &land_r, "R Land On", "R Land Retract",
        contact_by_name("R Land On"), contact_by_name("R Land Retract"), now, force
    );
}

/* Smoking: On=2, Off=0, Mitte AUTO=1 (beide los) — wie Land */
static land_tri_t smoke_tri = {-1, -1, 0};

static void smoke_scan(uint32_t now, bool force) {
    land_update(
        &smoke_tri, "No Smoking On", "No Smoking Off",
        contact_by_name("No Smoking On"), contact_by_name("No Smoking Off"), now, force
    );
}

/* Emer (Fenix MCC): On-Kontakt=ON(2), „Arm“-Kontakt=OFF(0), Mitte=ARM(1) */
static land_tri_t emer_tri = {-1, -1, 0};

static void emer_scan(uint32_t now, bool force) {
    land_update(
        &emer_tri, "Emer Exit On", "Emer Exit Arm",
        contact_by_name("Emer Exit On"), contact_by_name("Emer Exit Arm"), now, force
    );
}

/* Dome: Brt=2, Off=0, Mitte=DIM=1 */
static land_tri_t dome_tri = {-1, -1, 0};

static void dome_scan(uint32_t now, bool force) {
    land_update(
        &dome_tri, "Dome Brt", "Dome Off",
        contact_by_name("Dome Brt"), contact_by_name("Dome Off"), now, force
    );
}

#define POT_DELTA 20
#define POT_INTEG_DELTA 12
#define POT_SCAN_MS 60
#define POT_EMIT_MS 120
#define ADC_DUMP_MS 1000
#define ADC_SAMPLES 8
#define ADC_SETTLE_US 80
#define INTEG_BIND_SWING 120

static int16_t pot_ldg_ema = -1;
static int16_t pot_ldg_last = -1;
static uint32_t pot_ldg_emit_at = 0;
static int16_t pot_integ_ema = -1;
static int16_t pot_integ_last = -1;
static uint32_t pot_integ_emit_at = 0;
static uint8_t integ_pin = 26; /* Default: einziger Live-ADC am Pico */
static int16_t adc_min[3] = {2000, 2000, 2000}; /* 26,27,28 */
static int16_t adc_max[3] = {-1, -1, -1};
static bool integ_bound = false;

static int adc_read_avg(uint8_t pin) {
    (void)analogRead(pin);
    delayMicroseconds(ADC_SETTLE_US);
    uint32_t sum = 0;
    for (uint8_t i = 0; i < ADC_SAMPLES; i++) {
        sum += (uint32_t)analogRead(pin);
        delayMicroseconds(10);
    }
    return (int)(sum / ADC_SAMPLES);
}

static bool pot_emit(
    const char *device,
    int raw,
    int16_t *ema,
    int16_t *last,
    uint32_t *emit_at,
    uint32_t now,
    int delta
) {
    if (*ema < 0) *ema = (int16_t)raw;
    else *ema = (int16_t)((*ema * 3 + raw) / 4);
    if (
        (*last < 0 || abs((int)*ema - (int)*last) >= delta) &&
        (now - *emit_at) >= POT_EMIT_MS
    ) {
        *last = *ema;
        *emit_at = now;
        Serial.printf("{\"device\":\"%s\",\"value\":%d}\n", device, (int)*ema);
        return true;
    }
    return false;
}

static void pots_scan(uint32_t now) {
    static uint32_t last = 0;
    static uint32_t last_dump = 0;
    if (now - last < POT_SCAN_MS) return;
    last = now;

    int v26 = adc_read_avg(26);
    int v27 = adc_read_avg(27);
    int v28 = adc_read_avg(28);
    const int vals[3] = {v26, v27, v28};
    for (uint8_t i = 0; i < 3; i++) {
        if (vals[i] < adc_min[i]) adc_min[i] = (int16_t)vals[i];
        if (vals[i] > adc_max[i]) adc_max[i] = (int16_t)vals[i];
    }

    /* Eigenen Integ-Pin erkennen (27/28), sonst GP26 = Live-Pot ohne Kalibrierung */
    if (!integ_bound) {
        int s26 = (int)adc_max[0] - (int)adc_min[0];
        int s27 = (int)adc_max[1] - (int)adc_min[1];
        int s28 = (int)adc_max[2] - (int)adc_min[2];
        if (s27 >= INTEG_BIND_SWING && s27 > s26 + 40 && s27 >= s28) {
            integ_pin = 27;
            integ_bound = true;
            Serial.printf(
                "{\"integ_bind\":27,\"swing\":%d,\"min\":%d,\"max\":%d}\n",
                s27, (int)adc_min[1], (int)adc_max[1]
            );
        } else if (s28 >= INTEG_BIND_SWING && s28 > s26 + 40 && s28 > s27) {
            integ_pin = 28;
            integ_bound = true;
            Serial.printf(
                "{\"integ_bind\":28,\"swing\":%d,\"min\":%d,\"max\":%d}\n",
                s28, (int)adc_min[2], (int)adc_max[2]
            );
        }
    }

    bool moved = false;
    if (pot_emit("Ldg Elev", v26, &pot_ldg_ema, &pot_ldg_last,
                 &pot_ldg_emit_at, now, POT_DELTA)) {
        moved = true;
    }

    int raw_integ = v26;
    if (integ_pin == 27) raw_integ = v27;
    else if (integ_pin == 28) raw_integ = v28;
    if (pot_emit("Integ Lt", raw_integ, &pot_integ_ema, &pot_integ_last,
                 &pot_integ_emit_at, now, POT_INTEG_DELTA)) {
        moved = true;
    }

    if ((now - last_dump) >= ADC_DUMP_MS) {
        last_dump = now;
        Serial.printf(
            "{\"adc\":{\"26\":%d,\"27\":%d,\"28\":%d},"
            "\"swing\":{\"26\":%d,\"27\":%d,\"28\":%d},"
            "\"integ_pin\":%u,\"note\":\"integ_live\",\"fw\":\"%s\"}\n",
            v26, v27, v28,
            (int)adc_max[0] - (int)adc_min[0],
            (int)adc_max[1] - (int)adc_min[1],
            (int)adc_max[2] - (int)adc_min[2],
            (unsigned)integ_pin,
            OHPLIGHT_FIRMWARE_VERSION
        );
    }
    if (moved) pot_guard_until = now + POT_GUARD_MS;
}

static bool pin_ok(uint8_t pin) {
    return pin != PIN_NC && pin <= 29;
}

static bool isr_ok(uint8_t bit) {
    return bit != ISR_NC && bit < INPUT_SHIFT_REGISTER_BITS;
}

static bool contact_active(uint8_t pin, uint8_t isr_bit) {
    const bool gpio = pin_ok(pin) && !digitalRead(pin);
    const bool isr = isr_ok(isr_bit) && ((isr_raw >> isr_bit) & 1u);
    if (pin_ok(pin) && isr_ok(isr_bit)) return gpio || isr;
    if (pin_ok(pin)) return gpio;
    if (isr_ok(isr_bit)) return isr;
    return false;
}

static void sr_init() {
    if (!pin_ok(SHIFT_REGISTER.latch_pin)) return;
    pinMode(SHIFT_REGISTER.latch_pin, OUTPUT);
    pinMode(SHIFT_REGISTER.clock_pin, OUTPUT);
    pinMode(SHIFT_REGISTER.data_pin, OUTPUT);
    digitalWrite(SHIFT_REGISTER.latch_pin, LOW);
    digitalWrite(SHIFT_REGISTER.clock_pin, LOW);
    digitalWrite(SHIFT_REGISTER.data_pin, LOW);
    memset(sr_buf, 0, sizeof(sr_buf));
    sr_dirty = true;
}

static void sr_flush() {
    if (!sr_dirty || !pin_ok(SHIFT_REGISTER.latch_pin)) return;
    digitalWrite(SHIFT_REGISTER.latch_pin, LOW);
    for (int i = (int)SHIFT_REGISTER.num_modules - 1; i >= 0; i--) {
        shiftOut(SHIFT_REGISTER.data_pin, SHIFT_REGISTER.clock_pin, MSBFIRST, sr_buf[i]);
    }
    digitalWrite(SHIFT_REGISTER.latch_pin, HIGH);
    sr_dirty = false;
}

static void sr_apply_mask(uint32_t mask) {
    for (uint8_t i = 0; i < SHIFT_REGISTER.num_modules; i++) sr_buf[i] = 0;
    for (uint8_t bit = 0; bit < SHIFT_REGISTER_BITS; bit++) {
        if ((mask >> bit) & 1u) {
            sr_buf[bit / 8] |= (uint8_t)(1u << (bit % 8));
        }
    }
    sr_dirty = true;
    sr_flush();
}

static void sr_set_byte(uint8_t idx, uint8_t value) {
    if (idx >= SHIFT_REGISTER.num_modules) return;
    sr_buf[idx] = value;
    sr_dirty = true;
}

static void isr_init() {
    if (!pin_ok(INPUT_SHIFT_REGISTER.latch_pin)) return;
    pinMode(INPUT_SHIFT_REGISTER.latch_pin, OUTPUT);
    pinMode(INPUT_SHIFT_REGISTER.clock_pin, OUTPUT);
    pinMode(INPUT_SHIFT_REGISTER.data_pin, INPUT);
    digitalWrite(INPUT_SHIFT_REGISTER.latch_pin, HIGH);
    digitalWrite(INPUT_SHIFT_REGISTER.clock_pin, LOW);
}

static uint16_t reverse16(uint16_t v) {
    uint16_t r = 0;
    for (uint8_t i = 0; i < 16; i++) {
        if (v & (1u << i)) r |= (uint16_t)(1u << (15 - i));
    }
    return r;
}

static uint16_t isr_read() {
    if (!pin_ok(INPUT_SHIFT_REGISTER.latch_pin)) return 0;
    digitalWrite(INPUT_SHIFT_REGISTER.latch_pin, LOW);
    delayMicroseconds(5);
    digitalWrite(INPUT_SHIFT_REGISTER.latch_pin, HIGH);
    delayMicroseconds(5);
    uint8_t raw1 = shiftIn(
        INPUT_SHIFT_REGISTER.data_pin, INPUT_SHIFT_REGISTER.clock_pin, MSBFIRST
    );
    uint8_t raw2 = shiftIn(
        INPUT_SHIFT_REGISTER.data_pin, INPUT_SHIFT_REGISTER.clock_pin, MSBFIRST
    );
    // Active-low Kontakte, dann Bit0↔Bit15 — entspricht MF ExtPin 0..15.
    uint16_t packed =
        (uint16_t)((uint8_t)~raw1) | ((uint16_t)((uint8_t)~raw2) << 8);
    return reverse16(packed);
}

static void write_pwm(uint8_t pin, uint8_t level, bool active_low) {
    if (!pin_ok(pin)) return;
    uint8_t v = active_low ? (uint8_t)(255 - level) : level;
    pinMode(pin, OUTPUT);
    if (v == 0) digitalWrite(pin, LOW);
    else if (v >= 254) digitalWrite(pin, HIGH);
    else analogWrite(pin, v);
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
    } else if (strcmp(name, "Backlight Brt") == 0 || strcmp(name, "BL") == 0) {
        bl_level = value;
        apply_pwm();
    }
}

static void buttons_init() {
    for (uint8_t i = 0; i < BUTTON_COUNT; i++) {
        const button_def_t *b = &BUTTONS[i];
        btn_st[i].wired = pin_ok(b->pin) || isr_ok(b->isr_bit);
        if (!btn_st[i].wired) {
            btn_st[i].current = false;
            btn_st[i].last_reported = false;
            continue;
        }
        if (pin_ok(b->pin)) pinMode(b->pin, INPUT_PULLUP);
        bool pressed = contact_active(b->pin, b->isr_bit);
        btn_st[i].current = pressed;
        btn_st[i].last_reported = pressed;
        btn_st[i].changed_at = 0;
    }
}

static bool is_manvs_name(const char *name) {
    return strcmp(name, "Man VS Ctl Up") == 0 || strcmp(name, "Man VS Ctl Dn") == 0;
}

static bool is_pot_noise_name(const char *name) {
    return strcmp(name, "Mode Sel") == 0 ||
           strcmp(name, "Man VS Ctl Dn") == 0 ||
           strcmp(name, "Stby Compass") == 0;
}

static void buttons_scan(uint32_t now) {
    /* Pots zuerst — Guard muss vor GPIO-Scan aktiv sein */
    pots_scan(now);
    const bool pot_guard = (now < pot_guard_until);

    /* Pass 1: ManVS — bei Pot-Drehung GPIO-Dn unterdrücken */
    bool hold_pin_active = false;
    for (uint8_t i = 0; i < BUTTON_COUNT; i++) {
        if (!btn_st[i].wired || !is_manvs_name(BUTTONS[i].name)) continue;
        bool pressed = contact_active(BUTTONS[i].pin, BUTTONS[i].isr_bit);
        if (pot_guard && strcmp(BUTTONS[i].name, "Man VS Ctl Dn") == 0) {
            pressed = false;
        }
        if (pressed) hold_pin_active = true;
        btn_state_t *s = &btn_st[i];
        uint16_t db = (strcmp(BUTTONS[i].name, "Man VS Ctl Dn") == 0)
                          ? MANVS_DN_DEBOUNCE_MS
                          : DEBOUNCE_MS;
        if (pressed != s->current) {
            s->current = pressed;
            s->changed_at = now;
        }
        if (s->current != s->last_reported && (now - s->changed_at) >= db) {
            s->last_reported = s->current;
            Serial.printf(
                "{\"device\":\"%s\",\"state\":%d}\n",
                BUTTONS[i].name, s->current ? 1 : 0
            );
        }
    }
    if (hold_pin_active) {
        manvs_hold_until = now + MANVS_HOLD_MS;
    }

    const bool manvs_hold = hold_pin_active || (now < manvs_hold_until);

    for (uint8_t i = 0; i < BUTTON_COUNT; i++) {
        if (!btn_st[i].wired) continue;
        const char *name = BUTTONS[i].name;
        if (is_manvs_name(name)) continue;

        const bool is_seatbelt = strcmp(name, "Seatbelt") == 0;
        const bool is_modesel = strcmp(name, "Mode Sel") == 0;
        const bool is_emer =
            strcmp(name, "Emer Exit On") == 0 || strcmp(name, "Emer Exit Arm") == 0;
        uint16_t db = is_seatbelt ? SEATBELT_DEBOUNCE_MS
                                  : (is_modesel ? MODESEL_DEBOUNCE_MS : DEBOUNCE_MS);

        /* Pot-Drehung → ModeSel/Stby nicht als Tastendruck melden */
        if (pot_guard && is_pot_noise_name(name)) {
            btn_st[i].current = btn_st[i].last_reported;
            continue;
        }

        /* ManVS Bit10 koppelt in Emer Bit9 — Emer-Kontakte kurz einfrieren */
        if (manvs_hold && is_emer) {
            btn_st[i].current = btn_st[i].last_reported;
            continue;
        }

        bool pressed = contact_active(BUTTONS[i].pin, BUTTONS[i].isr_bit);
        btn_state_t *s = &btn_st[i];
        if (pressed != s->current) {
            s->current = pressed;
            s->changed_at = now;
        }

        if (is_triad_managed(name)) {
            if ((now - s->changed_at) >= db) {
                s->last_reported = s->current;
            }
            continue;
        }

        if (s->current && !s->last_reported && (now - s->changed_at) >= db) {
            s->last_reported = true;
            Serial.printf("{\"device\":\"%s\",\"state\":1,\"isr\":%u}\n", name, (unsigned)isr_raw);
        } else if (!s->current && s->last_reported &&
                   (now - s->changed_at) >= db) {
            s->last_reported = false;
            Serial.printf("{\"device\":\"%s\",\"state\":0,\"isr\":%u}\n", name, (unsigned)isr_raw);
        }
    }
    land_scan(now, false);
    smoke_scan(now, false);
    dome_scan(now, false);
    /* Emer nur außerhalb ManVS-Fenster (Bit10↔Bit9 Crosstalk) */
    if (!manvs_hold) {
        emer_scan(now, false);
    }
}

/* Nach Connect: gehaltene Schalter (Dome Brt etc.) einmal an Bridge/Sim */
static void emit_switch_snapshot(uint32_t now) {
    isr_raw = isr_read();
    for (uint8_t i = 0; i < BUTTON_COUNT; i++) {
        if (!btn_st[i].wired) continue;
        btn_st[i].current = contact_active(BUTTONS[i].pin, BUTTONS[i].isr_bit);
    }
    emer_tri.last = -1;
    smoke_tri.last = -1;
    dome_tri.last = -1;
    land_l.last = -1;
    land_r.last = -1;
    land_scan(now, true);
    smoke_scan(now, true);
    dome_scan(now, true);
    emer_scan(now, true);
    for (uint8_t i = 0; i < BUTTON_COUNT; i++) {
        if (!btn_st[i].wired || is_triad_managed(BUTTONS[i].name)) continue;
        if (is_manvs_name(BUTTONS[i].name)) continue;
        if (is_pot_noise_name(BUTTONS[i].name)) continue;
        bool pressed = contact_active(BUTTONS[i].pin, BUTTONS[i].isr_bit);
        btn_st[i].current = pressed;
        btn_st[i].last_reported = pressed;
        if (pressed) {
            Serial.printf(
                "{\"device\":\"%s\",\"state\":1,\"isr\":%u,\"snap\":1}\n",
                BUTTONS[i].name, (unsigned)isr_raw
            );
        }
    }
    Serial.printf("{\"snap\":1,\"isr\":%u,\"fw\":\"%s\"}\n",
                  (unsigned)isr_raw, OHPLIGHT_FIRMWARE_VERSION);
}

static void send_ident() {
    Serial.printf(
        "IDENT:%s, v%s, SN:%s;\n",
        OHPLIGHT_PANEL_NAME, OHPLIGHT_FIRMWARE_VERSION, OHPLIGHT_BOARD_SERIAL
    );
}

static void send_ready() {
    Serial.printf(
        "{\"status\":\"ready\",\"panel\":\"%s\",\"fw\":\"%s\",\"buttons\":%d,\"annun_bits\":%d}\n",
        OHPLIGHT_PANEL_NAME, OHPLIGHT_FIRMWARE_VERSION, BUTTON_COUNT, SHIFT_REGISTER_BITS
    );
}

static void send_ready_and_snapshot() {
    send_ident();
    send_ready();
    emit_switch_snapshot(millis());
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
    if (!device_key || !state_key) return;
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
    set_pwm_by_name(name, state > 1 ? (uint8_t)constrain(state, 0, 255) : (state ? 255 : 0));
}

static void handle_line(const char *line) {
    if (strstr(line, "\"probe\"") || strstr(line, "REQ") || strstr(line, "VER") ||
        strstr(line, "SNAP")) {
        send_ready_and_snapshot();
        return;
    }
    const char *sr = strstr(line, "\"sr\"");
    if (sr) {
        const char *num = strchr(sr, ':');
        if (num) sr_apply_mask((uint32_t)strtoul(num + 1, NULL, 10));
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
    if (strstr(line, "\"device\"")) handle_json_device(line);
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
        if (line_len < LINE_BUF - 1) line_buf[line_len++] = c;
        else line_len = 0;
    }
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

#if defined(ARDUINO_ARCH_RP2040)
    analogReadResolution(10);
#endif
    /* ADC-Pins: kein pinMode — Core schaltet ADC-Mux selbst */

    isr_init();
    isr_raw = isr_read();
    buttons_init();
    sr_init();
    apply_pwm();
    sr_apply_mask(0xFFFFu);
    an_level = 255;
    bl_level = 200;
    apply_pwm();
    delay(250);
    sr_apply_mask(0);
    an_level = 0;
    bl_level = 0;
    apply_pwm();
    send_ready_and_snapshot();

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
        uint16_t next = isr_read();
        if (next != isr_raw) {
            uint16_t chg = (uint16_t)(next ^ isr_raw);
            isr_raw = next;
            Serial.printf(
                "{\"isr\":%u,\"chg\":%u}\n",
                (unsigned)isr_raw, (unsigned)chg
            );
        } else {
            isr_raw = next;
        }
        buttons_scan(now);
        sr_flush();
        last_scan = now;
    }
    if (Serial && (now - last_hb) >= HEARTBEAT_MS) {
        send_ready();
        last_hb = now;
    }
    protocol_poll();
}
