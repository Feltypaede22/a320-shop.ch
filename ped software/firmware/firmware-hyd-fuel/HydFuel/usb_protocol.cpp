#include "usb_protocol.h"

#include <Arduino.h>
#include <stdlib.h>
#include <string.h>

#include "hardware_config.h"
#include "shift_register.h"

#define LINE_BUFFER_SIZE 128

static char line_buffer[LINE_BUFFER_SIZE];
static uint8_t line_length = 0;

static void set_pwm_output(const char *name, uint8_t value) {
    for (uint8_t i = 0; i < PWM_OUTPUT_COUNT; i++) {
        if (strcmp(name, PWM_OUTPUTS[i].name) == 0) {
            analogWrite(PWM_OUTPUTS[i].pin, value);
            return;
        }
    }
}

static bool parse_output_index(const char *name, uint8_t *bit_out) {
    if (strncmp(name, "Output ", 7) != 0) {
        return false;
    }
    int value = atoi(name + 7);
    if (value < 0 || value >= SHIFT_REGISTER_BITS) {
        return false;
    }
    *bit_out = (uint8_t)value;
    return true;
}

static bool handle_shift_mask(const char *line) {
    const char *sr_key = strstr(line, "\"sr\"");
    if (!sr_key) {
        return false;
    }

    const char *num = strchr(sr_key, ':');
    if (!num) {
        return false;
    }

    unsigned long mask = strtoul(num + 1, NULL, 10);
    shift_register_apply_mask((uint32_t)mask);
    return true;
}

static void handle_single_output(const char *line) {
    const char *device_key = strstr(line, "\"device\"");
    const char *state_key = strstr(line, "\"state\"");
    if (!device_key || !state_key) {
        return;
    }

    const char *name_start = strchr(device_key, ':');
    if (!name_start) {
        return;
    }
    name_start = strchr(name_start, '"');
    if (!name_start) {
        return;
    }
    name_start++;
    const char *name_end = strchr(name_start, '"');
    if (!name_end) {
        return;
    }

    char device_name[48];
    size_t name_len = (size_t)(name_end - name_start);
    if (name_len >= sizeof(device_name)) {
        return;
    }
    memcpy(device_name, name_start, name_len);
    device_name[name_len] = '\0';

    const char *state_start = strchr(state_key, ':');
    if (!state_start) {
        return;
    }
    int state_value = atoi(state_start + 1);

    uint8_t bit = 0;
    if (parse_output_index(device_name, &bit)) {
        shift_register_set_bit(bit, state_value != 0);
        shift_register_flush();
        return;
    }

    if (state_value > 1) {
        set_pwm_output(device_name, (uint8_t)state_value);
        return;
    }

    set_pwm_output(device_name, state_value ? 255 : 0);
}

static bool is_probe_line(const char *line) {
    return strstr(line, "\"probe\"") != NULL || strstr(line, "REQ") != NULL ||
           strstr(line, "VER") != NULL;
}

static void handle_line(const char *line) {
    if (is_probe_line(line)) {
        protocol_send_ident();
        protocol_send_ready();
        return;
    }
    if (handle_shift_mask(line)) {
        return;
    }
    handle_single_output(line);
}

void protocol_init(void) {
    line_length = 0;
    for (uint8_t i = 0; i < PWM_OUTPUT_COUNT; i++) {
        pinMode(PWM_OUTPUTS[i].pin, OUTPUT);
        analogWrite(PWM_OUTPUTS[i].pin, 0);
    }
}

void protocol_send_ident(void) {
    Serial.printf(
        "IDENT:%s, v%s, SN:%s;\n",
        HYDFUEL_PANEL_NAME,
        HYDFUEL_FIRMWARE_VERSION,
        HYDFUEL_BOARD_SERIAL
    );
}

void protocol_send_ready(void) {
    Serial.printf(
        "{\"status\":\"ready\",\"panel\":\"%s\",\"buttons\":%d,\"fw\":\"%s\"}\n",
        HYDFUEL_PANEL_NAME,
        BUTTON_COUNT,
        HYDFUEL_FIRMWARE_VERSION
    );
}

void protocol_send_button(const char *name, bool pressed) {
    Serial.printf("{\"device\":\"%s\",\"state\":%d}\n", name, pressed ? 1 : 0);
}

void protocol_poll(void) {
    while (Serial.available() > 0) {
        int ch = Serial.read();
        if (ch == '\n' || ch == '\r') {
            if (line_length > 0) {
                line_buffer[line_length] = '\0';
                handle_line(line_buffer);
                line_length = 0;
            }
        } else if (line_length < LINE_BUFFER_SIZE - 1) {
            line_buffer[line_length++] = (char)ch;
        } else {
            line_length = 0;
        }
    }
}
