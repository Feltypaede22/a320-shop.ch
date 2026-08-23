#include "shift_register.h"

#include <Arduino.h>
#include "hardware_config.h"

static uint8_t shift_buffer[8];
static bool dirty = false;

static void pulse_clock(void) {
    digitalWrite(SHIFT_REGISTER.clock_pin, HIGH);
    delayMicroseconds(1);
    digitalWrite(SHIFT_REGISTER.clock_pin, LOW);
    delayMicroseconds(1);
}

void shift_register_init(void) {
    if (SHIFT_REGISTER_BITS == 0) {
        return;
    }

    pinMode(SHIFT_REGISTER.latch_pin, OUTPUT);
    pinMode(SHIFT_REGISTER.clock_pin, OUTPUT);
    pinMode(SHIFT_REGISTER.data_pin, OUTPUT);

    digitalWrite(SHIFT_REGISTER.latch_pin, LOW);
    digitalWrite(SHIFT_REGISTER.clock_pin, LOW);
    digitalWrite(SHIFT_REGISTER.data_pin, LOW);

    for (uint8_t i = 0; i < SHIFT_REGISTER.num_modules; i++) {
        shift_buffer[i] = 0;
    }
    dirty = true;
    shift_register_flush();
}

void shift_register_set_bit(uint8_t bit, bool value) {
    if (bit >= SHIFT_REGISTER_BITS) {
        return;
    }

    uint8_t byte_index = bit / 8;
    uint8_t mask = (uint8_t)(1u << (bit % 8));
    uint8_t current = shift_buffer[byte_index];

    if (value) {
        shift_buffer[byte_index] = current | mask;
    } else {
        shift_buffer[byte_index] = current & (uint8_t)~mask;
    }
    dirty = true;
}

void shift_register_set_byte(uint8_t module_index, uint8_t value) {
    if (module_index >= SHIFT_REGISTER.num_modules) {
        return;
    }
    shift_buffer[module_index] = value;
    dirty = true;
}

void shift_register_apply_mask(uint32_t mask) {
    if (SHIFT_REGISTER_BITS == 0) {
        return;
    }

    for (uint8_t i = 0; i < SHIFT_REGISTER.num_modules; i++) {
        shift_buffer[i] = 0;
    }

    for (uint8_t bit = 0; bit < SHIFT_REGISTER_BITS; bit++) {
        if ((mask >> bit) & 1u) {
            shift_buffer[bit / 8] |= (uint8_t)(1u << (bit % 8));
        }
    }

    dirty = true;
    shift_register_flush();
}

bool shift_register_get_bit(uint8_t bit) {
    if (bit >= SHIFT_REGISTER_BITS) {
        return false;
    }
    return (shift_buffer[bit / 8] & (uint8_t)(1u << (bit % 8))) != 0;
}

void shift_register_flush(void) {
    if (!dirty || SHIFT_REGISTER_BITS == 0) {
        return;
    }

    digitalWrite(SHIFT_REGISTER.latch_pin, LOW);

    for (int module = SHIFT_REGISTER.num_modules - 1; module >= 0; module--) {
        uint8_t value = shift_buffer[module];
        for (int bit = 7; bit >= 0; bit--) {
            digitalWrite(SHIFT_REGISTER.data_pin, (value >> bit) & 1);
            pulse_clock();
        }
    }

    digitalWrite(SHIFT_REGISTER.latch_pin, HIGH);
    delayMicroseconds(1);
    digitalWrite(SHIFT_REGISTER.latch_pin, LOW);
    dirty = false;
}
