#include <Arduino.h>
#include <EEPROM.h>

#include <ArduinoJson.h>
#include <string.h>

#include "hardware_config.h"
#include "max7219_display.h"
#include "shift_register.h"

static Max7219Display display(MAX_DIN_PIN, MAX_CLK_PIN, MAX_CS_PIN, MAX_MODULES);
static OutputShiftRegister os_backlight(OS_LATCH_PIN, OS_CLOCK_PIN, OS_DATA_PIN, OS_NUM_BITS);
static InputShiftRegister is_keys(IS_LATCH_PIN, IS_CLOCK_PIN, IS_DATA_PIN, IS_NUM_BITS);

static uint8_t desired_led_state = 0;
static uint8_t desired_brightness = 0;
static bool desired_fail_led = false;

static uint32_t is_last_state = 0;
static uint32_t is_debounce_state = 0;
static uint32_t is_changed_at_ms = 0;
static uint32_t is_reported_state = 0;

static bool direct_last_state[DIRECT_BUTTON_COUNT] = {};
static bool direct_debounce_state[DIRECT_BUTTON_COUNT] = {};
static uint32_t direct_changed_at_ms[DIRECT_BUTTON_COUNT] = {};
static bool direct_reported_state[DIRECT_BUTTON_COUNT] = {};

static bool boot_signature_active = true;
static uint32_t boot_started_ms = 0;
static bool initial_shift_reported = false;

static char host_display[MAX_DIGITS_PER_MODULE + 1] = "    ";
static bool host_display_active = false;
static uint32_t last_display_apply_ms = 0;

static void exitSettings();

static bool host_msfs_connected = false;
static bool host_panel_powered = true;
static uint32_t host_display_lock_until = 0;
static bool settings_active = false;
static bool led_test_active = false;
static uint8_t settings_display_brightness = DEFAULT_DISPLAY_BRIGHTNESS;
static uint8_t zero_press_count = 0;
static uint32_t zero_last_press_ms = 0;
static uint32_t led_test_last_ms = 0;
static uint8_t led_test_phase = 0;
static uint32_t last_host_rx_ms = 0;

static char serial_line[256];
static uint8_t serial_len = 0;

static void applyOutputs();

static void applyAcPowerOff() {
    host_panel_powered = false;
    host_display_active = false;
    boot_signature_active = false;
    desired_led_state = 0;
    desired_brightness = 0;
    desired_fail_led = false;
    display.setBrightness(0);
    display.showText(0, "    ");
    applyOutputs();
}

static void applyAcPowerOn() {
    host_panel_powered = true;
    display.setBrightness(settings_display_brightness);
    if (host_display_active) {
        display.showText(0, host_display);
    }
    applyOutputs();
}

static void applyOutputs() {
    os_backlight.write(desired_led_state);
    // Backlight ist active-low (wie MobiFlight 254-$*2.5): hohe Helligkeit =
    // niedriges Duty. desired_brightness bleibt intuitiv (hoch = hell, 0 = aus).
    uint8_t duty = (desired_brightness == 0)
                       ? 255
                       : static_cast<uint8_t>(255 - desired_brightness);
    analogWrite(PIN_BACKLIGHT_BRT, duty);
    digitalWrite(PIN_LED_ATC_FAIL, desired_fail_led ? LOW : HIGH);
}

static void applyHostDisplay() {
    if (settings_active || led_test_active) {
        return;
    }
    display.forceNoDisplayTest();
    display.showText(0, host_display);
    display.forceNoDisplayTest();
    last_display_apply_ms = millis();
}

static void sendDisplayAck() {
    Serial.print(F("{\"disp_ack\":\""));
    if (settings_active) {
        char buf[MAX_DIGITS_PER_MODULE + 1];
        snprintf(buf, sizeof(buf), "b%02d", settings_display_brightness);
        Serial.print(buf);
    } else {
        Serial.print(host_display);
    }
    Serial.println(F("\"}"));
}

static void setHostDisplay(const char *text) {
    if (settings_active || led_test_active) {
        exitSettings();
    }
    for (uint8_t i = 0; i < MAX_DIGITS_PER_MODULE; ++i) {
        char c = (text && text[i]) ? text[i] : ' ';
        host_display[i] = c;
    }
    host_display[MAX_DIGITS_PER_MODULE] = '\0';
    host_display_active = true;
    host_display_lock_until = millis() + 60000UL;
    boot_signature_active = false;
    display.forceNoDisplayTest();
    display.showText(0, host_display);
    display.forceNoDisplayTest();
    last_display_apply_ms = millis();
    sendDisplayAck();
}

static void sendJsonButton(const char *name, bool pressed) {
    Serial.print(F("{\"device\":\""));
    Serial.print(name);
    Serial.print(F("\",\"state\":"));
    Serial.print(pressed ? 1 : 0);
    Serial.println(F("}"));
}

static void sendJsonShiftKey(uint8_t bit, bool pressed) {
    Serial.print(F("{\"device\":\"InputShifter:"));
    Serial.print(bit);
    Serial.print(F("\",\"state\":"));
    Serial.print(pressed ? 1 : 0);
    Serial.println(F("}"));
}

static void sendReady() {
    Serial.print(F("{\"status\":\"ready\",\"panel\":\""));
    Serial.print(PANEL_NAME);
    Serial.print(F("\",\"fw\":\""));
    Serial.print(FW_VERSION);
    Serial.print(F("\",\"inputs\":"));
    Serial.print(IS_NUM_BITS);
    Serial.println(F("}"));
}

static void sendSettingsState(bool active) {
    Serial.print(F("{\"settings\":"));
    Serial.print(active ? 1 : 0);
    Serial.print(F(",\"disp_brt\":"));
    Serial.print(settings_display_brightness);
    Serial.println(F("}"));
}

static void loadDisplayBrightnessFromEeprom() {
    if (EEPROM.read(EEPROM_ADDR_MAGIC) != EEPROM_MAGIC) {
        settings_display_brightness = DEFAULT_DISPLAY_BRIGHTNESS;
        return;
    }
    uint8_t stored = EEPROM.read(EEPROM_ADDR_DISP_BRT);
    if (stored > MAX_BRIGHTNESS) {
        settings_display_brightness = DEFAULT_DISPLAY_BRIGHTNESS;
        return;
    }
    settings_display_brightness = stored;
}

static void saveDisplayBrightnessToEeprom() {
    EEPROM.update(EEPROM_ADDR_MAGIC, EEPROM_MAGIC);
    EEPROM.update(EEPROM_ADDR_DISP_BRT, settings_display_brightness);
}

static void showSettingsDisplay() {
    char buf[MAX_DIGITS_PER_MODULE + 1];
    snprintf(buf, sizeof(buf), "b%02d", settings_display_brightness);
    display.showText(0, buf);
    sendDisplayAck();
}

static void exitSettings() {
    if (!settings_active && !led_test_active) {
        return;
    }
    settings_active = false;
    led_test_active = false;
    led_test_phase = 0;
    desired_led_state = 0;
    desired_fail_led = false;
    applyOutputs();
    sendSettingsState(false);
    if (host_display_active) {
        display.showText(0, host_display);
    } else if (boot_signature_active) {
        display.showText(0, BOOT_SIGNATURE_TEXT);
    } else {
        display.showText(0, "    ");
    }
}

static void enterSettings() {
    if (host_msfs_connected || settings_active || host_display_active
        || millis() < host_display_lock_until) {
        return;
    }
    settings_active = true;
    led_test_active = false;
    host_display_active = false;
    boot_signature_active = false;
    desired_led_state = 0xFF;
    desired_brightness = DEFAULT_BACKLIGHT_PWM;
    desired_fail_led = false;
    applyOutputs();
    display.setBrightness(settings_display_brightness);
    showSettingsDisplay();
    sendSettingsState(true);
}

static void startLedTest() {
    if (!settings_active) {
        return;
    }
    led_test_active = true;
    led_test_phase = 0;
    led_test_last_ms = millis();
    display.showText(0, "8888");
}

static void stopLedTest() {
    if (!led_test_active) {
        return;
    }
    led_test_active = false;
    led_test_phase = 0;
    desired_led_state = 0xFF;
    desired_fail_led = false;
    applyOutputs();
    showSettingsDisplay();
}

static void updateLedTest(uint32_t now_ms) {
    if (!led_test_active) {
        return;
    }
    if (host_msfs_connected || host_display_active || millis() < host_display_lock_until) {
        exitSettings();
        return;
    }
    if ((now_ms - led_test_last_ms) < SETTINGS_LED_TEST_MS) {
        return;
    }
    led_test_last_ms = now_ms;

    if (led_test_phase == 0) {
        display.showText(0, "8888");
        desired_led_state = 0xFF;
        desired_fail_led = false;
    } else if (led_test_phase <= 8) {
        display.showText(0, "----");
        desired_led_state = static_cast<uint8_t>(1U << (led_test_phase - 1));
        desired_fail_led = false;
    } else if (led_test_phase == 9) {
        display.showText(0, "FAIL");
        desired_led_state = 0;
        desired_fail_led = true;
    } else {
        display.showText(0, "8888");
        desired_led_state = 0xFF;
        desired_fail_led = true;
        led_test_phase = 0;
        applyOutputs();
        return;
    }
    applyOutputs();
    led_test_phase++;
}

static void adjustSettingsBrightness(int delta) {
    int next = static_cast<int>(settings_display_brightness) + delta;
    if (next < 0) {
        next = 0;
    } else if (next > MAX_BRIGHTNESS) {
        next = MAX_BRIGHTNESS;
    }
    settings_display_brightness = static_cast<uint8_t>(next);
    display.setBrightness(settings_display_brightness);
    saveDisplayBrightnessToEeprom();
    showSettingsDisplay();
}

static bool trackSettingsEntryZero(uint32_t now_ms) {
    if (host_msfs_connected || settings_active || host_display_active
        || millis() < host_display_lock_until) {
        zero_press_count = 0;
        return false;
    }
    if (zero_press_count > 0 && (now_ms - zero_last_press_ms) > SETTINGS_ZERO_WINDOW_MS) {
        zero_press_count = 0;
    }
    if (zero_press_count > 0 && (now_ms - zero_last_press_ms) > SETTINGS_ZERO_GAP_MS) {
        zero_press_count = 0;
    }
    zero_last_press_ms = now_ms;
    zero_press_count++;
    if (zero_press_count >= SETTINGS_ZERO_PRESS_COUNT) {
        zero_press_count = 0;
        return true;
    }
    return false;
}

static bool handleLocalShiftKey(uint8_t bit, bool pressed, uint32_t now_ms) {
    if (!pressed) {
        return false;
    }

    if (led_test_active) {
        stopLedTest();
        return true;
    }

    if (settings_active) {
        if (bit == BIT_KEYPAD_2) {
            adjustSettingsBrightness(1);
        } else if (bit == BIT_KEYPAD_0) {
            adjustSettingsBrightness(-1);
        } else if (bit == BIT_KEYPAD_1) {
            startLedTest();
        }
        return true;
    }

    if (bit == BIT_KEYPAD_0 && trackSettingsEntryZero(now_ms)) {
        enterSettings();
        return true;
    }

    return false;
}

static bool handleLocalDirectButton(const char *name, bool pressed, uint32_t now_ms) {
    (void)now_ms;
    if (!pressed) {
        return false;
    }
    if (strcmp(name, "CLR") == 0 && (settings_active || led_test_active)) {
        if (led_test_active) {
            stopLedTest();
        } else {
            exitSettings();
        }
        return true;
    }
    return false;
}

static void reportInitialShiftState() {
    uint32_t state = is_keys.read();
    delay(DEBOUNCE_MS);
    state = is_keys.read();

    is_last_state = state;
    is_debounce_state = state;
    is_reported_state = 0;

    for (uint8_t bit = 0; bit < IS_NUM_BITS; ++bit) {
        if ((state & (1UL << bit)) == 0) {
            continue;
        }
        sendJsonShiftKey(bit, true);
        is_reported_state |= (1UL << bit);
    }
    initial_shift_reported = true;
}

static void scanShiftKeys(uint32_t now_ms) {
    uint32_t raw = is_keys.read();
    if (raw != is_debounce_state) {
        is_debounce_state = raw;
        is_changed_at_ms = now_ms;
    }

    if ((now_ms - is_changed_at_ms) < DEBOUNCE_MS) {
        return;
    }

    if (is_debounce_state == is_last_state) {
        return;
    }

    uint32_t confirm = is_keys.read();
    if (confirm != is_debounce_state) {
        is_debounce_state = confirm;
        is_changed_at_ms = now_ms;
        return;
    }

    uint32_t changed = is_last_state ^ is_debounce_state;
    // Mehr als ein Bit gleichzeitig = typisches Pedestal-EMI (RMP/ACP/WXR) — ignorieren.
    if (__builtin_popcount(changed) > 1) {
        is_last_state = is_debounce_state;
        return;
    }

    for (uint8_t bit = 0; bit < IS_NUM_BITS; ++bit) {
        uint32_t mask = 1UL << bit;
        if (!(changed & mask)) {
            continue;
        }
        bool pressed = (is_debounce_state & mask) != 0;
        bool was_reported_pressed = (is_reported_state & mask) != 0;
        if (pressed && !was_reported_pressed) {
            if (!handleLocalShiftKey(bit, true, now_ms)) {
                sendJsonShiftKey(bit, true);
            }
            is_reported_state |= mask;
        } else if (!pressed && was_reported_pressed) {
            sendJsonShiftKey(bit, false);
            is_reported_state &= ~mask;
        }
    }
    is_last_state = is_debounce_state;
}

static void scanDirectButtons(uint32_t now_ms) {
    for (uint8_t index = 0; index < DIRECT_BUTTON_COUNT; ++index) {
        bool pressed = digitalRead(DIRECT_BUTTONS[index].pin) == LOW;
        if (pressed != direct_debounce_state[index]) {
            direct_debounce_state[index] = pressed;
            direct_changed_at_ms[index] = now_ms;
        }

        if ((now_ms - direct_changed_at_ms[index]) < DEBOUNCE_MS) {
            continue;
        }

        if (direct_debounce_state[index] == direct_last_state[index]) {
            continue;
        }

        if (direct_debounce_state[index] && !direct_reported_state[index]) {
            if (!handleLocalDirectButton(DIRECT_BUTTONS[index].name, true, now_ms)) {
                sendJsonButton(DIRECT_BUTTONS[index].name, true);
            }
            direct_reported_state[index] = true;
        } else if (!direct_debounce_state[index] && direct_reported_state[index]) {
            sendJsonButton(DIRECT_BUTTONS[index].name, false);
            direct_reported_state[index] = false;
        }
        direct_last_state[index] = direct_debounce_state[index];
    }
}

static void noteHostActivity() {
    // Nur nach echter Host-Stille (COM-Replug / Timeout) Power wieder an —
    // nicht bei jedem RX, sonst wird absichtliches panel_power:0 sofort verworfen.
    const bool was_silent = (last_host_rx_ms == 0);
    last_host_rx_ms = millis();
    if (was_silent && !host_panel_powered) {
        applyAcPowerOn();
    }
}

static void pollHostLinkTimeout(uint32_t now_ms) {
    if (last_host_rx_ms == 0) {
        return;
    }
    if ((now_ms - last_host_rx_ms) >= HOST_LINK_TIMEOUT_MS) {
        host_msfs_connected = false;
        last_host_rx_ms = 0;
        // Power bleibt an — nur MSFS-Flag fällt; Reconnect darf sofort wieder greifen.
    }
}

static void handleSerialCommand(const char *line) {
    noteHostActivity();
    if (strncmp(line, "REQ", 3) == 0 || strncmp(line, "VER", 3) == 0) {
        sendReady();
        return;
    }

    StaticJsonDocument<256> doc;
    DeserializationError err = deserializeJson(doc, line);
    if (err) {
        return;
    }

    if (doc["probe"].is<int>() || doc.containsKey("probe")) {
        sendReady();
        return;
    }

    if (doc["msfs"].is<int>()) {
        bool connected = doc["msfs"].as<int>() != 0;
        host_msfs_connected = connected;
        if (connected && (settings_active || led_test_active)) {
            exitSettings();
        }
        return;
    }

    if (doc["exit_setup"].is<int>() && doc["exit_setup"].as<int>() != 0) {
        exitSettings();
        display.forceNoDisplayTest();
        if (host_display_active && host_panel_powered) {
            applyHostDisplay();
        }
        sendDisplayAck();
        return;
    }

    if (doc["max7219_reset"].is<int>() && doc["max7219_reset"].as<int>() != 0) {
        exitSettings();
        led_test_active = false;
        settings_active = false;
        boot_signature_active = false;
        for (uint8_t i = 0; i < 4; ++i) {
            display.forceNoDisplayTest();
        }
        display.setBrightness(settings_display_brightness);
        if (host_display_active && host_panel_powered) {
            display.showText(0, host_display);
        } else {
            display.showText(0, "    ");
        }
        display.forceNoDisplayTest();
        sendDisplayAck();
        return;
    }

    if (doc["panel_power"].is<int>()) {
        bool powered = doc["panel_power"].as<int>() != 0;
        if (powered) {
            applyAcPowerOn();
        } else {
            applyAcPowerOff();
        }
        return;
    }

    if (doc["disp_brt"].is<int>()) {
        int level = constrain(doc["disp_brt"].as<int>(), 0, MAX_BRIGHTNESS);
        settings_display_brightness = static_cast<uint8_t>(level);
        display.setBrightness(settings_display_brightness);
        if (host_display_active && host_panel_powered) {
            display.showText(0, host_display);
            display.forceNoDisplayTest();
        }
        return;
    }

    if (doc["disp_refresh"].is<int>() && doc["disp_refresh"].as<int>() != 0) {
        if (settings_active || led_test_active) {
            exitSettings();
        }
        boot_signature_active = false;
        display.forceNoDisplayTest();
        if (host_display_active) {
            display.showText(0, host_display);
        } else {
            display.showText(0, "    ");
        }
        display.forceNoDisplayTest();
        sendDisplayAck();
        return;
    }

    if (!host_panel_powered && !settings_active && !led_test_active) {
        return;
    }

    if (doc["splash"].is<int>() && doc["splash"].as<int>() == 0) {
        if (settings_active || led_test_active) {
            return;
        }
        boot_signature_active = false;
        display.forceNoDisplayTest();
        if (host_display_active) {
            display.showText(0, host_display);
            last_display_apply_ms = millis();
        } else {
            display.showText(0, "    ");
        }
        display.forceNoDisplayTest();
        return;
    }

    if (doc["sr"].is<int>()) {
        if (settings_active || led_test_active) {
            return;
        }
        desired_led_state = doc["sr"].as<uint8_t>();
        applyOutputs();
        return;
    }

    if (!doc["disp"].isNull()) {
        uint8_t module = doc["disp"].as<uint8_t>();
        const char *text = doc["text"] | "    ";
        if (module == 0) {
            setHostDisplay(text);
        } else {
            if (settings_active || led_test_active) {
                exitSettings();
            }
            display.showText(module, text);
        }
        return;
    }

    if (settings_active || led_test_active) {
        return;
    }

    if (!doc["device"].is<const char *>()) {
        return;
    }

    const char *device = doc["device"];
    int state = doc["state"] | 0;

    if (strcmp(device, "Backlight_Brt") == 0) {
        int clamped = constrain(state, 0, 254);
        if (clamped <= 0) {
            desired_brightness = 0;
            desired_led_state = 0;
        } else {
            desired_brightness = static_cast<uint8_t>(clamped);
            desired_led_state = 0xFF;
        }
        applyOutputs();
    } else if (strcmp(device, "LED_ATC_FAIL") == 0) {
        desired_fail_led = state != 0;
        applyOutputs();
    }
}

static void pollSerial() {
    while (Serial.available() > 0) {
        char c = static_cast<char>(Serial.read());
        if (c == '\n' || c == '\r') {
            if (serial_len > 0) {
                serial_line[serial_len] = '\0';
                handleSerialCommand(serial_line);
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
    Serial.begin(115200);
    delay(50);

    loadDisplayBrightnessFromEeprom();

    pinMode(PIN_BACKLIGHT_BRT, OUTPUT);
    pinMode(PIN_LED_ATC_FAIL, OUTPUT);

    for (uint8_t index = 0; index < DIRECT_BUTTON_COUNT; ++index) {
        pinMode(DIRECT_BUTTONS[index].pin, INPUT_PULLUP);
        direct_last_state[index] = digitalRead(DIRECT_BUTTONS[index].pin) == LOW;
        direct_debounce_state[index] = direct_last_state[index];
    }

    display.begin(settings_display_brightness);
    os_backlight.begin();
    is_keys.begin();

    desired_led_state = 0;
    desired_brightness = 0;
    desired_fail_led = false;
    applyOutputs();

    boot_started_ms = millis();
    boot_signature_active = true;
    display.showText(0, BOOT_SIGNATURE_TEXT);

    delay(DEBOUNCE_MS * 2);
    reportInitialShiftState();
    sendReady();
}

void loop() {
    uint32_t now_ms = millis();
    static uint32_t last_loop_ms = 0;
    static uint32_t last_ready_ms = 0;

    pollSerial();
    pollHostLinkTimeout(now_ms);

    if (led_test_active && (host_msfs_connected || host_display_active)) {
        exitSettings();
        display.forceNoDisplayTest();
        if (host_display_active && host_panel_powered) {
            applyHostDisplay();
        }
    }

    if (led_test_active) {
        updateLedTest(now_ms);
    }

    if (now_ms - last_ready_ms >= 3000) {
        sendReady();
        display.forceNoDisplayTest();
        if (host_display_active && host_panel_powered && !boot_signature_active) {
            applyHostDisplay();
        }
        last_ready_ms = now_ms;
    }

    if (settings_active || led_test_active) {
        if (now_ms - last_loop_ms >= LOOP_INTERVAL_MS) {
            last_loop_ms = now_ms;
            scanShiftKeys(now_ms);
            scanDirectButtons(now_ms);
        }
        return;
    }

    if (boot_signature_active) {
        if ((now_ms - boot_started_ms) >= BOOT_SIGNATURE_MS) {
            boot_signature_active = false;
            if (!host_display_active) {
                display.showText(0, "    ");
            } else {
                applyHostDisplay();
            }
        }
    } else if (host_display_active) {
        if ((now_ms - last_display_apply_ms) >= HOST_DISPLAY_REFRESH_MS) {
            applyHostDisplay();
            last_display_apply_ms = now_ms;
        }
    }

    if (now_ms - last_loop_ms < LOOP_INTERVAL_MS) {
        return;
    }
    last_loop_ms = now_ms;

    scanShiftKeys(now_ms);
    scanDirectButtons(now_ms);
}
